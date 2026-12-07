"""BaoStock adapter. SDK imports and network access are explicit, never startup side effects.

Calls are deliberately serial because BaoStock owns a process-global session.
Live callers should additionally run this adapter in a timeout-limited worker.
Raw responses and normalized rows are returned together for archival.
"""
from __future__ import annotations

import importlib
import time
from datetime import date, datetime, timedelta, timezone
from typing import Protocol


class ProviderError(RuntimeError):
    pass


class CapabilityUnavailable(ProviderError):
    pass


class DataProvider(Protocol):
    def capabilities(self) -> dict: ...
    def stock_history(self, code: str, start_date: str, end_date: str) -> dict: ...


class BaoStockProvider:
    FIELDS = "date,code,open,high,low,close,preclose,volume,amount,adjustflag,tradestatus,isST"
    ENDPOINTS = {"stock_history": "query_history_k_data_plus",
                 "stock_daily": "query_daily_history_k_AStock",
                 "etf_daily": "query_daily_history_k_ETF",
                 "trade_dates": "query_trade_dates", "stock_basic": "query_stock_basic",
                 "daily_universe": "query_all_stock", "adjustment_factors": "query_adjust_factor"}

    def __init__(self, sdk=None, *, allow_network: bool = False, max_attempts: int = 2,
                 retry_delay: float = 0.5, sleeper=time.sleep, now=None):
        if not 1 <= max_attempts <= 5 or retry_delay < 0:
            raise ValueError("retry bounds: 1 <= max_attempts <= 5, retry_delay >= 0")
        self._sdk = sdk
        self._injected = sdk is not None
        self.allow_network = allow_network
        self.max_attempts, self.retry_delay, self.sleeper = max_attempts, retry_delay, sleeper
        self.now = now or (lambda: datetime.now(timezone.utc))

    @property
    def sdk(self):
        if self._sdk is None:
            self._sdk = importlib.import_module("baostock")
        return self._sdk

    def capabilities(self) -> dict:
        try:
            sdk = self.sdk
        except ImportError:
            return {**{name: False for name in self.ENDPOINTS}, "installed": False,
                    "pit_financials": False, "corporate_actions": False, "price_limits": False}
        return {**{name: callable(getattr(sdk, endpoint, None)) for name, endpoint in self.ENDPOINTS.items()},
                "installed": True, "pit_financials": False, "corporate_actions": False,
                "price_limits": False, "coverage_verified": False}

    def _query(self, endpoint: str, *, required: set[str], **kwargs) -> dict:
        if not self._injected and not self.allow_network:
            raise ProviderError("NETWORK_NOT_ENABLED: pass allow_network=True explicitly")
        method = getattr(self.sdk, endpoint, None)
        if not callable(method):
            raise CapabilityUnavailable(f"MISSING_ENDPOINT: {endpoint}")
        errors = []
        for attempt in range(1, self.max_attempts + 1):
            try:
                session = self.sdk.login()
                if str(session.error_code) != "0":
                    raise ProviderError(f"LOGIN_FAILED:{session.error_code}")
                response = method(**kwargs)
                if str(response.error_code) != "0":
                    raise ProviderError(f"QUERY_FAILED:{response.error_code}")
                fields = list(response.fields)
                if len(fields) != len(set(fields)) or not required.issubset(fields):
                    raise CapabilityUnavailable(f"SCHEMA_CHANGED:{endpoint};required={sorted(required)};actual={fields}")
                rows = []
                while response.next():
                    values = response.get_row_data()
                    if len(values) != len(fields):
                        raise CapabilityUnavailable("SCHEMA_ROW_WIDTH_CHANGED")
                    rows.append(dict(zip(fields, values, strict=True)))
                if str(response.error_code) != "0":
                    raise ProviderError(f"RESULT_READ_FAILED:{response.error_code}")
                return {"raw_rows": rows, "metadata": {"source": "baostock", "endpoint": endpoint,
                        "parameters": kwargs, "raw_fields": fields, "attempts": attempt,
                        "previous_errors": errors, "fetched_at": self.now().isoformat(),
                        "row_count": len(rows), "empty": not rows,
                        "authorization": "provider_terms_require_local_review", "coverage_verified": False}}
            except CapabilityUnavailable:
                raise  # A changed schema is not a transient network failure.
            except (ProviderError, OSError, TimeoutError) as exc:
                errors.append(str(exc))
                if attempt == self.max_attempts:
                    raise ProviderError(f"RETRIES_EXHAUSTED:{attempt};{errors[-1]}") from exc
            finally:
                # BaoStock can open a socket even when login reports an error.
                try:
                    self.sdk.logout()
                except Exception:
                    pass
            self.sleeper(self.retry_delay * 2 ** (attempt - 1))
        raise AssertionError("unreachable")

    @staticmethod
    def _date(value: str) -> str:
        return date.fromisoformat(value).isoformat()

    @staticmethod
    def _code(value: str) -> str:
        import re
        if not re.fullmatch(r"(?:sh|sz)\.\d{6}", value):
            raise ValueError("BaoStock code must be sh.XXXXXX or sz.XXXXXX")
        return value

    def _normalize(self, result: dict, *, product: str, expected_date: str | None = None,
                   expected_code: str | None = None, start_date: str | None = None,
                   end_date: str | None = None) -> dict:
        rows = []
        seen = set()
        for raw in result["raw_rows"]:
            if raw.get("adjustflag") != "3":
                raise ProviderError("EXPECTED_UNADJUSTED_PRICE: adjustflag must be 3")
            day = self._date(raw["date"])
            code = self._code(raw["code"])
            if (expected_date and day != expected_date) or (expected_code and code != expected_code):
                raise ProviderError("RESPONSE_QUERY_MISMATCH")
            if (start_date and day < start_date) or (end_date and day > end_date):
                raise ProviderError("RESPONSE_DATE_OUT_OF_RANGE")
            if (day, code) in seen:
                raise ProviderError("DUPLICATE_PROVIDER_ROW")
            seen.add((day, code))
            # No exact source publishing timestamp is available. Next *calendar*
            # day 01:00 UTC is intentionally later than next-session open and
            # marked inferred. A real publishing SLA can replace this per source.
            available = datetime.combine(date.fromisoformat(day) + timedelta(days=1),
                                         datetime.min.time(), tzinfo=timezone.utc).replace(hour=2)
            row = {"instrument_id": ("XSHG." if code.startswith("sh.") else "XSHE.") + code[3:],
                   "trade_date": day, "bar_start_utc": day + "T01:30:00+00:00",
                   "bar_end_utc": day + "T07:00:00+00:00", "available_at": available.isoformat(),
                   "fetched_at": result["metadata"]["fetched_at"], "source": "baostock",
                   "revision": "0", "interval": "1d", "upper_limit": "", "lower_limit": "",
                   "tradestatus": raw.get("tradestatus", "1"),
                   "availability_basis": "inferred_next_calendar_day_10_00_Asia_Shanghai",
                   "volume_unit": "fund_share" if product == "etf" else "share", "amount_unit": "CNY"}
            for name in ("open", "high", "low", "close", "volume", "amount", "preclose", "isST"):
                row[name] = str(raw.get(name, ""))
            rows.append(row)
        result["rows"] = rows
        result["metadata"].update({"volume_unit": "fund_share" if product == "etf" else "share",
                                    "amount_unit": "CNY", "product": product,
                                    "availability_inferred": True, "price_limits_verified": False,
                                    "corporate_actions_verified": False})
        return result

    def stock_history(self, code: str, start_date: str, end_date: str) -> dict:
        code, start_date, end_date = self._code(code), self._date(start_date), self._date(end_date)
        if start_date > end_date:
            raise ValueError("start_date must not follow end_date")
        result = self._query("query_history_k_data_plus", required=set(self.FIELDS.split(",")),
                             code=code, fields=self.FIELDS, start_date=start_date, end_date=end_date,
                             frequency="d", adjustflag="3")
        return self._normalize(result, product="stock", expected_code=code,
                               start_date=start_date, end_date=end_date)

    def stock_daily(self, trade_date: str) -> dict:
        day = self._date(trade_date)
        result = self._query("query_daily_history_k_AStock", required=set(self.FIELDS.split(",")), date=day)
        return self._normalize(result, product="stock", expected_date=day)

    def etf_daily(self, trade_date: str) -> dict:
        day = self._date(trade_date)
        required = {"date", "code", "open", "high", "low", "close", "volume", "amount", "adjustflag"}
        result = self._query("query_daily_history_k_ETF", required=required, date=day)
        return self._normalize(result, product="etf", expected_date=day)

    def trade_dates(self, start_date: str, end_date: str) -> dict:
        start, end = self._date(start_date), self._date(end_date)
        if start > end:
            raise ValueError("start_date must not follow end_date")
        result = self._query("query_trade_dates", required={"calendar_date", "is_trading_day"},
                             start_date=start, end_date=end)
        seen = set()
        for row in result["raw_rows"]:
            day = self._date(row["calendar_date"])
            if not start <= day <= end or day in seen or row["is_trading_day"] not in ("0", "1"):
                raise ProviderError("INVALID_CALENDAR_RESPONSE")
            seen.add(day)
        result["rows"] = [dict(row) for row in result["raw_rows"]]
        return result

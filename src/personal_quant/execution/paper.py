"""快照驱动的本地模拟盘：下单、撮合、T+1 可卖与逐日估值。

不连接券商、不访问网络；撮合使用次日开盘代理、上一日成交量容量和配置费用，
与回测引擎保持同一套市场规则，但账本由持久化 Broker 管理。
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import statistics
import time
import uuid
from decimal import Decimal

from personal_quant.config import load_config, resolve_path
from personal_quant.data.store import load_snapshot
from personal_quant.execution.broker import LocalPaperBroker, integer, money, number
from personal_quant.execution.paper_report import (
    build_analysis, load_equity, write_analysis, write_equity,
)
from personal_quant.market.rules import FeeSchedule, InstrumentRules

ACTIVE = {"SUBMITTING", "ACKED", "WORKING", "PARTIALLY_FILLED", "PENDING_CANCEL"}


def _write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    for attempt in range(250):
        try:
            os.replace(temporary, path)
            return
        except PermissionError:
            if attempt == 249:
                raise
            time.sleep(0.02)


def _read_json(path: Path, default):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"PAPER_STATE_INVALID: {exc}") from exc


class PaperSession:
    def __init__(self, root: Path, config: dict, bars: list[dict], manifest: dict,
                 name: str = "default", actions: list[dict] | None = None):
        if not name.replace("-", "").replace("_", "").isalnum():
            raise ValueError("INVALID_SESSION_NAME")
        self.root = Path(root)
        self.config = config
        self.manifest = manifest or {}
        self.name = name
        self.bars = sorted((dict(row) for row in bars), key=lambda row: (row["trade_date"], row["instrument_id"]))
        if not self.bars:
            raise ValueError("EMPTY_SNAPSHOT")
        self.by_day = {}
        for row in self.bars:
            self.by_day.setdefault(str(row["trade_date"]), {})[str(row["instrument_id"])] = row
        self.sessions = sorted(self.by_day)
        self.universe = sorted(config.get("instruments") or {})
        self.directory = self.root / "local" / "paper" / name
        self.state_path = self.directory / "state.json"
        state = _read_json(self.state_path, {})
        snapshot_id = str(self.manifest.get("snapshot_id") or self.manifest.get("alias") or "")
        if state.get("snapshot_id") and snapshot_id and state["snapshot_id"] != snapshot_id:
            raise ValueError("PAPER_SNAPSHOT_MISMATCH")
        if state.get("last_date") and state["last_date"] not in self.sessions:
            raise ValueError("PAPER_STATE_DATE_NOT_IN_SNAPSHOT")
        initial = str(config.get("initial_cash", "10000"))
        account = str((config.get("broker") or {}).get("account") or "SIM_PAPER")
        self.broker = LocalPaperBroker(
            self.directory / "ledger.db", initial_cash=initial, mode="paper",
            account=account, mark_restart=False,
        )
        if not state:
            first = self.sessions[0]
            marks = {instrument: str(row["close"]) for instrument, row in self.by_day[first].items()}
            state = {
                "session": name, "snapshot_id": snapshot_id or "demo",
                "created_at": first, "last_date": first,
                "marks": marks,
                "history": [{"date": first, "equity": str(money(initial)), "cash": str(money(initial))}],
            }
        self.state = state
        self.state.setdefault("receivable", "0")
        self.state.setdefault("entitlements", {})
        self.actions = self._validate_actions(actions or [])
        self.equity_path = self.directory / "equity.jsonl"
        self.equity = load_equity(
            self.equity_path, initial,
            fallback=self.state.get("history") or [],
        )
        if not self.equity:
            first = self.sessions[0]
            self.equity = [{
                "date": first, "equity": str(money(initial)), "cash": str(money(initial)),
                "market_value": 0.0, "receivable": 0.0, "positions": 0, "fees": 0.0,
            }]
        if not self.equity_path.exists():
            write_equity(self.equity_path, self.equity)
        self._analysis_cache = None
        if not self.state_path.exists():
            self._save()

    def _save(self):
        _write_json(self.state_path, self.state)

    def _validate_actions(self, actions: list[dict]) -> list[dict]:
        if not isinstance(actions, list):
            raise ValueError("PAPER_ACTIONS_INVALID")
        seen = set()
        cleaned = []
        for action in actions:
            event_id = str(action.get("event_id") or "")
            instrument = str(action.get("instrument_id") or "")
            kind = action.get("kind") or action.get("type") or "cash_dividend"
            record, ex, pay = (str(action.get(key) or "") for key in
                               ("record_date", "ex_date", "pay_date"))
            try:
                cash = number(action.get("cash_per_share", "0"))
            except (TypeError, ValueError):
                raise ValueError("PAPER_ACTIONS_INVALID") from None
            if not event_id or event_id in seen:
                raise ValueError("DUPLICATE_CORPORATE_ACTION")
            if instrument not in self.universe:
                raise ValueError("CORPORATE_ACTION_INSTRUMENT_NOT_CONFIGURED")
            if kind != "cash_dividend":
                raise ValueError("UNSUPPORTED_CORPORATE_ACTION")
            if not (record < ex <= pay) or cash < 0:
                raise ValueError("INVALID_CORPORATE_ACTION")
            seen.add(event_id)
            cleaned.append({
                "event_id": event_id, "instrument_id": instrument,
                "record_date": record, "ex_date": ex, "pay_date": pay,
                "cash_per_share": str(cash),
            })
        return cleaned

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.broker.close()

    def _date(self) -> str:
        return str(self.state.get("last_date") or self.sessions[0])

    def _rule(self, instrument, day=None):
        return InstrumentRules.from_config(self.config, instrument, day or self._date())

    def _fees(self, day=None, product="stock"):
        return FeeSchedule.from_config(self.config, day or self._date(), product=product)

    def _marks(self) -> dict:
        marks = dict(self.state.get("marks") or {})
        last = self.state.get("last_date")
        if last:
            for instrument, row in self.by_day.get(last, {}).items():
                marks[instrument] = str(row["close"])
        return marks

    def status(self) -> dict:
        snapshot = self.broker.get_snapshot()
        marks = self._marks()
        positions, market_value = [], Decimal("0")
        for instrument, row in sorted(snapshot["positions"].items()):
            price = number(marks.get(instrument, "0"))
            value = money(price * row["quantity"])
            market_value += value
            positions.append({
                "instrument_id": instrument, "quantity": row["quantity"],
                "sellable": row["sellable"], "available": row["available"],
                "frozen": row["frozen"],
                "price": str(price), "market_value": str(value),
            })
        receivable = money(number(self.state.get("receivable", "0")))
        equity = money(number(snapshot["cash"]) + market_value + receivable)
        initial = number(self.config.get("initial_cash", "10000"))
        last = self.state.get("last_date") or ""
        next_index = self.sessions.index(last) + 1 if last in self.sessions else 0
        order_map = {str(row.get("client_order_id")): row for row in snapshot["orders"]}
        fills = []
        for fill in snapshot["fills"]:
            order = order_map.get(str(fill.get("client_order_id"))) or {}
            fills.append({**fill, "side": order.get("side"),
                          "instrument_id": order.get("instrument_id")})
        analysis = self._analysis_payload()
        report = self.state.get("analysis") or {}
        return {
            "status": "ready",
            "session": self.name,
            "snapshot": self.manifest.get("snapshot_id") or self.manifest.get("alias") or "",
            "date": last or "尚未推进",
            "next_date": self.sessions[next_index] if next_index < len(self.sessions) else None,
            "cash": snapshot["cash"], "cash_frozen": snapshot["cash_frozen"],
            "cash_available": snapshot["cash_available"], "fees": snapshot["fees"],
            "receivable": str(receivable),
            "market_value": str(money(market_value)), "equity": str(equity),
            "total_return": float(equity / initial - 1) if initial else None,
            "positions": positions,
            "orders": [self._order_row(row) for row in snapshot["orders"]],
            "fills": fills,
            "history": (self.state.get("history") or [])[-60:],
            "analysis": report,
            "periods": {
                "last_week": (analysis or {}).get("last_week"),
                "last_month": (analysis or {}).get("last_month"),
            },
            "stopped": snapshot["stopped"],
            "recovery_required": snapshot["recovery_required"],
        }

    @staticmethod
    def _order_row(row: dict) -> dict:
        return {
            "order_id": row.get("client_order_id"), "instrument_id": row.get("instrument_id"),
            "side": row.get("side"), "quantity": row.get("quantity"),
            "filled_quantity": row.get("filled_quantity"), "limit_price": row.get("limit_price"),
            "status": row.get("state"), "reason": row.get("reason"),
        }

    def submit(self, side: str, instrument: str, quantity, limit_price) -> dict:
        side = str(side or "").upper()
        if side not in {"BUY", "SELL"}:
            raise ValueError("INVALID_SIDE")
        if instrument not in self.universe:
            raise ValueError("UNCONFIGURED_INSTRUMENT")
        if self.state.get("last_date") == self.sessions[-1]:
            raise ValueError("END_OF_DATA")
        quantity = integer(quantity)
        price = number(limit_price)
        if quantity <= 0 or quantity != int(quantity) or price <= 0:
            raise ValueError("INVALID_INTENT")
        rule = self._rule(instrument)
        allow_unsettled = bool((self.config.get("paper") or {}).get("allow_unsettled_sell", True))
        position = self.broker.get_snapshot()["positions"].get(instrument, {})
        reservable = (position.get("quantity", 0) if allow_unsettled
                      else position.get("sellable", 0)) - position.get("frozen", 0)
        reason = rule.validate(side, quantity, str(price), max(0, reservable) if side == "SELL" else 0)
        if reason:
            raise ValueError(reason)
        notional = price * quantity
        fee = self._fees(product=rule.product).incremental(side, notional)
        token = uuid.uuid4().hex
        order_id = self.broker.submit({
            "strategy_id": "manual", "decision_id": token, "intent_id": token,
            "instrument_id": instrument, "side": side, "quantity": quantity,
            "limit_price": str(price), "fee_reserve": str(fee or "1"),
        }, allow_unsettled_sell=allow_unsettled)
        self.broker.acknowledge(order_id, f"PAPER-{order_id[-8:]}")
        return {"order_id": order_id, "side": side, "instrument_id": instrument,
                "quantity": quantity, "limit_price": str(price)}

    def cancel(self, order_id: str) -> dict:
        self.broker.cancel(order_id)
        self.broker.confirm_cancel(order_id)
        return {"order_id": order_id, "status": "CANCELED"}

    def advance(self) -> dict:
        last = str(self.state.get("last_date") or "")
        index = self.sessions.index(last) + 1 if last in self.sessions else 0
        if index >= len(self.sessions):
            return {"status": "end_of_data", "date": last, "next_date": None,
                    "message": "快照已推进到最后一个交易日"}
        day = self.sessions[index]
        today = self.by_day[day]
        events = []
        # T+1：进入新交易日后，昨日及更早买入的持仓全部转为可卖。
        for instrument, position in self.broker.get_snapshot()["positions"].items():
            if position["quantity"] and position["sellable"] < position["quantity"]:
                try:
                    self.broker.release_sellable(instrument, position["quantity"])
                except ValueError as exc:
                    events.append({"type": "RELEASE_FAILED", "instrument_id": instrument, "reason": str(exc)})
        participation = number((self.config.get("rules") or {}).get("participation_rate", ".1"))
        slippage = number((self.config.get("rules") or {}).get("slippage_bps", "0")) / 10000
        window = int((self.config.get("rules") or {}).get("volume_lookback", 20))
        filled_today = {}
        snapshot = self.broker.get_snapshot()
        sellable = {instrument: row["sellable"] for instrument, row in snapshot["positions"].items()}
        fill_totals = {}
        for fill in snapshot["fills"]:
            key = str(fill.get("client_order_id"))
            fill_totals[key] = fill_totals.get(key, Decimal("0")) + number(fill["price"]) * int(fill["quantity"])
        for order in snapshot["orders"]:
            if order.get("state") not in ACTIVE:
                continue
            order_id = order["client_order_id"]
            instrument, side = order["instrument_id"], order["side"]
            remaining = int(order["quantity"]) - int(order["filled_quantity"])
            bar = today.get(instrument)
            if bar is None:
                self.broker.finish(order_id, "EXPIRED", "MISSING_BAR")
                events.append({"type": "EXPIRED", "order_id": order_id, "reason": "MISSING_BAR"})
                continue
            if str(bar.get("tradestatus", "1")) != "1":
                self.broker.finish(order_id, "EXPIRED", "SUSPENDED")
                events.append({"type": "EXPIRED", "order_id": order_id, "reason": "SUSPENDED"})
                continue
            try:
                rule = self._rule(instrument, day)
                fees = self._fees(day, rule.product)
            except ValueError as exc:
                self.broker.finish(order_id, "REJECTED", str(exc))
                events.append({"type": "REJECTED", "order_id": order_id, "reason": str(exc)})
                continue
            limit = number(order["limit_price"])
            reason = rule.validate(side, remaining, limit, max(0, sellable.get(instrument, 0)))
            if reason:
                self.broker.finish(order_id, "EXPIRED", reason)
                events.append({"type": "EXPIRED", "order_id": order_id, "reason": reason})
                continue
            upper, lower = bar.get("upper_limit"), bar.get("lower_limit")
            if upper in (None, "") or lower in (None, ""):
                mode = str((self.config.get("rules") or {}).get("price_limit_mode", "strict"))
                preclose = bar.get("preclose")
                if mode == "infer" and preclose not in (None, ""):
                    try:
                        inferred = rule.price_limits(
                            preclose,
                            is_st=str(bar.get("isST", bar.get("is_st", "0"))) == "1",
                        )
                    except ValueError:
                        inferred = None
                    if inferred:
                        upper, lower = (str(value) for value in inferred)
                        events.append({
                            "type": "PRICE_LIMITS_INFERRED", "order_id": order_id,
                            "upper": str(upper), "lower": str(lower),
                        })
            if upper in (None, "") or lower in (None, ""):
                self.broker.finish(order_id, "EXPIRED", "MISSING_PRICE_LIMITS")
                events.append({"type": "EXPIRED", "order_id": order_id, "reason": "MISSING_PRICE_LIMITS"})
                continue
            opening = number(bar["open"])
            if side == "BUY" and opening >= number(upper):
                self.broker.finish(order_id, "EXPIRED", "UPPER_LIMIT_NO_LIQUIDITY")
                events.append({"type": "EXPIRED", "order_id": order_id, "reason": "UPPER_LIMIT_NO_LIQUIDITY"})
                continue
            if side == "SELL" and opening <= number(lower):
                self.broker.finish(order_id, "EXPIRED", "LOWER_LIMIT_NO_LIQUIDITY")
                events.append({"type": "EXPIRED", "order_id": order_id, "reason": "LOWER_LIMIT_NO_LIQUIDITY"})
                continue
            raw_price = opening * (1 + slippage if side == "BUY" else 1 - slippage)
            price = rule.rounded_fill_price(raw_price, side)
            if limit > number(upper) or limit < number(lower):
                self.broker.finish(order_id, "EXPIRED", "LIMIT_PRICE_OUT_OF_RANGE")
                events.append({"type": "EXPIRED", "order_id": order_id, "reason": "LIMIT_PRICE_OUT_OF_RANGE"})
                continue
            # 成交价不可能越过交易所涨跌停：按边界截断，再检查委托限价。
            price = min(price, number(upper)) if side == "BUY" else max(price, number(lower))
            if side == "BUY" and price > limit or side == "SELL" and price < limit:
                self.broker.finish(order_id, "EXPIRED", "LIMIT_NOT_MARKETABLE")
                events.append({"type": "EXPIRED", "order_id": order_id, "reason": "LIMIT_NOT_MARKETABLE"})
                continue
            history = [row for row in self.bars
                       if row["instrument_id"] == instrument and row["trade_date"] < day
                       and str(row.get("tradestatus", "1")) == "1"][-window:]
            capacity = int(sum(number(row["volume"]) for row in history) / len(history) * participation) if history else 0
            capacity = max(0, capacity - filled_today.get(instrument, 0))
            quantity = min(remaining, capacity)
            if quantity > 0:
                quantity = quantity // rule.lot_size * rule.lot_size
            if quantity <= 0:
                self.broker.finish(order_id, "EXPIRED", "NO_PAST_LIQUIDITY")
                events.append({"type": "EXPIRED", "order_id": order_id, "reason": "NO_PAST_LIQUIDITY"})
                continue
            previous_notional = fill_totals.get(order_id, Decimal("0"))
            fee = fees.incremental(side, money(price * quantity), previous_notional)
            try:
                self.broker.record_fill(
                    order_id, trade_id=f"{day}-{order_id}", trade_date=day,
                    quantity=quantity, price=str(price), fee=str(fee),
                )
            except ValueError as exc:
                self.broker.finish(order_id, "REJECTED", str(exc))
                events.append({"type": "REJECTED", "order_id": order_id, "reason": str(exc)})
                continue
            events.append({"type": "FILL", "order_id": order_id, "quantity": quantity,
                           "price": str(price), "fee": str(fee)})
            fill_totals[order_id] = previous_notional + price * quantity
            if side == "SELL":
                sellable[instrument] = max(0, sellable.get(instrument, 0) - quantity)
            filled_today[instrument] = filled_today.get(instrument, 0) + quantity
            if quantity < remaining:
                self.broker.finish(order_id, "EXPIRED", "PARTIAL_DAY_EXPIRED")
                events.append({
                    "type": "PARTIAL", "order_id": order_id,
                    "remaining": remaining - quantity, "reason": "PARTIAL_DAY_EXPIRED",
                })
        events.extend(self._apply_corporate_actions(day))
        marks = dict(self.state.get("marks") or {})
        for instrument, row in today.items():
            marks[instrument] = str(row["close"])
        snapshot = self.broker.get_snapshot()
        market_value = sum(
            (number(marks.get(instrument, "0")) * position["quantity"]
             for instrument, position in snapshot["positions"].items()),
            Decimal("0"),
        )
        receivable = money(number(self.state.get("receivable", "0")))
        equity = money(number(snapshot["cash"]) + market_value + receivable)
        self.state["last_date"] = day
        self.state["marks"] = marks
        history = list(self.state.get("history") or [])
        row = {
            "date": day, "equity": str(equity), "cash": snapshot["cash"],
            "market_value": str(money(market_value)), "receivable": str(receivable),
            "positions": sum(1 for item in snapshot["positions"].values() if item["quantity"] > 0),
            "fees": snapshot["fees"],
        }
        history.append(row)
        self.state["history"] = history[-250:]
        if self.equity and self.equity[-1]["date"] == day:
            self.equity[-1] = row
        else:
            self.equity.append(row)
        write_equity(self.equity_path, self.equity)
        self._analysis_cache = None
        self._save()
        analysis_error = None
        if bool((self.config.get("paper") or {}).get("auto_report", True)):
            try:
                self.generate_report()
            except (OSError, ValueError, RuntimeError) as exc:
                analysis_error = str(exc)
                events.append({"type": "REPORT_FAILED", "reason": analysis_error})
        result = self.status()
        result["events"] = events
        if analysis_error:
            result["analysis_error"] = analysis_error
        return result

    def _dividend_paid(self, event_id: str) -> bool:
        """Check the durable broker ledger before crediting a dividend again."""
        for event in self.broker.subscribe_events():
            if event.get("event_type") != "CASH_ADJUSTMENT":
                continue
            payload = event.get("payload")
            if isinstance(payload, str):
                try:
                    payload = json.loads(payload)
                except ValueError:
                    continue
            if not isinstance(payload, dict):
                continue
            if payload.get("reason") == "CASH_DIVIDEND" and payload.get("event_id") == event_id:
                return True
        return False

    def _apply_corporate_actions(self, day: str) -> list[dict]:
        events = []
        entitlements = self.state.setdefault("entitlements", {})
        receivable = number(self.state.get("receivable", "0"))
        positions = self.broker.get_snapshot()["positions"]
        for action in self.actions:
            event_id = action["event_id"]
            instrument = action["instrument_id"]
            if action["record_date"] == day:
                quantity = int(positions.get(instrument, {}).get("quantity", 0))
                entitlements[event_id] = quantity
                events.append({
                    "type": "DIVIDEND_ENTITLED", "event_id": event_id,
                    "instrument_id": instrument, "quantity": quantity,
                })
            if action["ex_date"] == day:
                quantity = int(entitlements.get(event_id, 0))
                amount = money(number(action["cash_per_share"]) * quantity)
                if amount > 0:
                    receivable += amount
                    events.append({
                        "type": "DIVIDEND_RECEIVABLE", "event_id": event_id,
                        "instrument_id": instrument, "amount": str(amount),
                    })
            if action["pay_date"] == day:
                quantity = int(entitlements.pop(event_id, 0))
                amount = money(number(action["cash_per_share"]) * quantity)
                if amount > 0 and not self._dividend_paid(event_id):
                    self.broker.credit_cash(
                        amount, reason="CASH_DIVIDEND",
                        payload={"event_id": event_id, "instrument_id": instrument},
                    )
                    events.append({
                        "type": "DIVIDEND_PAID", "event_id": event_id,
                        "instrument_id": instrument, "amount": str(amount),
                    })
                if amount > 0:
                    receivable = max(Decimal("0"), receivable - amount)
        self.state["receivable"] = str(money(receivable))
        return events

    def _analysis_payload(self) -> dict:
        last = str(self.state.get("last_date") or "")
        if self._analysis_cache is not None and self._analysis_cache.get("end") == last:
            return self._analysis_cache
        snapshot = self.broker.get_snapshot()
        self._analysis_cache = build_analysis(
            self.equity, self.bars, snapshot["fills"], snapshot["orders"],
            self.config, self.config.get("initial_cash", "10000"),
            self.name, self.manifest,
        )
        return self._analysis_cache

    def generate_report(self) -> dict:
        analysis = self._analysis_payload()
        paths = write_analysis(self.root, self.directory, analysis)
        self.state["analysis"] = {
            "report": paths["report"],
            "latest_report": paths["latest_report"],
            "json": paths["json"],
            "generated_at": analysis.get("generated_at"),
            "end": analysis.get("end"),
            "last_week": analysis.get("last_week"),
            "last_month": analysis.get("last_month"),
        }
        self._save()
        return {
            "status": "ok", **paths,
            "last_week": analysis.get("last_week"),
            "last_month": analysis.get("last_month"),
        }


def _load_actions(config: dict, root: Path) -> list[dict]:
    path = str((config.get("data") or {}).get("corporate_actions") or "").strip()
    if not path:
        return []
    action_path = resolve_path(root, path)
    if not action_path.exists():
        raise ValueError(f"PAPER_ACTIONS_NOT_FOUND: {action_path}")
    try:
        actions = json.loads(action_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"PAPER_ACTIONS_INVALID: {exc}") from exc
    return actions if isinstance(actions, list) else []


def open_session(config_path, snapshot: str | None = None, name: str = "default",
                 root_override=None) -> PaperSession:
    config, root = load_config(config_path)
    if root_override:
        root = Path(root_override)
    catalog = resolve_path(root, config["data"]["catalog"])
    bars, manifest = load_snapshot(catalog, snapshot or config.get("dataset", "demo"))
    return PaperSession(
        root, config, bars, manifest, name=name,
        actions=_load_actions(config, root),
    )


def paper_status(config_path, snapshot=None, name="default") -> dict:
    with open_session(config_path, snapshot, name) as session:
        return session.status()


def paper_submit(config_path, side, instrument, quantity, limit_price,
                 snapshot=None, name="default") -> dict:
    with open_session(config_path, snapshot, name) as session:
        return session.submit(side, instrument, quantity, limit_price)


def paper_cancel(config_path, order_id, snapshot=None, name="default") -> dict:
    with open_session(config_path, snapshot, name) as session:
        return session.cancel(order_id)


def paper_advance(config_path, snapshot=None, name="default") -> dict:
    with open_session(config_path, snapshot, name) as session:
        return session.advance()


def paper_report(config_path, snapshot=None, name="default") -> dict:
    with open_session(config_path, snapshot, name) as session:
        return session.generate_report()

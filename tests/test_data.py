import csv
import json
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from personal_quant.data.store import (DataValidationError, MarketDataView, create_snapshot,
    import_csv, load_snapshot, validate_catalog, validate_rows)
from personal_quant.data.providers import BaoStockProvider, CapabilityUnavailable, ProviderError


def bar(day="2026-01-05", **changes):
    row = {"instrument_id": "XSHG.600000", "trade_date": day,
           "bar_start_utc": day + "T01:30:00+00:00", "bar_end_utc": day + "T07:00:00+00:00",
           "available_at": day + "T11:30:00+00:00", "fetched_at": day + "T12:00:00+00:00",
           "open": "10.00", "high": "10.50", "low": "9.50", "close": "10.00",
           "volume": "10000", "amount": "100000", "source": "synthetic", "revision": "0",
           "interval": "1d", "tradestatus": "1", "upper_limit": "11.00", "lower_limit": "9.00"}
    row.update(changes)
    return row


def config(days=None):
    return {"market": "CN_EQUITY", "instruments": {"XSHG.600000": {"product": "stock"}},
            "calendar": {"sessions": days or ["2026-01-05"]}, "data": {"authorization": "synthetic"}}


def csv_file(tmp_path, rows, name="input.csv"):
    path = tmp_path / name
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return path


def test_csv_snapshot_idempotent_roundtrip(tmp_path):
    source = csv_file(tmp_path, [bar()])
    cat = tmp_path / "catalog"
    assert import_csv(source, cat, config())["added"] == 1
    first = create_snapshot(cat, config())
    assert import_csv(source, cat, config())["added"] == 0
    second = create_snapshot(cat, config())
    assert first["snapshot_id"] == second["snapshot_id"]
    rows, manifest = load_snapshot(cat, "demo")
    assert len(rows) == manifest["row_count"] == 1
    assert rows[0]["close"] == "10.00"
    assert Path(first["manifest_path"]).exists()
    assert manifest["quality"]["complete"]


def test_incremental_import_and_missing_rows(tmp_path):
    cat = tmp_path / "catalog"
    cfg = config(["2026-01-05", "2026-01-06"])
    import_csv(csv_file(tmp_path, [bar()]), cat, cfg)
    quality = validate_catalog(cat, cfg)
    assert quality["status"] == "failed"
    assert quality["missing_bars"] == [["XSHG.600000", "2026-01-06"]]
    with pytest.raises(DataValidationError):
        create_snapshot(cat, cfg)
    import_csv(csv_file(tmp_path, [bar("2026-01-06")], "next.csv"), cat, cfg)
    assert create_snapshot(cat, cfg)["row_count"] == 2


def test_authorization_not_guessed_and_provenance_changes_identity(tmp_path):
    cat = tmp_path / "cat"
    cfg = config()
    cfg["data"] = {}
    import_csv(csv_file(tmp_path, [bar()]), cat, cfg)
    original = create_snapshot(cat, cfg)
    assert load_snapshot(cat, original["snapshot_id"])[1]["authorization"] == "unspecified"
    cfg["data"]["license"] = "user_export_research"
    licensed = create_snapshot(cat, cfg)
    assert licensed["snapshot_id"] != original["snapshot_id"]
    assert load_snapshot(cat, "demo")[1]["authorization"] == "user_export_research"
    cfg["data"]["authorization"] = "synthetic_fixture"
    authorized = create_snapshot(cat, cfg)
    assert authorized["snapshot_id"] != licensed["snapshot_id"]
    assert load_snapshot(cat, "demo")[1]["authorization"] == "synthetic_fixture"
    cfg["data"]["source"] = "declared_csv_origin"
    assert create_snapshot(cat, cfg)["snapshot_id"] != authorized["snapshot_id"]
    assert load_snapshot(cat, original["snapshot_id"])[1]["authorization"] == "unspecified"


def test_revision_preserves_old_snapshot_and_pit(tmp_path):
    cat = tmp_path / "catalog"
    import_csv(csv_file(tmp_path, [bar()]), cat, config())
    old = create_snapshot(cat, config())
    revised = bar(revision="1", close="10.20", available_at="2026-01-07T11:30:00Z")
    import_csv(csv_file(tmp_path, [revised], "revised.csv"), cat, config())
    new = create_snapshot(cat, config())
    assert new["snapshot_id"] != old["snapshot_id"]
    assert load_snapshot(cat, old["snapshot_id"])[0][0]["close"] == "10.00"
    rows, _ = load_snapshot(cat, new["snapshot_id"])
    view = MarketDataView(rows)
    assert view.as_of("2026-01-05T11:29:59Z") == []
    assert view.as_of("2026-01-05T11:30:00Z")[0]["close"] == "10.00"
    assert view.as_of("2026-01-07T11:30:00Z")[0]["close"] == "10.20"


def test_conflicting_revision_and_last_failure_freezes_publication(tmp_path):
    cat = tmp_path / "catalog"
    valid = csv_file(tmp_path, [bar()])
    import_csv(valid, cat, config())
    snapshot = create_snapshot(cat, config())
    with pytest.raises(DataValidationError, match="CONFLICTING_REVISION"):
        import_csv(csv_file(tmp_path, [bar(close="10.20")], "bad.csv"), cat, config())
    with pytest.raises(DataValidationError, match="LAST_IMPORT_FAILED"):
        create_snapshot(cat, config())
    assert load_snapshot(cat, "demo")[1]["snapshot_id"] == snapshot["snapshot_id"]
    import_csv(valid, cat, config())
    assert create_snapshot(cat, config())["snapshot_id"] == snapshot["snapshot_id"]


@pytest.mark.parametrize("changes,reason", [
    ({"high": "9"}, "OHLC_BOUNDS"), ({"volume": "-1"}, "VOLUME_NONNEGATIVE"),
    ({"volume": "0.5"}, "VOLUME_NONNEGATIVE"), ({"amount": "NaN"}, "AMOUNT_NONNEGATIVE"),
    ({"close": "Infinity"}, "OHLC_POSITIVE"), ({"tradestatus": "0"}, "SUSPENDED_WITH_VOLUME"),
    ({"available_at": "2026-01-05T06:59:59Z"}, "TIME_ORDER"),
    ({"bar_start_utc": "2026-01-05T09:30:00"}, "explicit UTC"),
    ({"bar_start_utc": "2026-01-04T00:00:00Z"}, "TRADE_DATE_TIMEZONE"),
    ({"instrument_id": "XSHG.999999"}, "UNCONFIGURED"),
    ({"revision": "-1"}, "REVISION"), ({"amount_unit": "thousand_CNY"}, "AMOUNT_UNIT"),
])
def test_validation_rejects_bad_rows(changes, reason):
    result = validate_rows([bar(**changes)], config())
    assert result["status"] == "failed"
    assert any(reason in e for e in result["errors"])


def test_duplicate_primary_key_and_unknown_coverage(tmp_path):
    with pytest.raises(DataValidationError, match="DUPLICATE"):
        import_csv(csv_file(tmp_path, [bar(), bar()]), tmp_path / "cat", config())
    assert validate_rows([bar()], {})["status"] == "failed"


def test_suspension_is_explicit_but_missing_bar_not_filled():
    assert validate_rows([bar(tradestatus="0", volume="0", amount="0")], config())["status"] == "passed"
    assert validate_rows([], config())["complete"] is False


def test_corrupt_partition_detected(tmp_path):
    cat = tmp_path / "cat"
    import_csv(csv_file(tmp_path, [bar()]), cat, config())
    result = create_snapshot(cat, config())
    manifest = json.loads(Path(result["manifest_path"]).read_text())
    partition = Path(result["manifest_path"]).parent / manifest["partitions"][0]["path"]
    partition.write_bytes(partition.read_bytes() + b"corrupted")
    with pytest.raises(ValueError, match="HASH_MISMATCH"):
        load_snapshot(cat, "demo")


def test_traversal_alias_rejected(tmp_path):
    with pytest.raises(ValueError, match="IDENTIFIER"):
        load_snapshot(tmp_path, "../../secrets")


class Result:
    def __init__(self, rows, fields=None, error="0", final_error="0"):
        self.error_code = error
        self.fields = fields if fields is not None else list(rows[0]) if rows else []
        self.rows, self.index, self.final_error = rows, -1, final_error

    def next(self):
        self.index += 1
        if self.index >= len(self.rows):
            self.error_code = self.final_error
            return False
        return True

    def get_row_data(self):
        return [self.rows[self.index][key] for key in self.fields]


def raw_bar(day="2026-01-05", **changes):
    row = {"date": day, "code": "sh.600000", "open": "10", "high": "11", "low": "9",
           "close": "10", "preclose": "10", "volume": "1000", "amount": "10000",
           "adjustflag": "3", "tradestatus": "1", "isST": "0"}
    row.update(changes)
    return row


class SDK:
    def __init__(self, rows=None):
        self.rows = rows or [raw_bar()]
        self.calls, self.logins, self.logouts = [], 0, 0
        self.fail = 0
        self.final_error = "0"

    def login(self):
        self.logins += 1
        return SimpleNamespace(error_code="0")

    def logout(self):
        self.logouts += 1

    def query_history_k_data_plus(self, **kwargs):
        self.calls.append(kwargs)
        if self.fail:
            self.fail -= 1
            return Result([], error="NETWORK")
        return Result(self.rows, final_error=self.final_error)

    query_daily_history_k_AStock = query_history_k_data_plus
    query_daily_history_k_ETF = query_history_k_data_plus


def provider(sdk, **kwargs):
    return BaoStockProvider(sdk, sleeper=lambda _: None,
                           now=lambda: datetime(2026, 1, 8, tzinfo=timezone.utc), **kwargs)


def test_provider_no_truncated_last_row_and_unadjusted_mapping():
    sdk = SDK([raw_bar(), raw_bar("2026-01-06")])
    result = provider(sdk).stock_history("sh.600000", "2026-01-05", "2026-01-06")
    assert len(result["rows"]) == 2
    assert sdk.calls[0]["adjustflag"] == "3"
    assert result["rows"][-1]["instrument_id"] == "XSHG.600000"
    assert result["rows"][-1]["volume"] == "1000"
    assert result["metadata"]["availability_inferred"]
    assert sdk.logouts == 1


def test_provider_bounded_retry_and_logout():
    sdk = SDK()
    sdk.fail = 1
    result = provider(sdk).stock_daily("2026-01-05")
    assert result["metadata"]["attempts"] == sdk.logouts == 2
    sdk.fail = 5
    with pytest.raises(ProviderError, match="RETRIES_EXHAUSTED:2"):
        provider(sdk).stock_daily("2026-01-05")
    assert sdk.logouts == 4


def test_provider_schema_change_fails_without_retry():
    sdk = SDK([{"date": "2026-01-05"}])
    with pytest.raises(CapabilityUnavailable, match="SCHEMA_CHANGED"):
        provider(sdk).stock_daily("2026-01-05")
    assert sdk.logouts == 1


def test_provider_adjusted_response_rejected():
    sdk = SDK([raw_bar(adjustflag="2")])
    with pytest.raises(ProviderError, match="EXPECTED_UNADJUSTED"):
        provider(sdk).stock_daily("2026-01-05")
    assert sdk.logouts == 1


def test_provider_read_failure_never_returns_partial_rows():
    sdk = SDK()
    sdk.final_error = "READ_FAIL"
    with pytest.raises(ProviderError, match="RESULT_READ_FAILED"):
        provider(sdk).stock_daily("2026-01-05")
    assert sdk.logouts == 2


def test_missing_endpoint_and_default_network_gate():
    missing = provider(SimpleNamespace())
    assert missing.capabilities()["etf_daily"] is False
    with pytest.raises(CapabilityUnavailable, match="MISSING_ENDPOINT"):
        missing.etf_daily("2026-01-05")
    with pytest.raises(ProviderError, match="NETWORK_NOT_ENABLED"):
        BaoStockProvider().stock_daily("2026-01-05")


def test_provider_calendar_and_etf():
    sdk = SDK([raw_bar(code="sh.510030")])
    etf = provider(sdk).etf_daily("2026-01-05")
    assert etf["rows"][0]["volume_unit"] == "fund_share"
    sdk.query_trade_dates = lambda **kwargs: Result([
        {"calendar_date": "2026-01-05", "is_trading_day": "1"},
        {"calendar_date": "2026-01-06", "is_trading_day": "1"}])
    assert len(provider(sdk).trade_dates("2026-01-05", "2026-01-06")["rows"]) == 2

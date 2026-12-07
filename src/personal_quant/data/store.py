"""CSV -> validated staging -> content-addressed Parquet snapshots.

Only an atomically replaced pointer publishes a dataset. Failed imports leave
the previous snapshot readable, but block publishing until a successful import.
No prices are forward-filled and no calendar dates are guessed.
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import tempfile
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "daily_bar_v1"
REQUIRED = ("instrument_id", "trade_date", "bar_start_utc", "bar_end_utc",
            "available_at", "fetched_at", "open", "high", "low", "close",
            "volume", "amount", "tradestatus", "source", "revision", "interval")
OPTIONAL = ("upper_limit", "lower_limit", "preclose", "isST", "availability_basis",
            "volume_unit", "amount_unit")
KEY = ("instrument_id", "interval", "bar_start_utc", "source", "revision")


class DataValidationError(ValueError):
    def __init__(self, report: dict):
        self.report = report
        super().__init__("Data validation failed: " + "; ".join(report.get("errors", [])))


def _canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def _hash(value: Any) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with _filesystem_path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _filesystem_path(path: Path | str) -> Path:
    """Use extended-length Windows paths without changing stored relative paths.

    Python's runtime and the Arrow/DuckDB DLLs do not necessarily share the
    process long-path manifest. Explicit prefixes also make atomic replacement
    work under the desktop sandbox's unusually long temporary directory.
    """
    path = Path(path)
    if os.name != "nt":
        return path
    absolute = str(path.absolute())
    if absolute.startswith("\\\\?\\"):
        return Path(absolute)
    if absolute.startswith("\\\\"):
        return Path("\\\\?\\UNC\\" + absolute[2:])
    return Path("\\\\?\\" + absolute)


def _atomic_bytes(path: Path, content: bytes) -> None:
    path = _filesystem_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".pending-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def _write_json(path: Path, data: dict) -> None:
    _atomic_bytes(path, _canonical(data) + b"\n")


def _read_json(path: Path) -> dict:
    return json.loads(_filesystem_path(path).read_text(encoding="utf-8"))


def _timestamp(value: str) -> datetime:
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None or result.utcoffset() != timedelta(0):
        raise ValueError("expected an explicit UTC timestamp")
    return result.astimezone(timezone.utc)


def _key(row: dict) -> tuple:
    return tuple(row[k] for k in KEY)


def _sort(rows: list[dict]) -> list[dict]:
    return sorted(rows, key=lambda r: (r["trade_date"], r["instrument_id"],
                                      r["bar_start_utc"], r["source"], int(r["revision"])))


def validate_rows(rows: list[dict], config: dict, *, coverage: bool = True) -> dict:
    errors: list[str] = []
    warnings: list[str] = []
    seen: set[tuple] = set()
    covered: set[tuple] = set()
    source_keys: dict[tuple, set] = {}
    instruments = config.get("instruments", {})
    sessions = config.get("calendar", {}).get("sessions", [])
    if not rows:
        errors.append("EMPTY_DATASET")
    if coverage and (not instruments or not sessions):
        errors.append("COVERAGE_CONTRACT_REQUIRED: configure instruments and calendar.sessions")
    for index, row in enumerate(rows, 1):
        label = f"row {index}"
        missing = [k for k in REQUIRED if k not in row or str(row[k]).strip() == ""]
        if missing:
            errors.append(f"{label}: MISSING_FIELDS {','.join(missing)}")
            continue
        try:
            if not re.fullmatch(r"(?:XSHG|XSHE)\.\d{6}", row["instrument_id"]):
                raise ValueError("INSTRUMENT_MAPPING")
            if instruments and row["instrument_id"] not in instruments:
                raise ValueError("UNCONFIGURED_INSTRUMENT")
            trade_date = date.fromisoformat(row["trade_date"])
            start, end, available, fetched = [_timestamp(row[k]) for k in
                ("bar_start_utc", "bar_end_utc", "available_at", "fetched_at")]
            if not start < end <= available:
                raise ValueError("TIME_ORDER: start < end <= available_at required")
            if (start + timedelta(hours=8)).date() != trade_date or (end + timedelta(hours=8)).date() != trade_date:
                raise ValueError("TRADE_DATE_TIMEZONE")
            if row["interval"] != "1d":
                raise ValueError("UNSUPPORTED_INTERVAL")
            if row["tradestatus"] not in ("0", "1"):
                raise ValueError("TRADE_STATUS")
            revision = int(row["revision"])
            if revision < 0 or str(revision) != str(row["revision"]):
                raise ValueError("REVISION_NONNEGATIVE_INTEGER")
            prices = [Decimal(str(row[k])) for k in ("open", "high", "low", "close")]
            if any(not p.is_finite() or p <= 0 for p in prices):
                raise ValueError("OHLC_POSITIVE_FINITE")
            op, hi, lo, cl = prices
            if not lo <= min(op, cl) <= max(op, cl) <= hi:
                raise ValueError("OHLC_BOUNDS")
            volume, amount = Decimal(str(row["volume"])), Decimal(str(row["amount"]))
            if not volume.is_finite() or volume < 0 or volume != volume.to_integral_value():
                raise ValueError("VOLUME_NONNEGATIVE_INTEGER")
            if not amount.is_finite() or amount < 0:
                raise ValueError("AMOUNT_NONNEGATIVE_FINITE")
            if row["tradestatus"] == "0" and volume != 0:
                raise ValueError("SUSPENDED_WITH_VOLUME")
            limits = {k: Decimal(str(row[k])) for k in ("upper_limit", "lower_limit") if row.get(k)}
            if any(not v.is_finite() or v <= 0 for v in limits.values()):
                raise ValueError("LIMIT_POSITIVE_FINITE")
            if len(limits) == 2 and limits["lower_limit"] > limits["upper_limit"]:
                raise ValueError("LIMIT_ORDER")
            if (row.get("amount_unit") or "CNY") != "CNY":
                raise ValueError("AMOUNT_UNIT_EXPECTED_CNY")
            if (row.get("volume_unit") or "share") not in ("share", "fund_share"):
                raise ValueError("VOLUME_UNIT_EXPECTED_SHARES")
            key = _key(row)
            if key in seen:
                raise ValueError("DUPLICATE_PRIMARY_KEY")
            seen.add(key)
            covered.add((row["instrument_id"], row["trade_date"]))
            source_keys.setdefault((row["instrument_id"], row["trade_date"]), set()).add(row["source"])
            if sessions and row["trade_date"] not in sessions:
                raise ValueError("OUTSIDE_CALENDAR_CONTRACT")
            if not row.get("upper_limit") or not row.get("lower_limit"):
                warnings.append(f"{label}: MISSING_LIMITS (execution must reject uncertain limit checks)")
        except (ValueError, TypeError, InvalidOperation) as exc:
            errors.append(f"{label}: {exc}")
    if any(len(sources) > 1 for sources in source_keys.values()):
        errors.append("AMBIGUOUS_SOURCE: publish one explicitly selected source per instrument/date")
    gaps = []
    if coverage:
        gaps = sorted(set((instrument, day) for instrument in instruments for day in sessions) - covered)
        if gaps:
            errors.append(f"MISSING_BARS: {len(gaps)} instrument/session pairs")
    return {"status": "passed" if not errors else "failed", "row_count": len(rows),
            "errors": errors, "warnings": warnings, "missing_bars": [list(x) for x in gaps],
            "complete": not errors and bool(instruments) and bool(sessions),
            "schema_version": SCHEMA_VERSION}


def _read_parquet(path: Path) -> list[dict]:
    import duckdb
    path = _filesystem_path(path)
    with duckdb.connect(":memory:") as connection:
        result = connection.execute("SELECT * FROM read_parquet(?) ORDER BY trade_date, instrument_id, bar_start_utc, source, CAST(revision AS INTEGER)", [str(path)])
        fields = [field[0] for field in result.description]
        return [dict(zip(fields, values)) for values in result.fetchall()]


def _write_parquet(path: Path, rows: list[dict]) -> None:
    import pyarrow as pa
    import pyarrow.parquet as pq
    path = _filesystem_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = list(REQUIRED) + [k for k in OPTIONAL if any(k in r for r in rows)]
    table = pa.Table.from_pylist([{k: str(r.get(k, "") or "") for k in fields} for r in rows],
                               schema=pa.schema([(k, pa.string()) for k in fields]))
    fd, name = tempfile.mkstemp(prefix=".pending-", dir=path.parent)
    os.close(fd)
    try:
        pq.write_table(table, name, compression="zstd")
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def _stage(catalog: Path) -> tuple[list[dict], dict]:
    catalog = _filesystem_path(catalog)
    pointer = catalog / "staging" / "current.json"
    if not pointer.exists():
        return [], {}
    manifest = _read_json(pointer)
    path = catalog / manifest["file"]
    if file_hash(path) != manifest["file_sha256"]:
        raise ValueError("STAGING_HASH_MISMATCH")
    rows = _read_parquet(path)
    if _hash(rows) != manifest["content_sha256"]:
        raise ValueError("STAGING_CONTENT_MISMATCH")
    return rows, manifest


def import_csv(file: Path, catalog: Path, config: dict) -> dict:
    file, catalog = _filesystem_path(file), _filesystem_path(catalog)
    raw_hash = file_hash(file)
    raw_path = catalog / "raw" / f"{raw_hash}.csv"
    if not raw_path.exists():
        _atomic_bytes(raw_path, file.read_bytes())
    try:
        with file.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            fields = reader.fieldnames or []
            if len(fields) != len(set(fields)) or not set(REQUIRED).issubset(fields):
                raise DataValidationError({"status": "failed", "errors": ["CSV_SCHEMA_CHANGED_OR_MISSING_FIELDS"]})
            rows = []
            for row in reader:
                if None in row or any(v is None for v in row.values()):
                    raise DataValidationError({"status": "failed", "errors": ["CSV_ROW_WIDTH_MISMATCH"]})
                rows.append({k: row.get(k, "").strip() for k in REQUIRED + OPTIONAL})
        report = validate_rows(rows, config, coverage=False)
        if report["status"] != "passed":
            raise DataValidationError(report)
        previous, manifest = _stage(catalog)
        combined = {_key(row): row for row in previous}
        added = 0
        for row in rows:
            key = _key(row)
            if key in combined and combined[key] != row:
                raise DataValidationError({"status": "failed", "errors": ["CONFLICTING_REVISION: same primary key has different values"]})
            if key not in combined:
                added += 1
                combined[key] = row
        combined_rows = _sort(list(combined.values()))
        report = validate_rows(combined_rows, config, coverage=False)
        if report["status"] != "passed":
            raise DataValidationError(report)
        content_hash = _hash(combined_rows)
        stage_file = Path("staging") / f"{content_hash}.parquet"
        if not (catalog / stage_file).exists():
            _write_parquet(catalog / stage_file, combined_rows)
        # Re-open before commit; schema coercion must not change the data hash.
        if _hash(_read_parquet(catalog / stage_file)) != content_hash:
            raise ValueError("PARQUET_ROUNDTRIP_MISMATCH")
        manifest = {"file": stage_file.as_posix(), "file_sha256": file_hash(catalog / stage_file),
                    "content_sha256": content_hash, "row_count": len(combined_rows),
                    "raw_sha256": sorted(set(manifest.get("raw_sha256", [])) | {raw_hash})}
        _write_json(catalog / "staging" / "current.json", manifest)
        result = {"status": "passed", "row_count": len(combined_rows), "added": added,
                  "raw_sha256": raw_hash, "content_sha256": content_hash}
        _write_json(catalog / "quality" / "last_import.json", result)
        return result
    except Exception as exc:
        report = exc.report if isinstance(exc, DataValidationError) else {"status": "failed", "errors": [str(exc)]}
        _write_json(catalog / "quality" / "last_import.json", {**report, "raw_sha256": raw_hash})
        raise


def validate_catalog(catalog: Path, config: dict) -> dict:
    catalog = _filesystem_path(catalog)
    rows, _ = _stage(catalog)
    report = validate_rows(rows, config)
    last = catalog / "quality" / "last_import.json"
    if last.exists() and _read_json(last).get("status") != "passed":
        report["errors"].append("LAST_IMPORT_FAILED: previous snapshots remain readable; new signals blocked")
        report["status"], report["complete"] = "failed", False
    _write_json(catalog / "quality" / "validation.json", report)
    return report


def _identifier(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", value) or ".." in value:
        raise ValueError("INVALID_SNAPSHOT_IDENTIFIER")
    return value


def create_snapshot(catalog: Path, config: dict, alias: str = "demo") -> dict:
    catalog = _filesystem_path(catalog)
    alias = _identifier(alias)
    report = validate_catalog(catalog, config)
    if report["status"] != "passed":
        raise DataValidationError(report)
    rows, stage = _stage(catalog)
    data_contract = config.get("data", {})
    identity = {"schema_version": SCHEMA_VERSION, "content_sha256": stage["content_sha256"],
                "raw_sha256": stage["raw_sha256"],
                "data_contract": {k: data_contract.get(k, "unspecified")
                                  for k in ("source", "license", "authorization")},
                "contract": {k: config.get(k, {}) for k in ("market", "instruments", "calendar")}}
    snapshot_id = _hash(identity)
    folder = catalog / "snapshots" / snapshot_id
    manifest_path = folder / "manifest.json"
    if not manifest_path.exists():
        partitions = []
        for month in sorted({r["trade_date"][:7] for r in rows}):
            relative = f"CN_EQUITY/1d/{month[:4]}/{month[5:]}/bars.parquet"
            subset = [r for r in rows if r["trade_date"].startswith(month)]
            _write_parquet(folder / relative, subset)
            partitions.append({"path": relative, "sha256": file_hash(folder / relative), "rows": len(subset)})
        manifest = {"snapshot_id": snapshot_id, "identity": identity, "partitions": partitions,
                    "row_count": len(rows), "schema_version": SCHEMA_VERSION,
                    "date_start": min(r["trade_date"] for r in rows),
                    "date_end": max(r["trade_date"] for r in rows),
                    "sources": sorted({r["source"] for r in rows}), "quality": report,
                    "authorization": data_contract.get("authorization") or data_contract.get("license") or "unspecified",
                    "capabilities": {"daily_raw_bars": True, "pit_financials": False,
                                     "historical_universe": False, "corporate_actions": False}}
        _write_json(manifest_path, manifest)
    # A corrupt prior object must never be republished under a healthy alias.
    load_snapshot(catalog, snapshot_id)
    _write_json(catalog / "aliases" / f"{alias}.json", {"snapshot_id": snapshot_id})
    return {"status": "passed", "snapshot_id": snapshot_id, "alias": alias,
            "row_count": len(rows), "manifest_path": str(_filesystem_path(manifest_path))}


def load_snapshot(catalog: Path, snapshot_id_or_alias: str) -> tuple[list[dict], dict]:
    catalog = _filesystem_path(catalog)
    name = _identifier(snapshot_id_or_alias)
    pointer = catalog / "aliases" / f"{name}.json"
    snapshot_id = _identifier(_read_json(pointer)["snapshot_id"]) if pointer.exists() else name
    folder = catalog / "snapshots" / snapshot_id
    manifest = _read_json(folder / "manifest.json")
    if manifest.get("snapshot_id") != snapshot_id or _hash(manifest["identity"]) != snapshot_id:
        raise ValueError("SNAPSHOT_IDENTITY_MISMATCH")
    rows = []
    for partition in manifest["partitions"]:
        path = (folder / partition["path"]).resolve()
        if not path.is_relative_to(folder.resolve()):
            raise ValueError("SNAPSHOT_PATH_ESCAPE")
        if file_hash(path) != partition["sha256"]:
            raise ValueError("SNAPSHOT_FILE_HASH_MISMATCH")
        part_rows = _read_parquet(path)
        if len(part_rows) != partition["rows"]:
            raise ValueError("SNAPSHOT_PARTITION_COUNT_MISMATCH")
        rows.extend(part_rows)
    rows = _sort(rows)
    if len(rows) != manifest["row_count"] or _hash(rows) != manifest["identity"]["content_sha256"]:
        raise ValueError("SNAPSHOT_CONTENT_MISMATCH")
    return rows, manifest


class MarketDataView:
    """Latest revision *known at* the decision time, never the latest today."""
    def __init__(self, rows: list[dict]):
        self._rows = rows

    def as_of(self, timestamp: str | datetime, instruments: list[str] | None = None) -> list[dict]:
        now = _timestamp(timestamp) if isinstance(timestamp, str) else timestamp
        if now.tzinfo is None:
            raise ValueError("as_of requires a timezone-aware timestamp")
        latest: dict[tuple, dict] = {}
        for row in self._rows:
            if _timestamp(row["available_at"]) > now or (instruments is not None and row["instrument_id"] not in instruments):
                continue
            key = (row["instrument_id"], row["interval"], row["bar_start_utc"])
            previous = latest.get(key)
            if previous is not None and previous["source"] != row["source"]:
                raise ValueError("AMBIGUOUS_SOURCE")
            if previous is None or int(row["revision"]) > int(previous["revision"]):
                latest[key] = row
        return _sort([dict(row) for row in latest.values()])

"""Rebuild a VeighNa SQLite projection in an isolated working directory.

Run this script with the existing VeighNa interpreter, not the research venv.
"""
import csv
from datetime import datetime
import json
from pathlib import Path
import sys
from zoneinfo import ZoneInfo


def project(csv_path, workspace):
    import os
    workspace = Path(workspace).resolve()
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace / ".vntrader").mkdir(exist_ok=True)
    os.chdir(workspace)
    from vnpy.trader.setting import SETTINGS
    SETTINGS["database.database"] = "research_projection.db"
    from vnpy.trader.object import BarData
    from vnpy.trader.constant import Exchange, Interval
    from vnpy.trader.database import convert_tz
    from vnpy_sqlite.sqlite_database import SqliteDatabase
    db = SqliteDatabase()
    groups = {}
    with Path(csv_path).open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            mic, symbol = row["instrument_id"].split(".")
            exchange = {"XSHG": Exchange.SSE, "XSHE": Exchange.SZSE}[mic]
            bar = BarData(gateway_name="RESEARCH_PROJECTION", symbol=symbol,
                          exchange=exchange, interval=Interval.DAILY,
                          datetime=datetime.fromisoformat(row["bar_start_utc"]).astimezone(ZoneInfo("Asia/Shanghai")),
                          volume=float(row["volume"]), turnover=float(row["amount"]),
                          open_price=float(row["open"]), high_price=float(row["high"]),
                          low_price=float(row["low"]), close_price=float(row["close"]))
            groups.setdefault((symbol, exchange), []).append(bar)
    count = 0
    for (symbol, exchange), bars in groups.items():
        bars.sort(key=lambda x: x.datetime)
        start, end = bars[0].datetime, bars[-1].datetime
        expected = [(b.datetime, b.close_price, b.volume) for b in bars]
        db.save_bar_data(bars)
        read = db.load_bar_data(symbol, exchange, Interval.DAILY, convert_tz(start), convert_tz(end))
        actual = [(b.datetime, b.close_price, b.volume) for b in read]
        if actual != expected:
            raise ValueError(f"PROJECTION_ROUNDTRIP_MISMATCH: expected={expected!r}; actual={actual!r}")
        count += len(read)
    database = str(Path(db.db.database).resolve())
    db.db.close()
    return {"status": "verified", "bars": count, "database": database,
            "ui_validation": "pending", "source": str(csv_path)}


if __name__ == "__main__":
    print(json.dumps(project(sys.argv[1], sys.argv[2]), ensure_ascii=True))

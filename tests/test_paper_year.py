"""Paper-trading fidelity and one-year reporting tests.

The year test uses deterministic synthetic daily bars so it stays offline and
reproducible, while exercising the same T+1/fee/limit/slippage path as the
local paper session.
"""
import json
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from personal_quant.config import load_config
from personal_quant.execution.paper import PaperSession
from personal_quant.execution.paper_report import load_equity

ROOT = Path(__file__).resolve().parents[1]
STOCK = "XSHG.600000"


def _config(name="paper.toml"):
    config, _ = load_config(ROOT / "configs" / name)
    return config


def _session(tmp_path, bars, name, config=None, actions=None):
    config = config or _config()
    return PaperSession(tmp_path, config, bars, {"snapshot_id": name}, name, actions=actions)


def _bar(day, open_price, close_price, preclose, limits=True, volume=1_000_000, tradestatus="1",
         instrument=STOCK):
    open_price, close_price, preclose = (Decimal(str(value)) for value in
                                         (open_price, close_price, preclose))
    row = {
        "instrument_id": instrument, "trade_date": day,
        "open": str(open_price), "high": str(max(open_price, close_price)),
        "low": str(min(open_price, close_price)), "close": str(close_price),
        "preclose": str(preclose), "volume": str(volume), "amount": "0",
        "tradestatus": tradestatus,
    }
    if limits:
        row["upper_limit"] = str((preclose * Decimal("1.1")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
        row["lower_limit"] = str((preclose * Decimal("0.9")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    return row


def _five_days():
    days = ["2025-03-03", "2025-03-04", "2025-03-05", "2025-03-06", "2025-03-07"]
    closes = ["10", "10", "10.5", "10.5", "10.4"]
    return [_bar(day, close, close, "10" if index == 0 else closes[index - 1])
            for index, (day, close) in enumerate(zip(days, closes))]


def test_real_fees_and_adverse_slippage(tmp_path):
    bars = _five_days()
    with _session(tmp_path, bars, "fees") as session:
        session.submit("BUY", STOCK, 1000, "10.05")
        bought = session.advance()
        fill = bought["events"][0]
        assert fill["type"] == "FILL" and fill["price"] == "10.01"
        assert bought["fees"] == "5.10"
        assert bought["cash"] == "89984.90"
        session.submit("SELL", STOCK, 1000, "9.00")
        sold = session.advance()
        fill = sold["events"][0]
        assert fill["type"] == "FILL" and fill["price"] == "10.49"
        assert sold["fees"] == "15.45"
        assert sold["equity"] == "100464.55"


def test_etf_fee_override_has_no_stamp_tax(tmp_path):
    bars = [_bar("2025-03-03", "2", "2", "2", instrument="XSHG.510030"),
            _bar("2025-03-04", "2", "2", "2", instrument="XSHG.510030"),
            _bar("2025-03-05", "2", "2", "2", instrument="XSHG.510030")]
    config = _config()
    config["instruments"]["XSHG.510030"]["limit_pct"] = "0.10"
    config["strategy"]["instrument"] = "XSHG.510030"
    with _session(tmp_path, bars, "etf", config=config) as session:
        session.submit("BUY", "XSHG.510030", 1000, "2.01")
        bought = session.advance()
        assert bought["fees"] == "5.00"
        session.submit("SELL", "XSHG.510030", 1000, "1.81")
        sold = session.advance()
        # ETF：最低佣金 5 元，无印花税、无过户费。
        assert sold["fees"] == "10.00"


def test_same_day_volume_capacity_is_shared(tmp_path):
    bars = [_bar("2025-03-03", "10", "10", "10", volume=100_000),
            _bar("2025-03-04", "10", "10", "10", volume=100_000)]
    with _session(tmp_path, bars, "capacity") as session:
        session.submit("BUY", STOCK, 4000, "10.10")
        session.submit("BUY", STOCK, 4000, "10.10")
        filled = session.advance()
        quantities = [event["quantity"] for event in filled["events"] if event["type"] == "FILL"]
        # 100,000 × 5% = 5,000 股，两笔委托共享当日容量。
        assert sum(quantities) == 5000
        assert sorted(quantities) == [1000, 4000]
        assert sum(item["quantity"] for item in filled["positions"]) == 5000
        assert any(event.get("reason") == "PARTIAL_DAY_EXPIRED" for event in filled["events"])


def test_price_limit_inference_and_no_liquidity(tmp_path):
    config = _config()
    config["rules"]["price_limit_mode"] = "infer"
    bars = [
        _bar("2025-03-03", "10", "10", "10", limits=False),
        _bar("2025-03-04", "10.5", "10.5", "10", limits=False),
        _bar("2025-03-05", "11", "11", "10", limits=False),
        _bar("2025-03-06", "10", "10", "10", limits=False),
    ]
    with _session(tmp_path, bars, "infer", config=config) as session:
        session.submit("BUY", STOCK, 1000, "10.80")
        filled = session.advance()
        assert "PRICE_LIMITS_INFERRED" in [event["type"] for event in filled["events"]]
        assert any(event["type"] == "FILL" for event in filled["events"])
        # 下一日开盘等于 10*1.1 涨停价，买入无流动性。
        session.submit("BUY", STOCK, 100, "11.00")
        blocked = session.advance()
        assert any(event["type"] == "EXPIRED" and event["reason"] == "UPPER_LIMIT_NO_LIQUIDITY"
                   for event in blocked["events"])
        # 数据既无涨跌停价也无 preclose 时失败关闭，不猜测。
        session.submit("BUY", STOCK, 100, "11.00")
        missing_bar = dict(bars[3], upper_limit="", lower_limit="", preclose="")
        session.bars = [row if row["trade_date"] != "2025-03-06" else missing_bar
                        for row in session.bars]
        session.by_day["2025-03-06"][STOCK] = missing_bar
        failed = session.advance()
        assert any(event["type"] == "EXPIRED" and event["reason"] == "MISSING_PRICE_LIMITS"
                   for event in failed["events"])


def test_cash_dividend_record_ex_pay_lifecycle(tmp_path):
    with (ROOT / "tests/fixtures/bars.csv").open(encoding="utf-8", newline="") as handle:
        import csv
        bars = list(csv.DictReader(handle))
    actions = json.loads((ROOT / "tests/fixtures/corporate_actions.json").read_text(encoding="utf-8"))
    with _session(tmp_path, bars, "dividend", config=_config("demo.toml"), actions=actions) as session:
        session.submit("BUY", STOCK, 200, "11")
        session.advance()  # 01-06 买入，01-07 收盘登记
        record = session.advance()
        assert "DIVIDEND_ENTITLED" in [event["type"] for event in record["events"]]
        # 除权日：应收股利计入权益，但现金尚未到账。
        ex = session.advance()
        assert any(event["type"] == "DIVIDEND_RECEIVABLE" and event["amount"] == "40.00"
                   for event in ex["events"])
        assert ex["receivable"] == "40.00"
        assert ex["cash"] == "7999.00"
        assert ex["equity"] == "10199.00"
        paid = session.advance()
        assert any(event["type"] == "DIVIDEND_PAID" and event["amount"] == "40.00"
                   for event in paid["events"])
        assert paid["receivable"] == "0.00"
        assert paid["cash"] == "8039.00"
        assert paid["equity"] == "10199.00"
    # 重启后权益与应收一致，且不会重复派息。
    with _session(tmp_path, bars, "dividend", config=_config("demo.toml"), actions=actions) as reopened:
        status = reopened.status()
        assert status["equity"] == "10199.00" and status["receivable"] == "0.00"
        assert status["cash"] == "8039.00"


def test_dividend_payment_is_idempotent_after_crash(tmp_path):
    bars = [_bar("2025-03-03", "10", "10", "10"),
            _bar("2025-03-04", "10", "10", "10"),
            _bar("2025-03-05", "10", "10", "10"),
            _bar("2025-03-06", "10", "10", "10")]
    actions = [{
        "event_id": "CRASH_DIV", "kind": "cash_dividend", "instrument_id": STOCK,
        "record_date": "2025-03-04", "ex_date": "2025-03-05",
        "pay_date": "2025-03-06", "cash_per_share": "0.20",
    }]
    with _session(tmp_path, bars, "crash", actions=actions) as session:
        session.submit("BUY", STOCK, 200, "10.05")
        session.advance()  # 03-04 开盘成交并在收盘登记
        ex = session.advance()
        assert ex["receivable"] == "40.00"
        # 模拟崩溃：现金已入账，但 state 尚未保存。
        session.broker.credit_cash("40", reason="CASH_DIVIDEND",
                                   payload={"event_id": "CRASH_DIV", "instrument_id": STOCK})
        paid = session.advance()
        assert not any(event["type"] == "DIVIDEND_PAID" for event in paid["events"])
        assert paid["cash"] == "98032.98"
        assert paid["receivable"] == "0.00"
        assert paid["equity"] == "100032.98"


def _business_days(start, count):
    days, cursor = [], start
    while len(days) < count:
        if cursor.weekday() < 5:
            days.append(cursor.isoformat())
        cursor += timedelta(days=1)
    return days


def _year_bars(sessions):
    bars, previous = [], Decimal("10.00")
    for index, day in enumerate(sessions):
        close = (Decimal("10") + Decimal(index) * Decimal("0.002")
                 + Decimal("0.4") * Decimal(index % 21) / Decimal("21"))
        close = close.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        opening = (previous * (Decimal("1") + Decimal("0.001") * (index % 5 - 2))).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP)
        bars.append(_bar(day, opening, close, previous))
        previous = close
    return bars


def test_one_year_run_full_ledger_and_weekly_monthly_report(tmp_path):
    sessions = _business_days(date(2025, 1, 2), 252)
    bars = _year_bars(sessions)
    with _session(tmp_path, bars, "year") as session:
        session.submit("BUY", STOCK, 1000, "10.90")
        sell_day = sessions[100]
        for index in range(1, len(sessions)):
            if sessions[index - 1] == sell_day:
                limit = (Decimal(bars[index - 1]["preclose"]) * Decimal("0.95")).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP)
                session.submit("SELL", STOCK, 500, str(limit))
            result = session.advance()
            assert result["status"] == "ready"
            assert result["date"] == sessions[index]
        assert result["next_date"] is None
        assert result["events"] == [] or isinstance(result["events"], list)

        # 权益账本不随 state.history 的 250 条上限截断。
        assert len(session.equity) == len(sessions) == 252
        assert len(session.state["history"]) == 250
        equity_file = session.directory / "equity.jsonl"
        assert len(equity_file.read_text(encoding="utf-8").strip().splitlines()) == 252
        cleared = load_equity(equity_file, "100000")
        assert cleared[0]["date"] == sessions[0] and cleared[-1]["date"] == sessions[-1]

        analysis = session._analysis_payload()
        assert analysis["overall"]["trading_days"] == 252
        assert analysis["overall"]["trades"] == 2
        assert analysis["overall"]["fees"] > 0
        assert analysis["overall"]["realized"]["count"] == 1
        assert 50 <= len(analysis["weekly"]) <= 53
        assert len(analysis["monthly"]) == 12
        assert analysis["last_week"]["days"] >= 1
        assert isinstance(analysis["last_month"]["return"], float)
        assert analysis["overall"]["benchmark"]["return"] is not None

        report = session.state["analysis"]
        latest = session.root / report["latest_report"]
        packed = session.root / report["json"]
        assert latest.exists() and packed.exists()
        html = latest.read_text(encoding="utf-8")
        assert "周度分析" in html and "月度分析" in html and "最近一周" in html
        assert json.loads(packed.read_text(encoding="utf-8"))["end"] == sessions[-1]
        final_equity = result["equity"]
        assert result["periods"]["last_week"]["period"]
        assert result["periods"]["last_month"]["period"]

    with _session(tmp_path, bars, "year") as reopened:
        status = reopened.status()
        assert status["equity"] == final_equity
        assert len(reopened.equity) == 252
        regenerated = reopened.generate_report()
        assert regenerated["status"] == "ok"
        assert (reopened.root / regenerated["latest_report"]).exists()

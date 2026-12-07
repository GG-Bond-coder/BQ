from copy import deepcopy
from decimal import Decimal

import pytest

from personal_quant.backtest.engine import run_backtest, instant
from personal_quant.domain.account import Account
from personal_quant.market.rules import FeeSchedule, InstrumentRules


I = "XSHG.600000"
DAYS = [f"2026-01-{day:02d}" for day in range(5, 10)]


def config():
    return {"mode": "replay", "initial_cash": "10000", "rules": {"participation_rate": ".1"}, "fees": {"fixed": "1"}, "instruments": {I: {"product": "stock", "lot_size": 100, "tick_size": ".01", "settlement_days": 1}}, "calendar": {"sessions": DAYS}}


def bars():
    prices = ["10", "10", "11", "10.80", "10.80"]
    return [{"instrument_id": I, "trade_date": day, "open": price, "close": price, "high": price, "low": price, "volume": 10000, "amount": "100000", "tradestatus": "1", "upper_limit": "20", "lower_limit": "1", "bar_start_utc": f"{day}T01:30:00Z", "bar_end_utc": f"{day}T07:00:00Z", "available_at": f"{day}T11:00:00Z"} for day, price in zip(DAYS, prices)]


def actions():
    return [{"event_id": "div1", "instrument_id": I, "record_date": DAYS[2], "ex_date": DAYS[3], "pay_date": DAYS[4], "cash_per_share": ".20"}]


def test_hand_calculated_five_day_ledger():
    result = run_backtest(bars(), config(), "hand_calculated", actions())
    assert [(r["cash"], r["receivable"], r["equity"]) for r in result["equity"]] == [("10000.00", "0.00", "10000.00"), ("7999.00", "0.00", "9999.00"), ("9098.00", "0.00", "10198.00"), ("9098.00", "20.00", "10198.00"), ("9118.00", "0.00", "10198.00")]
    assert [(r["quantity"], r["sellable"]) for r in result["positions"]] == [(0, 0), (200, 0), (100, 100), (100, 100), (100, 100)]
    assert result["summary"]["total_fees"] == "2.00"
    assert result["equity"][2]["withdrawable_cash"] == "7999.00"
    assert result["equity"][3]["withdrawable_cash"] == "9098.00"
    for order in result["orders"]:
        assert instant(order["data_available_at"]) <= instant(order["signal_at"]) < instant(order["submit_at"]) < instant(order["fill_at"])


def test_t1_and_fill_deduplication():
    account = Account(Decimal("10000"))
    assert account.fill("buy", I, "BUY", 200, "10", "1", 0)
    assert not account.fill("buy", I, "BUY", 200, "10", "1", 0)
    assert account.cash == Decimal("7999")
    rule = InstrumentRules.from_config(config(), I)
    assert rule.validate("SELL", 100, "10", account.sellable(I, 0)) == "INSUFFICIENT_SELLABLE_T1"
    with pytest.raises(ValueError, match="INSUFFICIENT_SELLABLE_T1"):
        account.fill("early_sell", I, "SELL", 100, "10", "1", 0)
    assert account.cash == Decimal("7999")
    assert account.fill("sell", I, "SELL", 100, "11", "1", 1)
    assert account.quantity(I) == 100
    assert account.cash == Decimal("9098")


@pytest.mark.parametrize("field,value,reason", [("tradestatus", "0", "SUSPENDED"), ("upper_limit", "10", "UPPER_LIMIT_NO_LIQUIDITY")])
def test_nontradable_buy_has_zero_fill(field, value, reason):
    sample = bars()
    sample[1][field] = value
    result = run_backtest(sample, config(), "hand_calculated")
    assert not result["fills"]
    assert result["orders"][0]["reason"] == reason


def test_lower_limit_has_zero_sell_fill():
    sample = bars()
    sample[2]["lower_limit"] = "11"
    result = run_backtest(sample, config(), "hand_calculated")
    assert len(result["fills"]) == 1
    assert result["orders"][1]["reason"] == "LOWER_LIMIT_NO_LIQUIDITY"


def test_missing_bar_is_not_filled_or_complete():
    sample = bars()
    del sample[1]
    result = run_backtest(sample, config(), "hand_calculated")
    assert result["orders"][0]["reason"] == "MISSING_BAR"
    assert not result["summary"]["data_complete"]
    assert any(e["type"] == "DATA_GAP" for e in result["events"])


def test_open_capacity_uses_past_not_today_volume():
    sample = bars()
    sample[0]["volume"] = 1000
    sample[1]["volume"] = 0
    result = run_backtest(sample, config(), "hand_calculated")
    assert result["fills"][0]["quantity"] == 100
    assert result["orders"][0]["reason"] == "PARTIAL_DAY_EXPIRED"
    assert result["orders"][0]["remaining_quantity"] == 100
    assert result["orders"][0]["capacity_source_end"] == DAYS[0]
    assert result["equity"][1]["frozen_cash"] == "0.00"
    changed = deepcopy(sample)
    changed[1]["volume"] = 999999999
    again = run_backtest(changed, config(), "hand_calculated")
    assert result["fills"][0] == again["fills"][0]


def test_delayed_publication_cannot_trade_previous_open():
    sample = bars()
    sample[0]["available_at"] = f"{DAYS[1]}T02:00:00Z"
    result = run_backtest(sample, config(), "buy_hold")
    assert result["fills"][0]["trade_date"] == DAYS[2]
    assert instant(result["orders"][0]["signal_at"]) < instant(result["orders"][0]["submit_at"])


def test_future_price_revision_does_not_change_earlier_signal():
    original = run_backtest(bars(), config())
    future = bars()
    for key in ["open", "close", "high", "low"]:
        future[-1][key] = "1000"
    changed = run_backtest(future, config())
    assert original["signals"][0] == changed["signals"][0]
    assert original["fills"][0] == changed["fills"][0]


def test_unordered_input_replays_identically():
    assert run_backtest(bars(), config(), "hand_calculated", actions()) == run_backtest(list(reversed(bars())), config(), "hand_calculated", actions())


def test_fees_order_minimum_vs_fill_minimum():
    order = FeeSchedule(minimum=Decimal("5"), commission_rate=Decimal(".001"), charge_unit="order")
    per_fill = FeeSchedule(minimum=Decimal("5"), commission_rate=Decimal(".001"), charge_unit="fill")
    assert order.incremental("BUY", 1000) + order.incremental("BUY", 1000, 1000) == Decimal("5")
    assert per_fill.incremental("BUY", 1000) + per_fill.incremental("BUY", 1000, 1000) == Decimal("10")


def test_dated_rules_and_fees():
    cfg = config()
    cfg["instruments"][I]["versions"] = [{"effective_from": "2020-01-01", "effective_to": "2026-01-06", "lot_size": 100}, {"effective_from": "2026-01-07", "lot_size": 200}]
    cfg["fees"]["versions"] = [{"effective_from": "2020-01-01", "effective_to": "2023-08-27", "stamp_tax_rate": ".001"}, {"effective_from": "2023-08-28", "stamp_tax_rate": ".0005"}]
    assert InstrumentRules.from_config(cfg, I, DAYS[0]).lot_size == 100
    assert InstrumentRules.from_config(cfg, I, DAYS[2]).lot_size == 200
    assert FeeSchedule.from_config(cfg, "2023-08-27").incremental("SELL", 10000) == Decimal("11")
    assert FeeSchedule.from_config(cfg, "2023-08-28").incremental("SELL", 10000) == Decimal("6")


def test_lot_tick_and_whole_odd_lot():
    rule = InstrumentRules.from_config(config(), I)
    assert rule.validate("BUY", 50, "10") == "INVALID_BUY_LOT"
    assert rule.validate("BUY", 100, "10.001") == "INVALID_TICK"
    assert rule.validate("SELL", 50, "10", 150) == "ODD_LOT_MUST_CLEAR"
    assert rule.validate("SELL", 150, "10", 150) is None


def test_unknown_product_and_live_config_rejected():
    cfg = config()
    cfg["instruments"][I]["product"] = "future"
    with pytest.raises(ValueError, match="UNSUPPORTED_PRODUCT"):
        run_backtest(bars(), cfg)
    cfg = config()
    cfg["mode"] = "live"
    with pytest.raises(ValueError, match="OFFLINE_ENGINE_ONLY"):
        run_backtest(bars(), cfg)


def test_cash_reservation_and_insufficient_funds():
    account = Account(Decimal("100"))
    account.reserve(60)
    assert account.available == Decimal("40")
    with pytest.raises(ValueError, match="INSUFFICIENT_CASH"):
        account.reserve(50)
    account.release(60)
    assert account.available == Decimal("100")
    cfg = config()
    cfg["initial_cash"] = "2000"
    result = run_backtest(bars(), cfg, "hand_calculated")
    assert result["orders"][0]["reason"] == "INSUFFICIENT_CASH"
    assert all(Decimal(row["cash"]) >= 0 for row in result["equity"])


def test_explicit_etf_t0_and_stock_t1():
    cfg = config()
    cfg["instruments"][I].update(product="etf", settlement_days=0)
    rule = InstrumentRules.from_config(cfg, I)
    account = Account(Decimal("10000"))
    account.fill("b", I, "BUY", 100, 10, 1, 0, rule.settlement_days)
    assert account.sellable(I, 0) == 100
    cfg["instruments"][I]["product"] = "stock"
    with pytest.raises(ValueError, match="STOCK_REQUIRES_T1"):
        InstrumentRules.from_config(cfg, I)


def test_unsupported_corporate_action_is_explicit():
    action = actions()
    action[0]["kind"] = "split"
    with pytest.raises(ValueError, match="UNSUPPORTED_CORPORATE_ACTION"):
        run_backtest(bars(), config(), corporate_actions=action)


def test_duplicate_bars_and_nonfinite_values_rejected():
    with pytest.raises(ValueError, match="DUPLICATE_BAR"):
        run_backtest(bars() + bars()[:1], config())
    sample = bars()
    sample[0]["open"] = "NaN"
    with pytest.raises(ValueError, match="NON_FINITE_DECIMAL"):
        run_backtest(sample, config())


def test_accounting_conservation():
    result = run_backtest(bars(), config(), "hand_calculated", actions())
    for row in result["equity"]:
        assert Decimal(row["equity"]) == Decimal(row["cash"]) + Decimal(row["market_value"]) + Decimal(row["receivable"])
        assert Decimal(row["available_cash"]) + Decimal(row["frozen_cash"]) == Decimal(row["cash"])


def test_end_of_data_order_expires():
    cfg = config()
    cfg["strategy"] = {"signal_delay_sessions": 5}
    result = run_backtest(bars(), cfg, "buy_hold")
    assert not result["fills"]
    assert result["orders"][0]["reason"] == "END_OF_DATA"


@pytest.mark.parametrize("field,value", [("upper_limit", None), ("upper_limit", ""), ("lower_limit", None), ("lower_limit", "")])
def test_missing_price_limits_fail_closed(field, value):
    sample = bars()
    sample[1][field] = value
    result = run_backtest(sample, config(), "hand_calculated")
    assert not result["fills"]
    assert result["orders"][0]["reason"] == "MISSING_PRICE_LIMITS"


def test_hand_calculated_explicit_instrument_with_multiple_symbols():
    cfg = config()
    etf = "XSHG.510030"
    cfg["instruments"][etf] = {"product": "etf", "lot_size": 100, "tick_size": ".001", "settlement_days": 1}
    cfg["strategy"] = {"instrument": I}
    etf_bars = deepcopy(bars())
    for bar in etf_bars:
        bar.update(instrument_id=etf, open="2", high="2", low="2", close="2")
    result = run_backtest(bars() + etf_bars, cfg, "hand_calculated", actions())
    assert {fill["instrument_id"] for fill in result["fills"]} == {I}
    assert result["summary"]["final_equity"] == "10198.00"


def test_strategy_instrument_must_be_configured():
    cfg = config()
    cfg["strategy"] = {"instrument": "XSHE.999999"}
    with pytest.raises(ValueError, match="UNCONFIGURED_STRATEGY_INSTRUMENT"):
        run_backtest(bars(), cfg, "hand_calculated")

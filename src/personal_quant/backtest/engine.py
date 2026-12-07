"""Daily open-proxy simulator. No production broker or network access exists here.

The event clock is independent of bar array order. Data publication is a separate
event from valuation; a delayed close can never generate an earlier signal.
"""
from collections import defaultdict
from datetime import datetime, timezone, timedelta
from decimal import Decimal, ROUND_FLOOR

from personal_quant.domain.account import Account, D, money
from personal_quant.market.rules import FeeSchedule, InstrumentRules


def instant(value):
    value = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if value.tzinfo is None:
        raise ValueError("TIMEZONE_REQUIRED")
    return value.astimezone(timezone.utc)


def iso(value):
    return value.isoformat().replace("+00:00", "Z")


def _at(day, time):
    return instant(f"{day}T{time}Z")


def run_backtest(bars, config, strategy="equal_weight", corporate_actions=None):
    """Return JSON-compatible deterministic account, order and event histories.

    Orders are DAY limit intents, tried once at the next open strictly after
    signal availability. Remaining volume expires (there is no queue inference).
    Cash dividends use record/ex/pay dates with zero tax unless supplied as a
    separate supported fee. Split/rights/spinoff events fail explicitly.
    """
    if strategy not in {"equal_weight", "buy_hold", "hand_calculated"}:
        raise ValueError("UNKNOWN_STRATEGY")
    if config.get("mode", "replay") not in {"replay", "paper"} or config.get("broker", {}).get("allow_live", False):
        raise ValueError("OFFLINE_ENGINE_ONLY")
    if not bars:
        raise ValueError("EMPTY_SNAPSHOT")
    bars = sorted((dict(b) for b in bars), key=lambda b: (b["trade_date"], b["instrument_id"]))
    days = sorted({b["trade_date"] for b in bars})
    configured_days = config.get("calendar", {}).get("sessions")
    if configured_days:
        if set(days) - set(configured_days):
            raise ValueError("BAR_OUTSIDE_CALENDAR")
        days = sorted(set(configured_days))
    universe = sorted(config.get("instruments", {}))
    if not universe:
        raise ValueError("UNCONFIGURED_INSTRUMENT")
    by_day = defaultdict(dict)
    for bar in bars:
        instrument, day = bar["instrument_id"], bar["trade_date"]
        if instrument not in universe:
            raise ValueError("UNCONFIGURED_INSTRUMENT")
        if instrument in by_day[day]:
            raise ValueError("DUPLICATE_BAR")
        available, end = instant(bar["available_at"]), instant(bar["bar_end_utc"])
        if available < end:
            raise ValueError("AVAILABLE_BEFORE_BAR_END")
        for key in ("open", "high", "low", "close"):
            if D(bar[key]) <= 0:
                raise ValueError("NON_POSITIVE_PRICE")
        if D(bar["low"]) > min(D(bar["open"]), D(bar["close"])) or D(bar["high"]) < max(D(bar["open"]), D(bar["close"])):
            raise ValueError("INVALID_OHLC")
        if D(bar["volume"]) < 0:
            raise ValueError("NEGATIVE_VOLUME")
        by_day[day][instrument] = bar
    actions = [dict(a) for a in (corporate_actions or [])]
    seen_actions = set()
    for action in actions:
        if action.get("kind", "cash_dividend") != "cash_dividend" or action.get("type", "cash_dividend") != "cash_dividend":
            raise ValueError("UNSUPPORTED_CORPORATE_ACTION")
        if action["event_id"] in seen_actions:
            raise ValueError("DUPLICATE_CORPORATE_ACTION")
        seen_actions.add(action["event_id"])
        if action["instrument_id"] not in universe or not (action["record_date"] < action["ex_date"] <= action["pay_date"]) or D(action["cash_per_share"]) < 0:
            raise ValueError("INVALID_CORPORATE_ACTION")
        if action.get("known_at") and instant(action["known_at"]) > _at(action["ex_date"], "01:30:00"):
            raise ValueError("LATE_CORPORATE_ACTION_UNSUPPORTED")
        if any(action[k] not in days for k in ("record_date", "ex_date", "pay_date")):
            raise ValueError("CORPORATE_ACTION_OUTSIDE_CALENDAR")
    initial_cash = money(config.get("initial_cash", "10000"))
    account = Account(initial_cash)
    result = {key: [] for key in ("orders", "fills", "positions", "equity", "signals", "events")}
    known, marks, pending, entitled = {}, {}, [], {}
    total_fees = Decimal("0")
    settings = config.get("strategy", {})
    primary = settings.get("instrument") or next((i for i in universe if config['instruments'][i].get('product') == 'stock'), universe[0])
    if primary not in universe:
        raise ValueError("UNCONFIGURED_STRATEGY_INSTRUMENT")
    fraction = D(settings.get("invest_fraction", ".8"))
    buffer = D(settings.get("limit_buffer", ".2"))
    participation = D(config.get("rules", {}).get("participation_rate", ".1"))
    slippage = D(config.get("rules", {}).get("slippage_bps", "0")) / 10000
    window = int(config.get("rules", {}).get("volume_lookback", 20))
    rebalance = int(settings.get("rebalance_days", 1))
    signal_delay = int(settings.get("signal_delay_sessions", 0))
    if not 0 <= fraction <= 1 or not 0 <= participation <= 1 or not 0 <= buffer < 1 or slippage < 0 or window < 1 or rebalance < 1 or signal_delay < 0:
        raise ValueError("INVALID_MODEL_PARAMETER")
    events = []
    for index, day in enumerate(days):
        events.append((_at(day, "01:30:00"), 0, index, "open"))
        events.append((_at(day, "07:00:00"), 1, index, "close"))
        if set(by_day[day]) == set(universe):
            publication = max(instant(b["available_at"]) for b in by_day[day].values())
            if signal_delay:
                delayed_index = index + signal_delay
                publication = max(publication, _at(days[delayed_index], "07:00:01")) if delayed_index < len(days) else publication + timedelta(days=36500)
            events.append((publication, 2, index, "publication"))
        else:
            result["events"].append({"trade_date": day, "type": "DATA_GAP", "reason": "INCOMPLETE_UNIVERSE", "instruments": ",".join(sorted(set(universe) - set(by_day[day])))})

    def state_event(day, kind, **extra):
        result["events"].append({"trade_date": day, "type": kind, **extra})

    def terminal(order, status, reason):
        order["status"], order["reason"] = status, reason
        order["remaining_quantity"] = order["quantity"] - order["filled_quantity"]

    for timestamp, _, session, event_type in sorted(events):
        day = days[session]
        today = by_day[day]
        if event_type == "open":
            account.settle()
            for action in actions:
                key = action["event_id"]
                if action["ex_date"] == day:
                    amount = money(D(action["cash_per_share"]) * entitled.get(key, 0))
                    account.receivable += amount
                    state_event(day, "DIVIDEND_RECEIVABLE", event_id=key, amount=str(amount))
                if action["pay_date"] == day:
                    amount = money(D(action["cash_per_share"]) * entitled.get(key, 0))
                    account.receivable -= amount
                    account.cash += amount
                    state_event(day, "DIVIDEND_PAID", event_id=key, amount=str(amount))
            executable = [o for o in pending if instant(o["signal_at"]) < timestamp and o["signal_date"] < day]
            # Sells fund buys; ties use stable instrument and order identity.
            executable.sort(key=lambda o: (o["side"] != "SELL", o["instrument_id"], o["order_id"]))
            for order in executable:
                pending.remove(order)
                instrument, side = order["instrument_id"], order["side"]
                order["submit_at"] = iso(timestamp)
                order["trade_date"] = day
                try:
                    rule = InstrumentRules.from_config(config, instrument, day)
                    fees = FeeSchedule.from_config(config, day, rule.product)
                except ValueError as error:
                    terminal(order, "REJECTED", str(error))
                    continue
                reason = rule.validate(side, order["quantity"], order["limit_price"], account.sellable(instrument, session))
                if reason:
                    terminal(order, "REJECTED", reason)
                    continue
                bar = today.get(instrument)
                if bar is None:
                    terminal(order, "EXPIRED", "MISSING_BAR")
                    continue
                if str(bar.get("tradestatus", "1")) != "1":
                    terminal(order, "EXPIRED", "SUSPENDED")
                    continue
                upper, lower = bar.get("upper_limit"), bar.get("lower_limit")
                if upper in (None, "") or lower in (None, ""):
                    terminal(order, "EXPIRED", "MISSING_PRICE_LIMITS")
                    continue
                opening = D(bar["open"])
                if side == "BUY" and upper not in (None, "") and opening >= D(upper):
                    terminal(order, "EXPIRED", "UPPER_LIMIT_NO_LIQUIDITY")
                    continue
                if side == "SELL" and lower not in (None, "") and opening <= D(lower):
                    terminal(order, "EXPIRED", "LOWER_LIMIT_NO_LIQUIDITY")
                    continue
                raw_price = opening * (1 + slippage if side == "BUY" else 1 - slippage)
                price = (raw_price / rule.tick_size).to_integral_value(rounding="ROUND_CEILING" if side == "BUY" else "ROUND_FLOOR") * rule.tick_size
                limit = D(order["limit_price"])
                if limit > D(upper) or limit < D(lower):
                    terminal(order, "REJECTED", "LIMIT_PRICE_OUT_OF_RANGE")
                    continue
                if price <= 0 or (side == "BUY" and price > limit) or (side == "SELL" and price < limit):
                    terminal(order, "EXPIRED", "LIMIT_NOT_MARKETABLE")
                    continue
                if (upper not in (None, "") and price > D(upper)) or (lower not in (None, "") and price < D(lower)):
                    terminal(order, "EXPIRED", "EXECUTION_OUTSIDE_PRICE_LIMIT")
                    continue
                history = [b for b in bars if b["instrument_id"] == instrument and b["trade_date"] < day and instant(b["available_at"]) < timestamp and str(b.get("tradestatus", "1")) == "1"][-window:]
                capacity = int(sum(D(b["volume"]) for b in history) / len(history) * participation) if history else 0
                quantity = min(order["quantity"], capacity)
                if side == "BUY" or quantity != account.sellable(instrument, session):
                    quantity = quantity // rule.lot_size * rule.lot_size
                order["capacity_quantity"] = capacity
                order["capacity_source_end"] = history[-1]["trade_date"] if history else ""
                if quantity <= 0:
                    terminal(order, "EXPIRED", "NO_PAST_LIQUIDITY")
                    continue
                # Reserve the full remaining limit budget before any execution.
                reserve = money(limit * order["quantity"] + fees.incremental(side, limit * order["quantity"])) if side == "BUY" else Decimal("0")
                if reserve > account.available:
                    terminal(order, "REJECTED", "INSUFFICIENT_CASH")
                    continue
                account.reserve(reserve)
                state_event(day, "ORDER_RESERVED", order_id=order["order_id"], cash_frozen=str(reserve), sell_quantity=order["quantity"] if side == "SELL" else 0)
                fee = fees.incremental(side, money(price * quantity))
                # Single open-proxy fill then DAY expiry releases the whole reservation.
                account.release(reserve)
                fill_id = f"{order['order_id']}-F1"
                account.fill(fill_id, instrument, side, quantity, price, fee, session, rule.settlement_days)
                total_fees += fee
                order["filled_quantity"] = quantity
                order["fill_at"] = iso(timestamp + timedelta(microseconds=1))
                order["fee"] = str(fee)
                terminal(order, "FILLED" if quantity == order["quantity"] else "EXPIRED", "FILLED" if quantity == order["quantity"] else "PARTIAL_DAY_EXPIRED")
                result["fills"].append({"fill_id": fill_id, "order_id": order["order_id"], "instrument_id": instrument, "trade_date": day, "side": side, "quantity": quantity, "price": str(price), "notional": str(money(price * quantity)), "fee": str(fee), "fill_at": order["fill_at"]})
                state_event(day, "RESERVATION_RELEASED", order_id=order["order_id"], cash_frozen="0.00")
        elif event_type == "close":
            for instrument, bar in today.items():
                marks[instrument] = D(bar["close"])
            for action in actions:
                if action["record_date"] == day:
                    entitled[action["event_id"]] = account.quantity(action["instrument_id"])
                    state_event(day, "DIVIDEND_REGISTERED", event_id=action["event_id"], quantity=entitled[action["event_id"]])
            equity = account.equity(marks)
            result["equity"].append({"trade_date": day, "equity": str(equity), "cash": str(account.cash), "available_cash": str(account.available), "frozen_cash": str(money(account.frozen)), "receivable": str(money(account.receivable)), "pending_settlement": str(money(account.sale_unsettled)), "withdrawable_cash": str(money(account.withdrawable)), "market_value": str(money(equity - account.cash - account.receivable)), "stale_valuation": any(i not in today and account.quantity(i) for i in universe)})
            for instrument in universe:
                quantity = account.quantity(instrument)
                result["positions"].append({"trade_date": day, "instrument_id": instrument, "quantity": quantity, "sellable": account.sellable(instrument, session), "price": str(marks.get(instrument, Decimal("0"))), "market_value": str(money(marks.get(instrument, Decimal("0")) * quantity)), "stale": instrument not in today or str(today[instrument].get("tradestatus", "1")) != "1"})
        else:
            # Never let a late historical release replace a newer visible bar.
            if any(known.get(i, {}).get("trade_date", "") >= day for i in universe):
                state_event(day, "SIGNAL_SKIPPED", reason="SUPERSEDED_PUBLICATION")
                continue
            known.update(today)
            if session % rebalance and strategy == "equal_weight":
                continue
            targets = {}
            if strategy == "hand_calculated":
                if session == 0:
                    targets[primary] = account.quantity(primary) + 200
                elif session == 1:
                    targets[primary] = max(0, account.quantity(primary) - 100)
            elif strategy == "buy_hold":
                if session == 0:
                    rule = InstrumentRules.from_config(config, primary, day)
                    targets[primary] = int(initial_cash * fraction / D(known[primary]["close"]) / rule.lot_size) * rule.lot_size
            else:
                visible_prices = {i: D(known[i]["close"]) for i in universe}
                budget = account.equity(visible_prices) * fraction / len(universe)
                for instrument in universe:
                    rule = InstrumentRules.from_config(config, instrument, day)
                    targets[instrument] = int(budget / visible_prices[instrument] / rule.lot_size) * rule.lot_size
            for instrument, target in sorted(targets.items()):
                committed = sum((1 if o["side"] == "BUY" else -1) * o["quantity"] for o in pending if o["instrument_id"] == instrument)
                delta = target - account.quantity(instrument) - committed
                signal_id = f"S{len(result['signals']) + 1:06d}"
                result["signals"].append({"signal_id": signal_id, "instrument_id": instrument, "trade_date": day, "data_available_at": iso(timestamp), "signal_at": iso(timestamp), "target_quantity": target, "delta_quantity": delta})
                if not delta:
                    continue
                side = "BUY" if delta > 0 else "SELL"
                rule = InstrumentRules.from_config(config, instrument, day)
                price = D(known[instrument]["close"]) * (1 + buffer if side == "BUY" else 1 - buffer)
                limit = rule.rounded_price(price, side)
                order = {"order_id": f"O{len(result['orders']) + 1:06d}", "signal_id": signal_id, "instrument_id": instrument, "signal_date": day, "trade_date": "", "data_available_at": iso(timestamp), "signal_at": iso(timestamp), "submit_at": "", "fill_at": "", "side": side, "quantity": abs(delta), "filled_quantity": 0, "remaining_quantity": abs(delta), "limit_price": str(limit), "fee": "0.00", "status": "CREATED", "reason": "AWAITING_NEXT_SESSION", "capacity_quantity": 0, "capacity_source_end": ""}
                result["orders"].append(order)
                pending.append(order)
    for order in pending:
        terminal(order, "EXPIRED", "END_OF_DATA")
    final_equity = D(result["equity"][-1]["equity"])
    result["summary"] = {"strategy": strategy, "initial_cash": str(initial_cash), "final_equity": str(final_equity), "total_return": float(final_equity / initial_cash - 1) if initial_cash else None, "total_fees": str(money(total_fees)), "order_count": len(result["orders"]), "fill_count": len(result["fills"]), "unfilled_quantity": sum(o["remaining_quantity"] for o in result["orders"]), "data_complete": all(set(by_day[d]) == set(universe) for d in days), "trading_days": len(days)}
    result["assumptions"] = ["Offline synthetic/example rules; exchange and broker terms require independent validation.", "Raw prices; DAY limit intents; next open strictly after data availability; sell orders before buys.", "Opening capacity uses only previously available daily volumes; current-day full volume is never consulted.", "No inferred queue priority; adverse limit opens have zero fills; partial remainder expires immediately.", "Cash dividends supported at record/ex/pay dates with no tax; splits/rights/spinoffs explicitly unsupported.", "No external cash flows; stale prices are valuation-only, never tradable bars.", "Cash available, frozen, sale-unsettled, receivable and withdrawable fields are distinct fixture accounting states."]
    return result

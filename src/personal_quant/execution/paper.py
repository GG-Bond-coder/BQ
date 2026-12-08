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
                 name: str = "default"):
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
                "history": [{"date": first, "equity": initial, "cash": initial}],
            }
        self.state = state
        if not self.state_path.exists():
            self._save()

    def _save(self):
        _write_json(self.state_path, self.state)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.broker.close()

    def _date(self) -> str:
        return str(self.state.get("last_date") or self.sessions[0])

    def _rule(self, instrument, day=None):
        return InstrumentRules.from_config(self.config, instrument, day or self._date())

    def _fees(self, day=None):
        return FeeSchedule.from_config(self.config, day or self._date())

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
                "price": str(price), "market_value": str(value),
            })
        equity = money(number(snapshot["cash"]) + market_value)
        initial = number(self.config.get("initial_cash", "10000"))
        last = self.state.get("last_date") or ""
        next_index = self.sessions.index(last) + 1 if last in self.sessions else 0
        return {
            "status": "ready",
            "session": self.name,
            "snapshot": self.manifest.get("snapshot_id") or self.manifest.get("alias") or "",
            "date": last or "尚未推进",
            "next_date": self.sessions[next_index] if next_index < len(self.sessions) else None,
            "cash": snapshot["cash"], "cash_frozen": snapshot["cash_frozen"],
            "cash_available": snapshot["cash_available"], "fees": snapshot["fees"],
            "market_value": str(market_value), "equity": str(equity),
            "total_return": float(equity / initial - 1) if initial else None,
            "positions": positions,
            "orders": [self._order_row(row) for row in snapshot["orders"]],
            "fills": snapshot["fills"],
            "history": (self.state.get("history") or [])[-60:],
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
        held = self.broker.get_snapshot()["positions"].get(instrument, {}).get("quantity", 0)
        reason = rule.validate(side, quantity, str(price), held if side == "SELL" else 0)
        if reason:
            raise ValueError(reason)
        notional = price * quantity
        fee = self._fees().incremental(side, notional)
        token = uuid.uuid4().hex
        order_id = self.broker.submit({
            "strategy_id": "manual", "decision_id": token, "intent_id": token,
            "instrument_id": instrument, "side": side, "quantity": quantity,
            "limit_price": str(price), "fee_reserve": str(fee or "1"),
        }, allow_unsettled_sell=True)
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
        for order in self.broker.get_snapshot()["orders"]:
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
                fees = self._fees(day)
            except ValueError as exc:
                self.broker.finish(order_id, "REJECTED", str(exc))
                events.append({"type": "REJECTED", "order_id": order_id, "reason": str(exc)})
                continue
            limit = number(order["limit_price"])
            reason = rule.validate(side, remaining, limit, self.broker.get_snapshot()["positions"].get(instrument, {}).get("sellable", 0))
            if reason:
                self.broker.finish(order_id, "EXPIRED", reason)
                events.append({"type": "EXPIRED", "order_id": order_id, "reason": reason})
                continue
            upper, lower = bar.get("upper_limit"), bar.get("lower_limit")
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
            price = rule.rounded_price(raw_price, side)
            if limit > number(upper) or limit < number(lower):
                self.broker.finish(order_id, "EXPIRED", "LIMIT_PRICE_OUT_OF_RANGE")
                events.append({"type": "EXPIRED", "order_id": order_id, "reason": "LIMIT_PRICE_OUT_OF_RANGE"})
                continue
            if side == "BUY" and price > limit or side == "SELL" and price < limit:
                self.broker.finish(order_id, "EXPIRED", "LIMIT_NOT_MARKETABLE")
                events.append({"type": "EXPIRED", "order_id": order_id, "reason": "LIMIT_NOT_MARKETABLE"})
                continue
            history = [row for row in self.bars
                       if row["instrument_id"] == instrument and row["trade_date"] < day
                       and str(row.get("tradestatus", "1")) == "1"][-window:]
            capacity = int(sum(number(row["volume"]) for row in history) / len(history) * participation) if history else 0
            quantity = min(remaining, capacity)
            if quantity > 0:
                quantity = quantity // rule.lot_size * rule.lot_size
            if quantity <= 0:
                self.broker.finish(order_id, "EXPIRED", "NO_PAST_LIQUIDITY")
                events.append({"type": "EXPIRED", "order_id": order_id, "reason": "NO_PAST_LIQUIDITY"})
                continue
            fee = fees.incremental(side, money(price * quantity))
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
            if quantity < remaining:
                self.broker.finish(order_id, "EXPIRED", "PARTIAL_DAY_EXPIRED")
        marks = dict(self.state.get("marks") or {})
        for instrument, row in today.items():
            marks[instrument] = str(row["close"])
        snapshot = self.broker.get_snapshot()
        market_value = sum(
            (number(marks.get(instrument, "0")) * position["quantity"]
             for instrument, position in snapshot["positions"].items()),
            Decimal("0"),
        )
        equity = money(number(snapshot["cash"]) + market_value)
        self.state["last_date"] = day
        self.state["marks"] = marks
        history = list(self.state.get("history") or [])
        history.append({"date": day, "equity": str(equity), "cash": snapshot["cash"]})
        self.state["history"] = history[-250:]
        self._save()
        result = self.status()
        result["events"] = events
        return result


def open_session(config_path, snapshot: str | None = None, name: str = "default",
                 root_override=None) -> PaperSession:
    config, root = load_config(config_path)
    if root_override:
        root = Path(root_override)
    catalog = resolve_path(root, config["data"]["catalog"])
    bars, manifest = load_snapshot(catalog, snapshot or config.get("dataset", "demo"))
    return PaperSession(root, config, bars, manifest, name=name)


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

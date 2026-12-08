"""Durable, single-writer offline broker with explicit fill events.

This is an execution-contract test implementation, not an exchange matcher.
Trade dates, fees and sellable release must be supplied by the market layer.
SQLite transactions own every ledger mutation. No network calls are made.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sqlite3
from decimal import Decimal, ROUND_HALF_UP
from typing import Protocol

from .reconcile import compare_snapshots


TERMINAL = {"FILLED", "CANCELED", "REJECTED", "EXPIRED"}
ACTIVE = {"SUBMITTING", "ACKED", "WORKING", "PARTIALLY_FILLED", "PENDING_CANCEL", "UNKNOWN"}


def money(value) -> Decimal:
    value = Decimal(str(value))
    if not value.is_finite():
        raise ValueError("NON_FINITE_MONEY")
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def number(value) -> Decimal:
    value = Decimal(str(value))
    if not value.is_finite():
        raise ValueError("NON_FINITE_NUMBER")
    return value


def integer(value) -> int:
    result = int(value)
    if number(value) != result:
        raise ValueError("NON_INTEGER_QUANTITY")
    return result


def canonical(value) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


class Broker(Protocol):
    def capabilities(self) -> dict: ...
    def submit(self, intent: dict) -> str: ...
    def cancel(self, client_order_id: str) -> None: ...
    def get_snapshot(self) -> dict: ...
    def subscribe_events(self, after_sequence: int = 0) -> list[dict]: ...


class _WriterLock:
    """An OS lock, automatically released even when the process dies."""

    def __init__(self, path: Path):
        self.file = path.open("a+b")
        self.file.seek(0, 2)
        if self.file.tell() == 0:
            self.file.write(b"0")
            self.file.flush()
        self.file.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self.file.close()
            raise RuntimeError("EXECUTOR_ALREADY_RUNNING") from exc

    def close(self):
        if self.file.closed:
            return
        self.file.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(self.file.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(self.file.fileno(), fcntl.LOCK_UN)
        self.file.close()


class LocalPaperBroker:
    def __init__(self, db_path, initial_cash="10000", mode="paper", account="SIM",
                 mark_restart=True):
        if mode not in {"paper", "replay"}:
            raise ValueError("OFFLINE_MODE_REQUIRED")
        cash = money(initial_cash)
        if cash < 0 or not account:
            raise ValueError("INVALID_ACCOUNT")
        self.path = Path(db_path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = _WriterLock(self.path.with_suffix(self.path.suffix + ".lock"))
        self.mode, self.account = mode, account
        try:
            self.db = sqlite3.connect(self.path, timeout=5)
            self.db.row_factory = sqlite3.Row
            self.db.executescript("""
                PRAGMA journal_mode=WAL;
                PRAGMA synchronous=FULL;
                CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS positions(
                  instrument_id TEXT PRIMARY KEY,quantity INTEGER NOT NULL,
                  sellable INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS orders(
                  client_order_id TEXT PRIMARY KEY,payload TEXT NOT NULL,
                  instrument_id TEXT NOT NULL,side TEXT NOT NULL,quantity INTEGER NOT NULL,
                  limit_price TEXT NOT NULL,fee_reserve TEXT NOT NULL,state TEXT NOT NULL,
                  filled_quantity INTEGER NOT NULL DEFAULT 0,fees_paid TEXT NOT NULL DEFAULT '0.00',
                  reserved_cash TEXT NOT NULL DEFAULT '0.00',reserved_quantity INTEGER NOT NULL DEFAULT 0,
                  broker_order_id TEXT,reason TEXT);
                CREATE TABLE IF NOT EXISTS fills(
                  business_key TEXT PRIMARY KEY,client_order_id TEXT NOT NULL,payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS events(
                  sequence INTEGER PRIMARY KEY AUTOINCREMENT,event_type TEXT NOT NULL,payload TEXT NOT NULL);
            """)
            with self.db:
                if self._meta("mode") is None:
                    for key, value in {"mode": mode, "account": account, "cash": str(cash),
                                       "stop": "0", "recovery_required": "0", "fees": "0.00"}.items():
                        self._set(key, value)
                elif self._meta("mode") != mode or self._meta("account") != account:
                    raise ValueError("DATABASE_ENVIRONMENT_ACCOUNT_MISMATCH")
                active = self.db.execute("SELECT client_order_id FROM orders WHERE state NOT IN ('FILLED','CANCELED','REJECTED','EXPIRED')").fetchall()
                if active and mark_restart:
                    self.db.execute("UPDATE orders SET state='UNKNOWN',reason='RESTART_REQUIRES_RECONCILIATION' WHERE state NOT IN ('FILLED','CANCELED','REJECTED','EXPIRED')")
                    self._set("recovery_required", "1")
                    self._event("RESTART_UNKNOWN", {"orders": [r[0] for r in active]})
        except BaseException:
            if hasattr(self, "db"):
                self.db.close()
            self._lock.close()
            raise

    def _meta(self, key):
        row = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    def _set(self, key, value):
        self.db.execute("INSERT INTO meta VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))

    def _event(self, kind, value):
        self.db.execute("INSERT INTO events(event_type,payload) VALUES (?,?)", (kind, canonical(value)))

    def _order(self, order_id):
        row = self.db.execute("SELECT * FROM orders WHERE client_order_id=?", (order_id,)).fetchone()
        if row is None:
            raise KeyError(order_id)
        return dict(row)

    def _frozen(self):
        return sum((number(r[0]) for r in self.db.execute("SELECT reserved_cash FROM orders")), Decimal(0))

    def _position(self, instrument):
        row = self.db.execute("SELECT quantity,sellable FROM positions WHERE instrument_id=?", (instrument,)).fetchone()
        return (row[0], row[1]) if row else (0, 0)

    def _position_set(self, instrument, quantity, sellable):
        self.db.execute("INSERT INTO positions VALUES (?,?,?) ON CONFLICT(instrument_id) DO UPDATE SET quantity=excluded.quantity,sellable=excluded.sellable", (instrument, quantity, sellable))

    def _sell_frozen(self, instrument):
        return self.db.execute("SELECT COALESCE(SUM(reserved_quantity),0) FROM orders WHERE instrument_id=?", (instrument,)).fetchone()[0]

    def capabilities(self):
        return {"mode": self.mode, "live": False, "orders": ["LIMIT"],
                "explicit_fill_events": True, "persistent_idempotency": True,
                "scope": "offline_execution_contract_fixture"}

    def submit(self, intent: dict, allow_unsettled_sell: bool = False) -> str:
        """Persist intent and reservations only; callers must deliver fills.

        Required keys: strategy_id, decision_id, intent_id, instrument_id, side,
        quantity, limit_price. fee_reserve defaults to 1 CNY. 模拟盘允许用已持有
        但尚未 T+1 结算的数量提交下一交易日卖单，撮合发生在下一会话。
        """
        required = {"strategy_id", "decision_id", "intent_id", "instrument_id", "side", "quantity", "limit_price"}
        if not required <= intent.keys():
            raise ValueError("MISSING_INTENT_FIELDS")
        payload = dict(intent)
        payload["quantity"] = integer(payload["quantity"])
        payload["limit_price"] = str(number(payload["limit_price"]))
        payload["fee_reserve"] = str(money(payload.get("fee_reserve", "1")))
        quantity, price, fee = payload["quantity"], number(payload["limit_price"]), money(payload["fee_reserve"])
        if quantity <= 0 or price <= 0 or fee < 0 or payload["side"] not in {"BUY", "SELL"}:
            raise ValueError("INVALID_INTENT")
        if any(not payload[k] for k in ("strategy_id", "decision_id", "intent_id", "instrument_id")):
            raise ValueError("EMPTY_INTENT_ID")
        identity = [self.mode, self.account] + [payload[k] for k in ("strategy_id", "decision_id", "intent_id")]
        order_id = f"{self.mode}-" + hashlib.sha256(canonical(identity).encode()).hexdigest()[:24]
        with self.db:
            existing = self.db.execute("SELECT payload FROM orders WHERE client_order_id=?", (order_id,)).fetchone()
            if existing:
                if existing[0] != canonical(payload):
                    raise ValueError("IDEMPOTENCY_CONFLICT")
                return order_id
            if self._meta("stop") == "1":
                raise RuntimeError("STOP_NEW_ORDERS")
            if self._meta("recovery_required") == "1" or self.db.execute("SELECT 1 FROM orders WHERE state='UNKNOWN' LIMIT 1").fetchone():
                raise RuntimeError("UNKNOWN_REQUIRES_RECONCILIATION")
            reserved_cash, reserved_quantity = Decimal(0), 0
            if payload["side"] == "BUY":
                reserved_cash = money(price * quantity + fee)
                if reserved_cash > money(self._meta("cash")) - self._frozen():
                    raise ValueError("INSUFFICIENT_CASH")
            else:
                held, sellable = self._position(payload["instrument_id"])
                reservable = held if allow_unsettled_sell else sellable
                if quantity > reservable - self._sell_frozen(payload["instrument_id"]):
                    raise ValueError("INSUFFICIENT_SELLABLE")
                reserved_quantity = quantity
            self.db.execute("""INSERT INTO orders(client_order_id,payload,instrument_id,side,quantity,
                            limit_price,fee_reserve,state,reserved_cash,reserved_quantity)
                            VALUES (?,?,?,?,?,?,?,'SUBMITTING',?,?)""",
                            (order_id, canonical(payload), payload["instrument_id"], payload["side"], quantity,
                             str(price), str(fee), str(reserved_cash), reserved_quantity))
            self._event("SUBMITTING", {"client_order_id": order_id, "intent": payload})
        return order_id

    def acknowledge(self, order_id, broker_order_id):
        with self.db:
            order = self._order(order_id)
            if order["broker_order_id"] not in {None, broker_order_id}:
                raise ValueError("BROKER_ORDER_ID_CONFLICT")
            state = "ACKED" if order["state"] == "SUBMITTING" else order["state"]
            self.db.execute("UPDATE orders SET broker_order_id=?,state=? WHERE client_order_id=?", (broker_order_id, state, order_id))
            self._event("ACKNOWLEDGED", {"client_order_id": order_id, "broker_order_id": broker_order_id})

    def record_fill(self, order_id, *, trade_id, trade_date, quantity, price, fee="0", channel="LOCAL") -> bool:
        """Apply an authoritative fill once, including a late post-cancel fill."""
        from datetime import date
        date.fromisoformat(trade_date)
        quantity, price, fee = integer(quantity), number(price), money(fee)
        if quantity <= 0 or price <= 0 or fee < 0 or not trade_id or not channel:
            raise ValueError("INVALID_FILL")
        key = canonical([self.account, trade_date, channel, trade_id])
        event = {"client_order_id": order_id, "trade_id": trade_id, "trade_date": trade_date,
                 "channel": channel, "quantity": quantity, "price": str(price), "fee": str(fee)}
        with self.db:
            old = self.db.execute("SELECT payload FROM fills WHERE business_key=?", (key,)).fetchone()
            if old:
                if old[0] != canonical(event):
                    raise ValueError("DUPLICATE_FILL_CONFLICT")
                return False
            order = self._order(order_id)
            remaining = order["quantity"] - order["filled_quantity"] - quantity
            if remaining < 0:
                raise ValueError("OVERFILL")
            if (order["side"] == "BUY" and price > number(order["limit_price"])) or (order["side"] == "SELL" and price < number(order["limit_price"])):
                raise ValueError("FILL_OUTSIDE_LIMIT")
            cash = money(self._meta("cash"))
            held, sellable = self._position(order["instrument_id"])
            cost = money(price * quantity)
            if order["side"] == "BUY":
                cash -= cost + fee
                held += quantity
            else:
                if quantity > held:
                    raise ValueError("FILL_EXCEEDS_POSITION")
                cash += cost - fee
                held -= quantity
                sellable = max(0, sellable - quantity)
            fees_paid = money(order["fees_paid"]) + fee
            was_terminal = order["state"] in TERMINAL
            state = "FILLED" if not remaining else (order["state"] if was_terminal or order["state"] in {"UNKNOWN", "PENDING_CANCEL"} else "PARTIALLY_FILLED")
            reserved_cash, reserved_quantity = Decimal(0), 0
            if remaining and not was_terminal:
                if order["side"] == "BUY":
                    reserved_cash = money(number(order["limit_price"]) * remaining + max(Decimal(0), money(order["fee_reserve"]) - fees_paid))
                else:
                    reserved_quantity = remaining
            self._set("cash", str(money(cash)))
            self._set("fees", str(money(self._meta("fees")) + fee))
            self._position_set(order["instrument_id"], held, sellable)
            self.db.execute("UPDATE orders SET state=?,filled_quantity=filled_quantity+?,fees_paid=?,reserved_cash=?,reserved_quantity=? WHERE client_order_id=?",
                            (state, quantity, str(fees_paid), str(reserved_cash), reserved_quantity, order_id))
            self.db.execute("INSERT INTO fills VALUES (?,?,?)", (key, order_id, canonical(event)))
            self._event("LATE_FILL" if was_terminal else "FILL", event)
            if cash < self._frozen() or sellable < self._sell_frozen(order["instrument_id"]):
                self._set("stop", "1")
                self._set("recovery_required", "1")
                self._event("RESERVATION_DEFICIT", {"client_order_id": order_id})
        return True

    def release_sellable(self, instrument_id, quantity):
        """Market-rule layer explicitly supplies settled sellable total."""
        quantity = integer(quantity)
        with self.db:
            held, _ = self._position(instrument_id)
            if not 0 <= quantity <= held or quantity < self._sell_frozen(instrument_id):
                raise ValueError("INVALID_SELLABLE_RELEASE")
            self._position_set(instrument_id, held, quantity)
            self._event("SELLABLE_RELEASE", {"instrument_id": instrument_id, "sellable": quantity})

    def cancel(self, order_id):
        with self.db:
            order = self._order(order_id)
            if order["state"] in TERMINAL:
                return
            if order["state"] == "UNKNOWN":
                raise RuntimeError("UNKNOWN_REQUIRES_RECONCILIATION")
            self.db.execute("UPDATE orders SET state='PENDING_CANCEL' WHERE client_order_id=?", (order_id,))
            self._event("CANCEL_REQUEST", {"client_order_id": order_id})

    def confirm_cancel(self, order_id):
        self.finish(order_id, "CANCELED", "CANCEL_CONFIRMED")

    def finish(self, order_id, state, reason):
        if state not in {"CANCELED", "REJECTED", "EXPIRED"}:
            raise ValueError("INVALID_TERMINAL_STATE")
        with self.db:
            order = self._order(order_id)
            if order["state"] == "FILLED":
                return
            self.db.execute("UPDATE orders SET state=?,reason=?,reserved_cash='0.00',reserved_quantity=0 WHERE client_order_id=?", (state, reason, order_id))
            self._event("TERMINAL", {"client_order_id": order_id, "state": state, "reason": reason})

    def mark_unknown(self, order_id, reason="ACK_TIMEOUT"):
        with self.db:
            order = self._order(order_id)
            if order["state"] not in TERMINAL:
                self.db.execute("UPDATE orders SET state='UNKNOWN',reason=? WHERE client_order_id=?", (reason, order_id))
                self._set("recovery_required", "1")
                self._event("UNKNOWN", {"client_order_id": order_id, "reason": reason})

    def stop(self):
        with self.db:
            self._set("stop", "1")
            self._event("STOP_NEW_ORDERS", {})

    def resume(self):
        with self.db:
            if self._meta("recovery_required") == "1":
                raise RuntimeError("UNKNOWN_REQUIRES_RECONCILIATION")
            self._set("stop", "0")
            self._event("RESUME_NEW_ORDERS", {})

    def get_snapshot(self):
        positions = {}
        for row in self.db.execute("SELECT * FROM positions ORDER BY instrument_id"):
            frozen = self._sell_frozen(row["instrument_id"])
            positions[row["instrument_id"]] = {"quantity": row["quantity"], "sellable": row["sellable"],
                                                "frozen": frozen,
                                                "available": max(0, row["sellable"] - frozen)}
        frozen = money(self._frozen())
        return {"environment": self.mode, "account": self.account, "complete": True,
                "cash": self._meta("cash"), "cash_frozen": str(frozen),
                "cash_available": str(money(self._meta("cash")) - frozen), "fees": self._meta("fees"),
                "positions": positions,
                "orders": [dict(row) for row in self.db.execute("SELECT * FROM orders ORDER BY client_order_id")],
                "fills": [json.loads(row[0]) for row in self.db.execute("SELECT payload FROM fills ORDER BY business_key")],
                "stopped": self._meta("stop") == "1", "recovery_required": self._meta("recovery_required") == "1"}

    def credit_cash(self, amount, reason="CASH_ADJUSTMENT", payload=None):
        """Credit an authoritative cash event (e.g. a cash dividend payment)."""
        amount = money(amount)
        if amount <= 0:
            raise ValueError("INVALID_CASH_ADJUSTMENT")
        with self.db:
            self._set("cash", money(Decimal(self._meta("cash")) + amount))
            self._event("CASH_ADJUSTMENT", {"reason": reason, "amount": str(amount),
                                            **(payload or {})})
        return self._meta("cash")

    def recover(self, authoritative: dict) -> dict:
        """Resolve UNKNOWN only with a complete, matching simulated channel snapshot.

        Input uses get_snapshot shape. Every local order must be represented and
        channel state must be confirmed. Missing fills must be delivered first;
        this method never silently overwrites balances or manufactures fills.
        """
        with self.db:
            current = self.get_snapshot()
            fields = ("environment", "account", "complete", "cash", "positions", "fills", "fees")
            expected = {k: current[k] for k in fields}
            actual = {k: authoritative[k] for k in fields if k in authoritative}
            # Reservations can change when a channel confirms cancellation.
            # Reconcile owned/settled quantities; recompute reservations below.
            expected["positions"] = {k: {f: v[f] for f in ("quantity", "sellable")}
                                     for k, v in current["positions"].items()}
            if "positions" in actual:
                actual["positions"] = {k: {f: v[f] for f in ("quantity", "sellable") if f in v}
                                       for k, v in actual["positions"].items()}
            result = compare_snapshots(expected, actual)
            order_rows = authoritative.get("orders", [])
            ids = [r.get("client_order_id") for r in order_rows]
            local_ids = {r["client_order_id"] for r in current["orders"]}
            if len(set(ids)) != len(ids) or set(ids) != local_ids:
                result["differences"].append({"field": "orders", "reason": "INCOMPLETE_ORDER_QUERY"})
            for order in order_rows:
                if order.get("state") not in (ACTIVE | TERMINAL) - {"UNKNOWN", "SUBMITTING"}:
                    result["differences"].append({"field": "orders.state", "reason": "UNCONFIRMED_STATE"})
                if order.get("client_order_id") in local_ids:
                    own = self._order(order["client_order_id"])
                    for field in ("instrument_id", "side", "quantity", "limit_price"):
                        if order.get(field) != own[field]:
                            result["differences"].append({"field": f"orders.{field}", "reason": "ORDER_IDENTITY_CONFLICT"})
                    if order.get("filled_quantity") != own["filled_quantity"]:
                        result["differences"].append({"field": "orders.filled_quantity", "reason": "MISSING_FILL_EVENTS"})
                    if order.get("state") == "FILLED" and own["filled_quantity"] != own["quantity"]:
                        result["differences"].append({"field": "orders.state", "reason": "UNSUPPORTED_FILLED_STATE"})
                    if own["state"] in TERMINAL and order.get("state") not in TERMINAL:
                        result["differences"].append({"field": "orders.state", "reason": "TERMINAL_STATE_REGRESSION"})
            result["matched"] = not result["differences"]
            if result["matched"]:
                for order in order_rows:
                    state, oid = order["state"], order["client_order_id"]
                    own = self._order(oid)
                    remaining = own["quantity"] - own["filled_quantity"]
                    reserved_cash = Decimal(0)
                    reserved_qty = 0
                    if state not in TERMINAL:
                        if own["side"] == "BUY":
                            reserved_cash = money(number(own["limit_price"]) * remaining + max(Decimal(0), money(own["fee_reserve"]) - money(own["fees_paid"])))
                        else:
                            reserved_qty = remaining
                    self.db.execute("UPDATE orders SET state=?,reason='RECONCILED',reserved_cash=?,reserved_quantity=? WHERE client_order_id=?", (state, str(reserved_cash), reserved_qty, oid))
                self._set("recovery_required", "0")
            else:
                self._set("recovery_required", "1")
            self._event("RECONCILIATION", result)
        return result

    def subscribe_events(self, after_sequence=0):
        return [{"sequence": row["sequence"], "event_type": row["event_type"],
                 "payload": json.loads(row["payload"])} for row in self.db.execute(
                    "SELECT * FROM events WHERE sequence>? ORDER BY sequence", (after_sequence,))]

    def backup(self, path):
        path = Path(path).resolve()
        if path == self.path:
            raise ValueError("BACKUP_MUST_USE_ANOTHER_PATH")
        path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(path) as target:
            self.db.backup(target)
        return str(path)

    def close(self):
        self.db.close()
        self._lock.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


class ReplayBroker(LocalPaperBroker):
    def __init__(self, db_path, initial_cash="10000", account="SIM"):
        super().__init__(db_path, initial_cash=initial_cash, mode="replay", account=account)

"""Fault-injection tests for the offline execution contract (P4 foundation)."""

import copy
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from personal_quant.execution import LocalPaperBroker, ReplayBroker, compare_snapshots


def intent(intent_id="one", **changes):
    result = {"strategy_id": "fixture", "decision_id": "D1", "intent_id": intent_id,
              "instrument_id": "XSHG.600000", "side": "BUY", "quantity": 200,
              "limit_price": "10", "fee_reserve": "1"}
    result.update(changes)
    return result


def fill(broker, oid, **changes):
    event = {"trade_id": "F1", "trade_date": "2026-01-06", "quantity": 200,
             "price": "10", "fee": "1"}
    event.update(changes)
    return broker.record_fill(oid, **event)


def test_submission_is_not_a_fill_and_idempotency(tmp_path):
    with LocalPaperBroker(tmp_path / "paper.db") as broker:
        oid = broker.submit(intent())
        assert broker.submit(intent()) == oid
        snap = broker.get_snapshot()
        assert len(snap["orders"]) == 1 and snap["fills"] == []
        assert snap["cash"] == "10000.00" and snap["cash_frozen"] == "2001.00"
        assert snap["cash_available"] == "7999.00" and snap["positions"] == {}
        with pytest.raises(ValueError, match="IDEMPOTENCY_CONFLICT"):
            broker.submit(intent(quantity=100))


def test_duplicate_fill_and_early_fill_ack_does_not_regress(tmp_path):
    with LocalPaperBroker(tmp_path / "paper.db") as broker:
        oid = broker.submit(intent())
        assert fill(broker, oid) is True
        assert fill(broker, oid) is False
        broker.acknowledge(oid, "channel-1")
        snap = broker.get_snapshot()
        assert snap["orders"][0]["state"] == "FILLED"
        assert snap["cash"] == "7999.00" and snap["cash_frozen"] == "0.00"
        assert snap["positions"]["XSHG.600000"]["quantity"] == 200
        assert snap["positions"]["XSHG.600000"]["sellable"] == 0
        assert snap["fees"] == "1.00" and len(snap["fills"]) == 1
        with pytest.raises(ValueError, match="DUPLICATE_FILL_CONFLICT"):
            fill(broker, oid, quantity=100)
        with pytest.raises(ValueError, match="INSUFFICIENT_SELLABLE"):
            broker.submit(intent("sell", side="SELL", quantity=100))


def test_sellable_release_and_cash_accounting(tmp_path):
    with LocalPaperBroker(tmp_path / "paper.db") as broker:
        buy = broker.submit(intent())
        fill(broker, buy)
        broker.release_sellable("XSHG.600000", 200)
        sell = broker.submit(intent("sell", side="SELL", quantity=100, limit_price="11"))
        assert broker.get_snapshot()["positions"]["XSHG.600000"]["available"] == 100
        fill(broker, sell, trade_id="F2", trade_date="2026-01-07", quantity=100, price="11")
        snap = broker.get_snapshot()
        assert snap["cash"] == "9098.00"
        assert snap["positions"]["XSHG.600000"] == {"quantity": 100, "sellable": 100, "frozen": 0, "available": 100}


def test_partial_cancel_race_and_late_fill(tmp_path):
    with LocalPaperBroker(tmp_path / "paper.db") as broker:
        oid = broker.submit(intent())
        fill(broker, oid, quantity=100)
        assert broker.get_snapshot()["cash_frozen"] == "1000.00"
        broker.cancel(oid)
        assert broker.get_snapshot()["orders"][0]["state"] == "PENDING_CANCEL"
        assert broker.get_snapshot()["cash_frozen"] == "1000.00"
        broker.confirm_cancel(oid)
        assert broker.get_snapshot()["cash_frozen"] == "0.00"
        fill(broker, oid, quantity=100, fee="0", trade_id="LATE")
        snap = broker.get_snapshot()
        assert snap["orders"][0]["state"] == "FILLED"
        assert snap["cash"] == "7999.00"
        assert broker.subscribe_events()[-1]["event_type"] == "LATE_FILL"


def test_late_fill_creating_budget_deficit_stops_new_orders(tmp_path):
    with LocalPaperBroker(tmp_path / "paper.db", initial_cash="2100") as broker:
        old = broker.submit(intent())
        broker.confirm_cancel(old)
        broker.submit(intent("new"))
        fill(broker, old)
        snap = broker.get_snapshot()
        assert snap["stopped"] and snap["recovery_required"]
        assert snap["cash_available"] == "-1902.00"
        with pytest.raises(RuntimeError, match="STOP_NEW_ORDERS"):
            broker.submit(intent("third"))


def test_restart_unknown_requires_complete_reconciliation(tmp_path):
    path = tmp_path / "paper.db"
    with LocalPaperBroker(path) as broker:
        oid = broker.submit(intent())
        broker.acknowledge(oid, "channel-1")
        authoritative = broker.get_snapshot()
    with LocalPaperBroker(path) as broker:
        assert broker.get_snapshot()["orders"][0]["state"] == "UNKNOWN"
        assert broker.submit(intent()) == oid  # retry reads existing, never resends
        with pytest.raises(RuntimeError, match="UNKNOWN"):
            broker.submit(intent("new"))
        incomplete = copy.deepcopy(authoritative)
        incomplete["complete"] = False
        assert not broker.recover(incomplete)["matched"]
        empty = copy.deepcopy(authoritative)
        empty["orders"] = []
        assert not broker.recover(empty)["matched"]
        assert broker.recover(authoritative)["matched"]
        assert not broker.get_snapshot()["recovery_required"]
        assert broker.get_snapshot()["orders"][0]["state"] == "ACKED"
        broker.submit(intent("new"))


def test_cancel_confirmed_while_offline_releases_reserve(tmp_path):
    path = tmp_path / "paper.db"
    with LocalPaperBroker(path) as broker:
        oid = broker.submit(intent())
        authoritative = broker.get_snapshot()
        authoritative["orders"][0]["state"] = "CANCELED"
        authoritative["orders"][0]["reserved_cash"] = "0.00"
    with LocalPaperBroker(path) as broker:
        assert broker.recover(authoritative)["matched"]
        assert broker.get_snapshot()["cash_frozen"] == "0.00"


def test_persistent_stop_and_mode_account_isolation(tmp_path):
    path = tmp_path / "paper.db"
    with LocalPaperBroker(path) as broker:
        broker.stop()
    with LocalPaperBroker(path) as broker:
        with pytest.raises(RuntimeError, match="STOP_NEW_ORDERS"):
            broker.submit(intent())
        broker.resume()
        broker.submit(intent())
    with pytest.raises(ValueError, match="MISMATCH"):
        ReplayBroker(path)
    with pytest.raises(ValueError, match="MISMATCH"):
        LocalPaperBroker(path, account="ANOTHER")
    with pytest.raises(ValueError, match="OFFLINE_MODE_REQUIRED"):
        LocalPaperBroker(path, mode="live")


def test_single_executor_lock_same_and_other_process(tmp_path):
    path = tmp_path / "paper.db"
    with LocalPaperBroker(path):
        with pytest.raises(RuntimeError, match="EXECUTOR_ALREADY_RUNNING"):
            LocalPaperBroker(path)
        code = "from personal_quant.execution import LocalPaperBroker; LocalPaperBroker(" + repr(str(path)) + ")"
        child = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        assert child.returncode != 0
        assert "EXECUTOR_ALREADY_RUNNING" in child.stderr
    with LocalPaperBroker(path):
        pass


def test_backup_restores_durable_ledger(tmp_path):
    path, backup = tmp_path / "paper.db", tmp_path / "backup.db"
    with LocalPaperBroker(path) as broker:
        oid = broker.submit(intent())
        fill(broker, oid)
        broker.stop()
        expected = broker.get_snapshot()
        assert broker.backup(backup) == str(backup.resolve())
    with LocalPaperBroker(backup) as restored:
        assert restored.get_snapshot() == expected
        assert compare_snapshots(expected, restored.get_snapshot())["matched"]


def test_reconcile_identifies_money_quantity_and_missing_fields():
    expected = {"complete": True, "cash": "100.00", "positions": {"X": {"quantity": 100}}, "fills": ["F1"]}
    assert compare_snapshots(expected, copy.deepcopy(expected))["matched"]
    actual = {"complete": True, "cash": "99.99", "positions": {"X": {"quantity": 101}}}
    result = compare_snapshots(expected, actual)
    assert not result["matched"]
    assert {x["field"] for x in result["differences"]} == {"cash", "positions.X.quantity", "fills"}
    assert not compare_snapshots({}, {})["matched"]


def test_invalid_fill_rolls_back_every_ledger_table(tmp_path):
    with LocalPaperBroker(tmp_path / "paper.db") as broker:
        oid = broker.submit(intent())
        before = broker.get_snapshot()
        with pytest.raises(ValueError, match="OVERFILL"):
            fill(broker, oid, quantity=201)
        assert broker.get_snapshot() == before
        with pytest.raises(ValueError, match="FILL_OUTSIDE_LIMIT"):
            fill(broker, oid, price="10.01")
        assert broker.get_snapshot() == before


def test_incomplete_or_conflicting_recovery_keeps_gate_closed(tmp_path):
    with LocalPaperBroker(tmp_path / "paper.db") as broker:
        oid = broker.submit(intent())
        broker.acknowledge(oid, "channel-1")
        snapshot = broker.get_snapshot()
        broker.mark_unknown(oid)
        wrong = copy.deepcopy(snapshot)
        wrong["orders"][0]["quantity"] += 100
        assert not broker.recover(wrong)["matched"]
        with pytest.raises(RuntimeError, match="UNKNOWN"):
            broker.resume()
        with pytest.raises(RuntimeError, match="UNKNOWN"):
            broker.submit(intent("new"))
        assert broker.recover(snapshot)["matched"]


def test_actual_process_death_releases_lock_but_marks_order_unknown(tmp_path):
    path = tmp_path / "crashed.db"
    code = ("import os; from personal_quant.execution import LocalPaperBroker; "
            f"b=LocalPaperBroker({str(path)!r}); b.submit({intent()!r}); os._exit(7)")
    child = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert child.returncode == 7
    with LocalPaperBroker(path) as broker:
        snap = broker.get_snapshot()
        assert len(snap["orders"]) == 1 and snap["orders"][0]["state"] == "UNKNOWN"
        assert snap["cash_frozen"] == "2001.00"
        assert snap["recovery_required"]


def test_fill_ids_separate_trade_dates_and_channels(tmp_path):
    with LocalPaperBroker(tmp_path / "paper.db") as broker:
        oid = broker.submit(intent(quantity=300))
        fill(broker, oid, quantity=100)
        fill(broker, oid, quantity=100, trade_date="2026-01-07", fee="0")
        fill(broker, oid, quantity=100, trade_date="2026-01-07", channel="OTHER", fee="0")
        assert len(broker.get_snapshot()["fills"]) == 3


def test_events_can_be_resumed_from_sequence(tmp_path):
    with ReplayBroker(tmp_path / "replay.db") as broker:
        oid = broker.submit(intent())
        first = broker.subscribe_events()[-1]["sequence"]
        fill(broker, oid)
        assert len(broker.subscribe_events(first)) == 1
        assert broker.subscribe_events(first)[0]["event_type"] == "FILL"

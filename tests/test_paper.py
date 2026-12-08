import csv
import json
from pathlib import Path

import pytest

from personal_quant.config import load_config
from personal_quant.execution.paper import PaperSession

ROOT = Path(__file__).resolve().parents[1]
I = "XSHG.600000"


def _bars():
    with (ROOT / "tests/fixtures/bars.csv").open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _session(tmp_path, name="default"):
    config, _ = load_config(ROOT / "configs/demo.toml")
    return PaperSession(tmp_path, config, _bars(), {"snapshot_id": "fixture"}, name)


def test_paper_buy_t1_then_sell(tmp_path):
    session = _session(tmp_path)
    status = session.status()
    assert status["date"] == "2026-01-05"
    assert status["next_date"] == "2026-01-06"
    order = session.submit("BUY", I, 200, "11")
    assert order["quantity"] == 200
    filled = session.advance()
    assert filled["date"] == "2026-01-06"
    assert [event["type"] for event in filled["events"]] == ["FILL"]
    assert filled["equity"] == "9999.00"
    position = filled["positions"][0]
    assert position["quantity"] == 200 and position["sellable"] == 0
    # T+1 未释放时仍可提交下一交易日卖单，撮合只在下一会话发生。
    session.submit("SELL", I, 100, "9")
    sold = session.advance()
    assert sold["date"] == "2026-01-07"
    assert sold["equity"] == "10198.00"
    assert sold["positions"][0]["quantity"] == 100
    assert sold["positions"][0]["sellable"] == 100
    session.broker.close()
    reopened = _session(tmp_path)
    assert reopened.status()["equity"] == "10198.00"
    assert len(reopened.status()["orders"]) == 2
    reopened.broker.close()


def test_paper_cancel_and_validation(tmp_path):
    session = _session(tmp_path, "cancel")
    with pytest.raises(ValueError, match="INVALID_BUY_LOT"):
        session.submit("BUY", I, 50, "10")
    with pytest.raises(ValueError, match="UNCONFIGURED_INSTRUMENT"):
        session.submit("BUY", "XSHG.999999", 100, "10")
    with pytest.raises(ValueError, match="INVALID_TICK"):
        session.submit("BUY", I, 100, "10.001")
    order = session.submit("BUY", I, 100, "11")
    assert session.cancel(order["order_id"])["status"] == "CANCELED"
    result = session.advance()
    assert not [event for event in result["events"] if event["type"] == "FILL"]
    assert result["positions"] == []
    session.broker.close()


def test_paper_reaches_end_of_snapshot(tmp_path):
    session = _session(tmp_path, "end")
    last = None
    for _ in range(5):
        last = session.advance()
    assert last["status"] == "end_of_data"
    assert last["next_date"] is None
    session.broker.close()


def test_paper_session_rejects_snapshot_mismatch(tmp_path):
    session = _session(tmp_path, "mismatch")
    session.broker.close()
    config, _ = load_config(ROOT / "configs/demo.toml")
    with pytest.raises(ValueError, match="PAPER_SNAPSHOT_MISMATCH"):
        PaperSession(tmp_path, config, _bars(), {"snapshot_id": "other"}, "mismatch")
    state = tmp_path / "local/paper/mismatch/state.json"
    value = json.loads(state.read_text(encoding="utf-8"))
    value["last_date"] = "2026-12-31"
    state.write_text(json.dumps(value), encoding="utf-8")
    with pytest.raises(ValueError, match="PAPER_STATE_DATE_NOT_IN_SNAPSHOT"):
        PaperSession(tmp_path, config, _bars(), {"snapshot_id": "fixture"}, "mismatch")

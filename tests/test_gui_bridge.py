import copy
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from personal_quant.gui_bridge import dispatch

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def project(tmp_path):
    for directory in ("configs", "tests/fixtures"):
        (tmp_path / directory).mkdir(parents=True)
    shutil.copy2(ROOT / "configs/demo.toml", tmp_path / "configs/demo.toml")
    for name in ("bars.csv", "corporate_actions.json"):
        shutil.copy2(ROOT / "tests/fixtures" / name, tmp_path / "tests/fixtures" / name)
    return {"root": str(tmp_path)}


def test_empty_status_is_read_only(project):
    root = Path(project["root"])
    result = dispatch("status", project)
    assert result["health"]["status"] == "empty"
    assert result["snapshots"] == result["runs"] == result["bars"] == []
    assert result["config"]["initial_cash"] == "10000"
    assert not (root / "local").exists()


def test_demo_real_rows_and_status(project):
    result = dispatch("demo", project)
    assert result["run"]["summary"]["final_equity"] == "10198.00"
    assert len(result["tables"]["fills"]) == 2
    assert result["tables"]["equity"][-1]["cash"] == "9118.00"
    assert len(result["bars"]) == 10
    assert result["provenance"]["synthetic"]
    status = dispatch("status", project)
    assert status["health"]["status"] == "ready"
    assert status["snapshots"][0]["alias"] == "demo"
    assert status["runs"][0]["final_equity"] == "10198.00"
    assert len(status["bars"]) == 10


def test_paper_actions_use_demo_snapshot(project):
    dispatch("demo", project)
    request = {**project, "snapshot": "demo", "session": "gui"}
    status = dispatch("paper_status", request)
    assert status["status"] == "ready" and status["next_date"] == "2026-01-06"
    order = dispatch("paper_submit", {**request, "side": "BUY",
                                      "instrument": "XSHG.600000",
                                      "quantity": 100, "limit_price": "11"})
    assert order["quantity"] == 100
    advanced = dispatch("paper_advance", request)
    assert advanced["date"] == "2026-01-06"
    assert [event["type"] for event in advanced["events"]] == ["FILL"]
    assert advanced["positions"][0]["quantity"] == 100
    assert advanced["positions"][0]["sellable"] == 0
    report = dispatch("paper_report", request)
    assert report["status"] == "ok"
    assert (Path(project["root"]) / report["latest_report"]).exists()


def test_run_overrides_never_mutate_config(project):
    dispatch("demo", project)
    file = Path(project["root"]) / "configs/demo.toml"
    original = file.read_bytes()
    request = {**project, "initial_cash": "20000", "strategy": "equal_weight",
               "invest_fraction": "0.5", "rebalance_days": 2}
    result = dispatch("run", request)
    assert result["run"]["summary"]["initial_cash"] == "20000.00"
    assert result["config"]["strategy"]["invest_fraction"] == "0.5"
    assert result["config"]["strategy"]["rebalance_days"] == 2
    assert file.read_bytes() == original


@pytest.mark.parametrize("overrides", [{"initial_cash": "nan"}, {"initial_cash": "-1"},
    {"invest_fraction": "2"}, {"invest_fraction": "nan"}, {"rebalance_days": "1.5"}, {"rebalance_days": 0}])
def test_invalid_controls_rejected(project, overrides):
    with pytest.raises(ValueError):
        dispatch("run", {**project, **overrides})


def test_load_run_checks_paths_and_hashes(project):
    result = dispatch("demo", project)
    directory = Path(result["run"]["directory"])
    loaded = dispatch("load_run", {**project, "directory": str(directory)})
    assert loaded["run"] == result["run"]
    assert loaded["tables"]["fills"] == result["tables"]["fills"]
    assert loaded["bars"] == result["bars"]
    with pytest.raises(ValueError, match="OUTSIDE_PROJECT"):
        dispatch("load_run", {**project, "directory": str(directory.parents[2])})
    with (directory / "fills.parquet").open("ab") as f:
        f.write(b"tampered")
    with pytest.raises(ValueError, match="HASH_MISMATCH"):
        dispatch("load_run", {**project, "directory": str(directory)})


def test_import_publishes_only_complete_snapshot(project):
    path = Path(project["root"]) / "tests/fixtures/bars.csv"
    result = dispatch("import", {**project, "file": str(path), "alias": "from_gui"})
    assert result["snapshot"]["alias"] == "from_gui"
    assert result["quality"]["complete"]
    assert result["runs"] == []
    assert dispatch("validate", project)["status"] == "passed"


def test_fetch_needs_explicit_network_action(project):
    with pytest.raises(ValueError, match="NETWORK_NOT_ENABLED"):
        dispatch("fetch", project)


def test_failure_is_single_line_json(project, tmp_path):
    request = tmp_path / "request.json"
    request.write_text(json.dumps({**project, "file": "absent.csv"}), encoding="utf-8")
    proc = subprocess.run([sys.executable, "-m", "personal_quant.gui_bridge", "import", "--request", str(request)],
                          capture_output=True, text=True, encoding="utf-8")
    assert proc.returncode == 1
    assert len(proc.stdout.splitlines()) == 1
    result = json.loads(proc.stdout)
    assert result["ok"] is False and result["error"] == "FileNotFoundError"
    assert proc.stderr == ""

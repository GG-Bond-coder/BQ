"""JSON subprocess boundary between the Qt shell and the research environment.

The Qt process never imports Arrow/DuckDB or runs a trading gateway. Each task
executes in the project's research interpreter and returns one UTF-8 JSON line.
"""
from __future__ import annotations

import argparse
from contextlib import redirect_stdout
import copy
from decimal import Decimal, InvalidOperation
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys

from personal_quant.config import load_config, resolve_path

ROOT = Path(__file__).resolve().parents[2]
TABLES = ("orders", "fills", "positions", "equity", "signals", "events")
ACTIONS = ("status", "demo", "run", "import", "validate", "load_run", "fetch", "sentiment_sync",
           "paper_status", "paper_submit", "paper_cancel", "paper_advance", "paper_report")


def _json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def _context(request):
    root = Path(request.get("root", ROOT)).resolve()
    if not root.is_dir():
        raise ValueError("PROJECT_ROOT_NOT_FOUND")
    config_path = resolve_path(root, request.get("config", "configs/demo.toml"))
    config, _ = load_config(config_path)
    return root, config_path, config, resolve_path(root, config["data"]["catalog"])


def _provenance(manifest):
    sources = manifest.get("sources", [])
    return {"sources": sources, "authorization": manifest.get("authorization", "unspecified"),
            "synthetic": bool(sources) and all(s == "synthetic" for s in sources)}


def _status(request):
    from personal_quant.data.store import load_snapshot
    root, config_path, config, catalog = _context(request)
    issues, aliases, snapshots = [], {}, []
    for pointer in sorted((catalog / "aliases").glob("*.json")):
        try:
            aliases.setdefault(_json(pointer)["snapshot_id"], []).append(pointer.stem)
        except (OSError, ValueError, KeyError) as exc:
            issues.append(f"{pointer.name}: {exc}")
    manifests = sorted((catalog / "snapshots").glob("*/manifest.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    for file in manifests:
        try:
            manifest = _json(file)
            names = aliases.get(manifest["snapshot_id"], [])
            snapshots.append({"id": manifest["snapshot_id"], "alias": names[0] if names else "",
                              "aliases": names, "row_count": manifest["row_count"],
                              "date_start": manifest.get("date_start"), "date_end": manifest.get("date_end"),
                              "source": ", ".join(manifest.get("sources", [])), **_provenance(manifest)})
        except (OSError, ValueError, KeyError) as exc:
            issues.append(f"snapshot {file.parent.name}: {exc}")
    runs = []
    for file in sorted((root / "local" / "runs").glob("*/summary.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:100]:
        try:
            summary = _json(file)
            manifest = _json(file.parent / "run_manifest.json")
            runs.append({"id": summary.get("run_id", file.parent.name),
                         "strategy": summary.get("strategy", manifest.get("strategy", "")),
                         "final_equity": summary.get("final_equity"), "total_return": summary.get("total_return"),
                         "report": str(file.parent / "report.html"), "directory": str(file.parent),
                         "source": ", ".join(manifest.get("snapshot", {}).get("sources", [])),
                         "synthetic": _provenance(manifest.get("snapshot", {}))["synthetic"]})
        except (OSError, ValueError, KeyError) as exc:
            issues.append(f"run {file.parent.name}: {exc}")
    bars = []
    selected = str(request.get("snapshot") or config.get("dataset", "demo"))
    if snapshots:
        if selected not in {s["id"] for s in snapshots} | {a for s in snapshots for a in s["aliases"]}:
            selected = snapshots[0]["id"]
        try:
            bars, _ = load_snapshot(catalog, selected)
        except (OSError, ValueError, KeyError) as exc:
            issues.append(f"Selected snapshot: {exc}")
    last_import, validation = {}, {}
    for name, target in (("last_import.json", last_import), ("validation.json", validation)):
        path = catalog / "quality" / name
        if path.exists():
            try:
                target.update(_json(path))
            except (OSError, ValueError) as exc:
                issues.append(f"{name}: {exc}")
    new_signals_blocked = last_import.get("status") == "failed" or validation.get("status") == "failed"
    sentiment = {}
    sentiment_path = root / "local" / "sentiment" / "latest.json"
    if sentiment_path.exists():
        try:
            sentiment = _json(sentiment_path)
        except (OSError, ValueError) as exc:
            sentiment = {"status": "error", "message": str(exc)}
    health = {"status": "degraded" if issues or new_signals_blocked else ("ready" if snapshots else "empty"),
              "mode": config["mode"], "network": "offline", "live_gateway": "not_loaded",
              "snapshot_count": len(snapshots), "run_count": len(runs), "issues": issues,
              "new_signals_blocked": new_signals_blocked, "last_import": last_import, "validation": validation,
              "source": config["data"].get("source", "unspecified")}
    return {"snapshots": snapshots, "runs": runs, "bars": bars, "selected_snapshot": selected,
            "config": {"initial_cash": str(config.get("initial_cash", "10000")),
                       "invest_fraction": str(config.get("strategy", {}).get("invest_fraction", ".8")),
                       "rebalance_days": config.get("strategy", {}).get("rebalance_days", 1),
                       "instrument": config.get("strategy", {}).get("instrument", ""),
                       "mode": config["mode"], "config_path": str(config_path)},
            "health": health, "sentiment": sentiment, "root": str(root)}


def _overrides(config, request):
    config = copy.deepcopy(config)
    if "initial_cash" in request:
        try:
            cash = Decimal(str(request["initial_cash"]))
        except InvalidOperation as exc:
            raise ValueError("INVALID_INITIAL_CASH") from exc
        if not cash.is_finite() or cash <= 0:
            raise ValueError("INITIAL_CASH_MUST_BE_POSITIVE")
        config["initial_cash"] = str(cash)
    settings = config.setdefault("strategy", {})
    if "invest_fraction" in request:
        try:
            fraction = Decimal(str(request["invest_fraction"]))
        except InvalidOperation as exc:
            raise ValueError("INVALID_INVEST_FRACTION") from exc
        if not fraction.is_finite() or not 0 <= fraction <= 1:
            raise ValueError("INVEST_FRACTION_OUT_OF_RANGE")
        settings["invest_fraction"] = str(fraction)
    if "rebalance_days" in request:
        days = Decimal(str(request["rebalance_days"]))
        if not days.is_finite() or days < 1 or days != days.to_integral_value():
            raise ValueError("REBALANCE_DAYS_MUST_BE_POSITIVE_INTEGER")
        settings["rebalance_days"] = int(days)
    return config


def _run(request):
    from personal_quant.backtest.engine import run_backtest
    from personal_quant.data.store import load_snapshot
    from personal_quant.research.report import write_run
    root, _, config, catalog = _context(request)
    config = _overrides(config, request)
    snapshot = str(request.get("snapshot", config.get("dataset", "demo")))
    bars, manifest = load_snapshot(catalog, snapshot)
    strategy = str(request.get("strategy", "equal_weight"))
    action_path = config["data"].get("corporate_actions")
    actions = _json(resolve_path(root, action_path)) if action_path else []
    result = run_backtest(bars, config, strategy, actions)
    run = write_run(result, config, manifest, root, strategy, actions, bars=bars)
    return {"run": run, "tables": {name: result.get(name, []) for name in TABLES},
            "bars": bars, "quality": manifest.get("quality", {}),
            "provenance": _provenance(manifest), "config": config}


def _load_run(request):
    import pyarrow.parquet as pq
    from personal_quant.data.store import load_snapshot
    root, _, _, _ = _context(request)
    directory = resolve_path(root, request["directory"])
    allowed = (root / "local" / "runs").resolve()
    if not directory.is_relative_to(allowed) or directory == allowed:
        raise ValueError("RUN_DIRECTORY_OUTSIDE_PROJECT")
    manifest = _json(directory / "run_manifest.json")
    summary = _json(directory / "summary.json")
    if directory.name != manifest.get("run_id") or directory.name != summary.get("run_id"):
        raise ValueError("RUN_ID_MISMATCH")
    tables = {}
    for name in TABLES:
        path = directory / f"{name}.parquet"
        if not path.resolve().is_relative_to(allowed):
            raise ValueError("RUN_TABLE_PATH_ESCAPE")
        expected = manifest.get("outputs", {}).get(path.name)
        if not expected or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError(f"RUN_FILE_HASH_MISMATCH:{path.name}")
        tables[name] = pq.read_table(path).to_pylist()
    bars, quality = [], copy.deepcopy(manifest.get("snapshot", {}).get("quality", {}))
    cfg = manifest.get("config", {})
    try:
        catalog = resolve_path(root, cfg["data"]["catalog"])
        bars, _ = load_snapshot(catalog, manifest["snapshot"]["snapshot_id"])
    except (OSError, KeyError, ValueError) as exc:
        quality["bars_warning"] = str(exc)
    return {"run": {"run_id": directory.name, "directory": str(directory),
                    "report": str(directory / "report.html"), "summary": summary},
            "tables": tables, "bars": bars, "quality": quality,
            "provenance": _provenance(manifest.get("snapshot", {})), "config": cfg}


def dispatch(action, request):
    if not isinstance(request, dict):
        raise ValueError("REQUEST_MUST_BE_OBJECT")
    if action == "status":
        return _status(request)
    if action == "run":
        return _run(request)
    if action == "load_run":
        return _load_run(request)
    root, config_path, config, catalog = _context(request)
    if action == "sentiment_sync":
        from personal_quant.sentiment.service import run_sync
        return run_sync(root / "configs" / "sentiment.toml", str(request.get("base_url") or ""),
                        allow_network=True, force=bool(request.get("force")))
    if action.startswith("paper_"):
        from personal_quant.execution import paper
        snapshot = str(request.get("snapshot") or config.get("dataset", "demo"))
        session = str(request.get("session") or "default")
        if action == "paper_status":
            return paper.paper_status(config_path, snapshot, session)
        if action == "paper_advance":
            return paper.paper_advance(config_path, snapshot, session)
        if action == "paper_submit":
            return paper.paper_submit(
                config_path, str(request["side"]), str(request["instrument"]),
                int(request["quantity"]), str(request["limit_price"]), snapshot, session,
            )
        if action == "paper_cancel":
            return paper.paper_cancel(config_path, str(request["order_id"]), snapshot, session)
        if action == "paper_report":
            return paper.paper_report(config_path, snapshot, session)
    if action in {"demo", "import", "validate"}:
        from personal_quant.data.store import import_csv, validate_catalog, create_snapshot
        if action == "validate":
            return validate_catalog(catalog, config)
        file = root / "tests" / "fixtures" / "bars.csv" if action == "demo" else resolve_path(root, request["file"])
        imported = import_csv(file, catalog, config)
        quality = validate_catalog(catalog, config)
        if quality.get("status") != "passed":
            from personal_quant.data.store import DataValidationError
            raise DataValidationError(quality)
        alias = str(request.get("alias", config.get("dataset", "demo")))
        snapshot = create_snapshot(catalog, config, alias=alias)
        if action == "demo":
            # Demo always uses its known hand-calculated parameters, not controls
            # the user may have changed for a different experiment.
            result = _run({"root": str(root), "config": str(config_path), "snapshot": snapshot["snapshot_id"],
                           "strategy": "hand_calculated", "initial_cash": "10000"})
        else:
            result = _status({**request, "snapshot": snapshot["snapshot_id"]})
        result.update({"import_result": imported, "snapshot": snapshot, "quality": quality})
        return result
    if action == "fetch":
        if request.get("allow_network") is not True:
            raise ValueError("NETWORK_NOT_ENABLED: explicit allow_network=true required")
        kind = request.get("kind", "stock-history")
        if kind not in {"stock-history", "stock-daily", "etf-daily", "calendar"}:
            raise ValueError("UNKNOWN_FETCH_KIND")
        command = [sys.executable, "-m", "personal_quant", "data", "fetch-baostock", "--config", str(config_path),
                   "--kind", kind, "--start", str(request["start"]), "--allow-network"]
        for key in ("code", "end"):
            if request.get(key):
                command.extend(["--" + key, str(request[key])])
        process = subprocess.run(command, cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=45)
        try:
            payload = json.loads(process.stdout)
        except ValueError as exc:
            raise RuntimeError("INVALID_PROVIDER_RESPONSE: " + process.stderr[-1000:]) from exc
        if process.returncode:
            raise RuntimeError(payload.get("message", "PROVIDER_FETCH_FAILED"))
        return payload
    raise ValueError("UNKNOWN_ACTION")


def main(argv=None):
    parser = argparse.ArgumentParser(description="One-task JSON bridge for BILLIONAIRE QUANT GUI")
    parser.add_argument("action", choices=ACTIONS)
    parser.add_argument("--request", help="UTF-8 JSON file; omitted means default project settings")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    diagnostics = io.StringIO()
    try:
        request = _json(args.request) if args.request else {}
        with redirect_stdout(diagnostics):
            payload = dispatch(args.action, request)
        ok = not (isinstance(payload, dict) and payload.get("status") == "failed")
        response = {"ok": ok, "action": args.action, "payload": payload}
        if not ok:
            response.update({"error": "ValidationFailed", "message": "数据校验未通过，请查看质量明细。"})
        exit_status = 0 if ok else 1
    except Exception as exc:
        response = {"ok": False, "action": args.action, "error": type(exc).__name__, "message": str(exc)}
        if getattr(exc, "report", None) is not None:
            response["report"] = exc.report
        exit_status = 1
    print(json.dumps(response, ensure_ascii=False, separators=(",", ":"), allow_nan=False, default=str))
    return exit_status


if __name__ == "__main__":
    raise SystemExit(main())

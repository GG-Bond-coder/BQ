"""Offline-first CLI. All network operations require an explicit flag."""
import argparse
import copy
import csv
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import subprocess
import sys

from personal_quant import __version__
from personal_quant.config import load_config, resolve_path


def emit(value):
    print(json.dumps(value, ensure_ascii=False, indent=2, default=str))


def parser():
    p = argparse.ArgumentParser(prog="personal-quant", description="本机日线研究与模拟账本；默认离线。")
    p.add_argument("--version", action="version", version=f"personal-quant {__version__}")
    groups = p.add_subparsers(dest="command", required=True)
    d = groups.add_parser("doctor", help="只读环境盘点")
    d.add_argument("--veighna-python")
    d.add_argument("--network", action="store_true", help="显式查询一日 BaoStock ETF 历史")
    d.add_argument("--output")
    data = groups.add_parser("data").add_subparsers(dest="action", required=True)
    for command in ("import-csv", "validate", "snapshot", "fetch-baostock", "export-vnpy"):
        q = data.add_parser(command)
        q.add_argument("--config", default="configs/demo.toml")
        if command == "import-csv": q.add_argument("--file", required=True)
        if command == "snapshot": q.add_argument("--alias", default="demo")
        if command == "export-vnpy":
            q.add_argument("--snapshot", default="demo")
            q.add_argument("--veighna-python", required=True)
        if command == "fetch-baostock":
            q.add_argument("--kind", choices=["stock-history", "stock-daily", "etf-daily", "calendar"], required=True)
            q.add_argument("--code")
            q.add_argument("--start", required=True)
            q.add_argument("--end")
            q.add_argument("--allow-network", action="store_true")
    for command in ("backtest", "replay"):
        q = groups.add_parser(command).add_subparsers(dest="action", required=True).add_parser("run")
        q.add_argument("--config", default="configs/demo.toml")
        q.add_argument("--snapshot", default="demo")
        q.add_argument("--strategy", choices=["equal_weight", "buy_hold", "hand_calculated"], default="equal_weight")
        q.add_argument("--stress", action="store_true")
    q = groups.add_parser("reconcile").add_subparsers(dest="action", required=True).add_parser("run")
    q.add_argument("--config", default="configs/demo.toml")
    q.add_argument("--session", required=True)
    q.add_argument("--expected")
    q.add_argument("--actual")
    sentiment = groups.add_parser("sentiment", help="公开论坛舆情抓取、分析与日报")
    sentiment_actions = sentiment.add_subparsers(dest="action", required=True)
    for command in ("fetch", "analyze", "daily", "status", "sync", "insights"):
        q = sentiment_actions.add_parser(command)
        q.add_argument("--config", default="configs/sentiment.toml")
        q.add_argument("--date", default=date.today().isoformat())
        if command in ("fetch", "daily", "sync"):
            q.add_argument("--allow-network", action="store_true")
        if command == "sync":
            q.add_argument("--base-url")
            q.add_argument("--force", action="store_true")
    q = sentiment_actions.add_parser("import")
    q.add_argument("--config", default="configs/sentiment.toml")
    q.add_argument("--date", default=date.today().isoformat())
    q.add_argument("--file", required=True)
    paper = groups.add_parser("paper", help="本地模拟盘：下单、撤单、推进交易日")
    paper_actions = paper.add_subparsers(dest="action", required=True)
    for command in ("status", "advance", "report"):
        q = paper_actions.add_parser(command)
        q.add_argument("--config", default="configs/demo.toml")
        q.add_argument("--snapshot", default="demo")
        q.add_argument("--session", default="default")
    q = paper_actions.add_parser("submit")
    q.add_argument("--config", default="configs/demo.toml")
    q.add_argument("--snapshot", default="demo")
    q.add_argument("--session", default="default")
    q.add_argument("--side", choices=["BUY", "SELL"], required=True)
    q.add_argument("--instrument", required=True)
    q.add_argument("--quantity", type=int, required=True)
    q.add_argument("--limit-price", required=True)
    q = paper_actions.add_parser("cancel")
    q.add_argument("--config", default="configs/demo.toml")
    q.add_argument("--snapshot", default="demo")
    q.add_argument("--session", default="default")
    q.add_argument("--order-id", required=True)
    return p


def dispatch(args):
    if args.command == "sentiment":
        from personal_quant.sentiment import service
        if args.action == "fetch":
            return service.run_fetch(args.config, args.date, allow_network=args.allow_network)
        if args.action == "import":
            return service.run_import(args.config, args.file, args.date)
        if args.action == "analyze":
            return service.run_analyze(args.config, args.date)
        if args.action == "insights":
            return service.run_insights(args.config, args.date)
        if args.action == "daily":
            return service.run_daily(args.config, args.date, allow_network=args.allow_network)
        if args.action == "status":
            return service.run_status(args.config)
        if args.action == "sync":
            return service.run_sync(args.config, args.base_url or "", allow_network=args.allow_network, force=args.force)
        raise ValueError("Unknown sentiment action")
    if args.command == "paper":
        from personal_quant.execution import paper
        if args.action == "status":
            return paper.paper_status(args.config, args.snapshot, args.session)
        if args.action == "advance":
            return paper.paper_advance(args.config, args.snapshot, args.session)
        if args.action == "report":
            return paper.paper_report(args.config, args.snapshot, args.session)
        if args.action == "submit":
            return paper.paper_submit(args.config, args.side, args.instrument,
                                      args.quantity, args.limit_price,
                                      args.snapshot, args.session)
        if args.action == "cancel":
            return paper.paper_cancel(args.config, args.order_id, args.snapshot, args.session)
        raise ValueError("Unknown paper action")
    if args.command == "doctor":
        from personal_quant.doctor import doctor
        result = doctor(Path.cwd(), args.veighna_python)
        if args.network:
            # Bounded child: SDK sockets cannot hang the main process.
            script = "from personal_quant.data.providers import BaoStockProvider;import json;p=BaoStockProvider(allow_network=True);r=p.etf_daily('2026-02-05');print(json.dumps({'row_count':len(r['rows']),'sample':[x for x in r['rows'] if x['instrument_id']=='XSHG.510030'],'metadata':r['metadata']},ensure_ascii=True,default=str))"
            try:
                proc = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=35)
                result["network"] = {"exit_status":proc.returncode,"stdout":proc.stdout,"stderr":proc.stderr}
                if proc.returncode: result['status'] = 'failed'
            except subprocess.TimeoutExpired:
                result["network"] = {"status":"timeout", "timeout_seconds":35}
                result['status'] = 'failed'
        if args.output:
            Path(args.output).parent.mkdir(parents=True, exist_ok=True)
            Path(args.output).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
        return result
    config, root = load_config(args.config)
    catalog = resolve_path(root, config["data"]["catalog"])
    if args.command == "data":
        from personal_quant.data.store import import_csv, validate_catalog, create_snapshot, load_snapshot
        if args.action == "import-csv": return import_csv(Path(args.file).resolve(), catalog, config)
        if args.action == "validate": return validate_catalog(catalog, config)
        if args.action == "snapshot": return create_snapshot(catalog, config, alias=args.alias)
        if args.action == "fetch-baostock":
            if not args.allow_network: raise ValueError("NETWORK_NOT_ENABLED: specify --allow-network")
            raw = root / "local" / "provider_responses"
            raw.mkdir(parents=True,exist_ok=True)
            import uuid
            target = raw / (args.kind+"_"+datetime.now().strftime('%Y%m%dT%H%M%S')+'_'+uuid.uuid4().hex[:8]+".json")
            spec = {"kind":args.kind,"start":args.start,"end":args.end,"code":args.code,"output":str(target)}
            proc = subprocess.run([sys.executable,"-m","personal_quant.data_worker",json.dumps(spec)],capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=35)
            if proc.returncode:
                raise ValueError("PROVIDER_FETCH_FAILED: "+proc.stderr)
            result = json.loads(target.read_text(encoding="utf-8"))
            if result["rows"] and args.kind != "calendar":
                normalized = target.with_suffix('.csv')
                keys = list(dict.fromkeys(k for r in result['rows'] for k in r))
                with normalized.open('w',encoding='utf-8',newline='') as f:
                    writer=csv.DictWriter(f,fieldnames=keys);writer.writeheader();writer.writerows(result['rows'])
                result['metadata']['normalized_csv'] = str(normalized)
            return {"status":"downloaded_not_published", "response":str(target), "rows":len(result["rows"]), "metadata":result["metadata"]}
        if args.action == "export-vnpy":
            bars, manifest = load_snapshot(catalog,args.snapshot)
            out = root / "local" / "projections" / manifest["snapshot_id"]
            out.mkdir(parents=True,exist_ok=True)
            file = out / "bars.csv"
            with file.open("w",encoding="utf-8",newline="") as f:
                writer=csv.DictWriter(f,fieldnames=list(bars[0]));writer.writeheader();writer.writerows(bars)
            script = Path(__file__).parent / "adapters" / "vnpy_projection.py"
            proc = subprocess.run([args.veighna_python,str(script),str(file),str(out)],capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=60)
            if proc.returncode: raise ValueError("VNPY_PROJECTION_FAILED: "+proc.stderr)
            result = json.loads(proc.stdout.splitlines()[-1])
            (out / "projection_manifest.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
            return result
    if args.command in {"backtest", "replay"}:
        from personal_quant.data.store import load_snapshot, validate_catalog
        from personal_quant.backtest.engine import run_backtest
        from personal_quant.research.report import write_run
        # Historical pinned snapshots remain usable even if later ingestion failed.
        bars, manifest = load_snapshot(catalog,args.snapshot)
        action_path = config["data"].get("corporate_actions")
        actions = json.loads(resolve_path(root,action_path).read_text(encoding="utf-8")) if action_path else []
        result = run_backtest(bars,config,args.strategy,actions)
        stress = {}
        if args.stress:
            for name in ("double_cost", "no_liquidity", "signal_delay_1day"):
                cfg, scenario_bars = copy.deepcopy(config), copy.deepcopy(bars)
                if name == "double_cost":
                    from decimal import Decimal
                    for key in ("fixed","commission_rate","minimum","stamp_tax_rate"):
                        cfg["fees"][key] = str(Decimal(str(cfg["fees"].get(key,0)))*2)
                elif name == "no_liquidity": cfg["rules"]["participation_rate"] = "0"
                else:
                    for b in scenario_bars: b["available_at"] = (datetime.fromisoformat(b["available_at"])+timedelta(days=1)).isoformat()
                scenario = run_backtest(scenario_bars,cfg,args.strategy,actions)
                stress[name] = scenario["summary"]
            result["assumptions"].append("压力情景：费用翻倍、无可成交容量、数据可用时点延后 24 小时。")
        return write_run(result,config,manifest,root,args.strategy,actions,stress,bars=bars)
    if args.command == "reconcile":
        from personal_quant.execution.reconcile import compare_snapshots
        expected = Path(args.expected) if args.expected else root / "local" / "sessions" / args.session / "expected.json"
        actual = Path(args.actual) if args.actual else root / "local" / "sessions" / args.session / "actual.json"
        result = compare_snapshots(json.loads(expected.read_text(encoding="utf-8")),json.loads(actual.read_text(encoding="utf-8")))
        result["session"] = args.session
        return result
    raise ValueError("Unknown command")


def main(argv=None):
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8', errors='backslashreplace')
    args = parser().parse_args(argv)
    try:
        result = dispatch(args)
        emit(result)
        if result.get("matched") is False or result.get("status") in {"failed","invalid"} or result.get("valid") is False:
            return 1
        return 0
    except (ValueError, OSError, RuntimeError, KeyError, subprocess.TimeoutExpired) as exc:
        emit({"status":"error","error_type":type(exc).__name__,"message":str(exc),"report":getattr(exc,"report",None)})
        return 1


if __name__ == "__main__":
    raise SystemExit(main())


"""No-network HTML reports with complete machine-readable evidence."""
import hashlib
import html
import json
import math
from pathlib import Path
import statistics
import subprocess
import sys

import pyarrow as pa
import pyarrow.parquet as pq

from personal_quant.config import canonical, code_fingerprint, digest


def metrics(equity, initial_cash):
    values = [float(r.get("equity", r.get("total_equity", 0))) for r in equity]
    initial = float(initial_cash)
    if not values:
        return {"total_return": None, "reason": "no_equity_observations"}
    returns = [b / a - 1 for a, b in zip([initial] + values[:-1], values) if a > 0]
    peak, drawdown, peak_day, worst_peak, trough = initial, 0., "initial", None, None
    drawdowns = []
    for row, value in zip(equity, values):
        day = row.get("trade_date", row.get("date"))
        if value > peak:
            peak, peak_day = value, day
        dd = 1 - value / peak if peak > 0 else 0.
        drawdowns.append(dd)
        if dd > drawdown:
            drawdown, worst_peak, trough = dd, peak_day, day
    sufficient = len(returns) >= 20
    vol = statistics.stdev(returns) * math.sqrt(252) if sufficient else None
    recovery = None
    if trough is not None:
        peak_value = initial if worst_peak == "initial" else next(v for r,v in zip(equity,values) if r.get("trade_date", r.get("date")) == worst_peak)
        recovery = next((r.get("trade_date",r.get("date")) for r,v in zip(equity,values)
                         if r.get("trade_date",r.get("date")) > trough and v >= peak_value), None)
    monthly, prior = {}, initial
    for row, value in zip(equity, values):
        month = str(row.get("trade_date", row.get("date")))[:7]
        monthly.setdefault(month, {"start": prior, "end": value})["end"] = value
        prior = value
    return {"total_return": values[-1]/initial-1, "max_drawdown": drawdown,
            "drawdown_peak": worst_peak, "drawdown_trough": trough, "drawdown_recovery": recovery,
            "annual_volatility": vol, "sharpe": statistics.mean(returns)*252/vol if vol else None,
            "cagr": (values[-1]/initial)**(252/len(returns))-1 if sufficient and values[-1]>0 else None,
            "annualization": 252, "risk_free_rate": 0,
            "metric_note": "fewer than 20 sessions: annual metrics omitted" if not sufficient else "rf=0 test convention",
            "monthly_returns": {m: x["end"]/x["start"]-1 for m,x in monthly.items()},
            "drawdowns": drawdowns}


def table(rows):
    if not rows:
        return '<p class="muted">无记录</p>'
    columns = list(dict.fromkeys(k for r in rows for k in r))
    esc = lambda x: html.escape(str(x)) if x is not None else '—'
    head = "".join(f'<th scope="col">{esc(k)}</th>' for k in columns)
    body = "".join('<tr>'+''.join(f'<td>{esc(row.get(k,""))}</td>' for k in columns)+'</tr>' for row in rows[:500])
    return f'<p class="muted">{len(rows)} 条记录；本页最多显示 500 条，完整明细见同目录 Parquet。</p><div class="scroll" tabindex="0"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def line_chart(values, labels, title, unit="CNY"):
    if not values:
        return "<p>无观测</p>"
    lo, hi = min(values), max(values)
    span = hi-lo or max(abs(hi)*.01, 1)
    lo, hi = lo-span*.15, hi+span*.15
    points = [(80+i*780/max(len(values)-1,1), 230-(v-lo)/(hi-lo)*195) for i,v in enumerate(values)]
    line = ' '.join(f'{x:.2f},{y:.2f}' for x,y in points)
    ticks = ''.join(f'<text x="68" y="{230-i*65:.0f}" text-anchor="end">{lo+(hi-lo)*i/3:,.2f}</text><line x1="80" y1="{230-i*65}" x2="860" y2="{230-i*65}" stroke="#dce3eb"/>' for i in range(4))
    return f'<svg viewBox="0 0 900 280" role="img" aria-label="{html.escape(title)}"><title>{html.escape(title)}</title>{ticks}<polyline points="{line}" fill="none" stroke="#205da8" stroke-width="3"/><text x="80" y="266">{html.escape(str(labels[0]))}</text><text x="860" y="266" text-anchor="end">{html.escape(str(labels[-1]))}</text><text x="80" y="18">{html.escape(unit)}</text></svg>'


def write_run(result, config, snapshot, root, strategy, actions, stress=None):
    root = Path(root)
    lock = root / "requirements.lock"
    try:
        commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True, timeout=5).stdout.strip() or None
    except (OSError, subprocess.TimeoutExpired):
        commit = None
    manifest = {"schema_version": 1, "code_sha256": code_fingerprint(), "git_commit": commit,
                "dependency_lock_sha256": hashlib.sha256(lock.read_bytes()).hexdigest() if lock.exists() else None,
                "python_version": sys.version.split()[0], "config": config, "strategy": strategy,
                "snapshot": snapshot, "corporate_actions_sha256": digest(actions),
                "seed": config.get("seed", 0), "model": "next_session_open_proxy_v1",
                "rule_version": config.get("ruleset"), "fee_version": config.get("fee_schedule"),
                "mode": config["mode"], "data_quality": snapshot.get("quality", snapshot.get("status")),
                "source_license": config["data"].get("license", "unspecified"),
                "stress_scenarios": stress or {}}
    run_id = digest(manifest)[:20]
    out = root / "local" / "runs" / run_id
    out.mkdir(parents=True, exist_ok=True)
    summary = dict(result.get("summary", {}))
    summary.update(metrics(result["equity"], config.get("initial_cash", "10000")))
    traded = sum(float(row.get('notional', 0)) for row in result.get('fills', []))
    requested = sum(row['quantity'] for row in result.get('orders', []))
    filled = sum(row['quantity'] for row in result.get('fills', []))
    average_equity = statistics.mean(float(row['equity']) for row in result['equity'])
    summary['filled_quantity_rate'] = filled / requested if requested else None
    summary['gross_turnover'] = traded / average_equity if average_equity else None
    summary['average_exposure'] = statistics.mean(float(row['market_value'])/float(row['equity']) if float(row['equity']) else 0 for row in result['equity'])
    summary['turnover_convention'] = 'sum absolute fill notional / average daily equity; no annualization'
    summary["run_id"] = run_id
    summary["stress_scenarios"] = stress or {}
    outputs = {}
    for name in ("orders", "fills", "positions", "equity", "signals", "events"):
        rows = result.get(name, [])
        target = out / f"{name}.parquet"
        columns = list(dict.fromkeys(k for row in rows for k in row))
        normalized = [{k: row.get(k) for k in columns} for row in rows]
        data = pa.Table.from_pylist(normalized) if rows else pa.table({"empty": pa.array([], type=pa.string())})
        pq.write_table(data, target, compression="zstd")
        outputs[target.name] = hashlib.sha256(target.read_bytes()).hexdigest()
    manifest["run_id"], manifest["outputs"] = run_id, outputs
    (out / "run_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    esc = html.escape
    sources = snapshot.get("sources") or []
    license_name = config.get("data", {}).get("license", "unspecified")
    synthetic = (bool(sources) and all(source == "synthetic" for source in sources)) or license_name == "synthetic_fixture"
    if synthetic:
        provenance_note = "合成样本用于会计验收，不代表真实市场收益。费用、限制价和交易日历均采用配置的测试版本。"
    else:
        provenance_note = (f"数据来源：{esc(', '.join(sources) or '未记录')}；授权：{esc(str(license_name))}。"
                           "本报告为离线研究结果，不构成投资建议；费用、限制价和交易日历均采用配置版本。")
    values = [float(r.get("equity", r.get("total_equity", 0))) for r in result["equity"]]
    labels = [r.get("trade_date", r.get("date")) for r in result["equity"]]
    summary_rows = [{"指标": k, "值": v} for k,v in summary.items() if not isinstance(v,(dict,list))]
    sections = ''.join(f'<section id="{key}"><h2>{title}</h2>{table(result.get(key,[]))}</section>' for key,title in [('equity','逐日资金与权益'),('orders','委托与未成交原因'),('fills','成交与费用'),('positions','持仓与可卖量'),('signals','信号时间线')])
    assumptions = '<ul>'+''.join(f'<li>{esc(str(a))}</li>' for a in result.get('assumptions',[]))+'</ul>'
    html_text = f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>BILLIONAIRE QUANT · {esc(strategy)} 回测报告</title>
<style>:root{{color-scheme:light}}*{{box-sizing:border-box}}body{{margin:0;background:#f5f7fa;color:#17263b;font:16px/1.65 "Segoe UI","Microsoft YaHei",sans-serif}}main{{max-width:1180px;margin:0 auto;background:white;padding:40px 48px}}h1{{font-size:30px;margin:0 0 10px}}h2{{font-size:22px;margin:0 0 14px}}section{{margin-top:40px}}p{{max-width:75ch}}.muted,footer{{color:#516276;font-size:14px}}nav{{display:flex;gap:20px;flex-wrap:wrap;margin:24px 0;padding:16px 0;border-block:1px solid #dce3eb}}a{{color:#205da8;text-underline-offset:4px}}a:focus-visible,.scroll:focus-visible{{outline:3px solid #205da8;outline-offset:4px}}svg{{width:100%;height:auto}}svg text{{font-size:13px;fill:#516276}}.scroll{{overflow-x:auto}}table{{border-collapse:collapse;width:100%;font-size:14px;font-variant-numeric:tabular-nums}}td,th{{text-align:left;padding:10px 12px;border-bottom:1px solid #dce3eb;white-space:nowrap}}th{{background:#edf2f8;color:#263f5f}}pre{{overflow:auto;padding:18px;background:#edf2f8;font-size:13px}}footer{{margin-top:48px;border-top:1px solid #dce3eb;padding-top:16px}}::selection{{background:#cbdff7}}@media(max-width:640px){{main{{padding:24px 16px}}h1{{font-size:25px}}}}@media print{{main{{padding:0}}.scroll{{overflow:visible}}nav{{display:none}}}}</style>
<main><header><h1>组合回测报告</h1><p>{esc(strategy)} · {esc(config['mode'])} · {esc(str(labels[0] if labels else '无数据'))} — {esc(str(labels[-1] if labels else '无数据'))}</p><p class="muted">运行 {run_id} · {provenance_note}</p></header>
<nav aria-label="报告章节"><a href="#equity">资金账本</a><a href="#orders">委托</a><a href="#fills">成交</a><a href="#positions">持仓</a><a href="#reproduce">复现清单</a></nav>
<section><h2>总权益</h2>{line_chart(values,labels,'总权益')}</section>
<section><h2>统计口径</h2>{table(summary_rows)}<p class="muted">基准未接入全收益数据，本报告不展示超额收益；少于 20 个会话时，年化指标留空。</p></section>
<section><h2>回撤</h2>{line_chart([x*100 for x in summary['drawdowns']],labels,'回撤','%')}</section>
<section><h2>月度收益</h2>{table([{'月份':k,'收益率':f'{v:.4%}'} for k,v in summary['monthly_returns'].items()])}</section>
{sections}<section><h2>压力情景</h2>{table([{'情景':k,**v} for k,v in (stress or {}).items()])}</section>
<section><h2>模型与数据说明</h2>{assumptions}</section><section id="reproduce"><h2>复现清单</h2><pre>{esc(json.dumps(manifest,ensure_ascii=False,indent=2))}</pre></section><footer>本机离线报告 · 原价成交 / 现金与应收分账 · 完整明细保存在本报告同级目录</footer></main></html>'''
    (out / "report.html").write_text(html_text, encoding="utf-8")
    # Reopen every emitted output before reporting completion.
    for name in outputs:
        pq.read_table(out / name)
    json.loads((out / "run_manifest.json").read_text(encoding="utf-8"))
    json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert "</html>" in (out / "report.html").read_text(encoding="utf-8")
    return {"run_id": run_id, "report": str(out / "report.html"), "directory": str(out), "summary": summary}

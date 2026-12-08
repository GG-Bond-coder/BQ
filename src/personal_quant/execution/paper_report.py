"""Weekly/monthly performance analysis for the local paper-trading ledger.

The report is built from three append-only sources:

* ``equity.jsonl``: one end-of-day mark per paper session
* broker fills/orders: fees, turnover and FIFO realized P&L
* the pinned snapshot bars: buy-and-hold benchmark for the primary instrument

All returns are simple returns; risk-free rate is zero. The report includes
partial current week/month and states the daily-bar limitations explicitly.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict, deque
from datetime import date as date_cls, datetime
import html as html_module
import json
import math
import os
from pathlib import Path
import statistics
import uuid

TRADING_DAYS = 252


def _round(value, digits: int = 4) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(result):
        return 0.0
    return round(result, digits)


def _money(value) -> float:
    return _round(value, 2)


def _atomic_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    temporary.write_text(content, encoding="utf-8")
    for attempt in range(250):
        try:
            os.replace(temporary, path)
            return
        except PermissionError:
            if attempt == 249:
                raise
            import time
            time.sleep(0.02)


def _write_json(path: Path, value) -> None:
    _atomic_text(path, json.dumps(value, ensure_ascii=False, indent=2))


def _normalize_rows(raw: list[dict], initial_cash) -> list[dict]:
    rows, seen = [], {}
    for row in raw:
        day = str(row.get("date") or "")
        if not day:
            continue
        equity = _round(row.get("equity"), 2)
        cash = _round(row.get("cash"), 2)
        seen[day] = {
            "date": day,
            "equity": equity,
            "cash": cash,
            "market_value": _round(row.get("market_value", equity - cash), 2),
            "receivable": _round(row.get("receivable"), 2),
            "positions": int(row.get("positions") or 0),
            "fees": _round(row.get("fees"), 2),
        }
    return sorted(seen.values(), key=lambda item: item["date"])


def load_equity(path: Path, initial_cash, fallback: list[dict] | None = None) -> list[dict]:
    """Load the full equity ledger, seeding it from legacy state history."""
    path = Path(path)
    raw = []
    if path.exists():
        try:
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    raw.append(json.loads(line))
        except (OSError, ValueError) as exc:
            raise ValueError(f"PAPER_EQUITY_INVALID: {exc}") from exc
    if not raw and fallback:
        for row in fallback:
            equity = _round(row.get("equity"), 2)
            cash = _round(row.get("cash"), 2)
            raw.append({
                "date": row.get("date"), "equity": equity, "cash": cash,
                "market_value": _round(equity - cash, 2),
                "receivable": _round(row.get("receivable"), 2),
                "positions": int(row.get("positions") or 0),
                "fees": _round(row.get("fees"), 2),
            })
    return _normalize_rows(raw, initial_cash)


def write_equity(path: Path, rows: list[dict]) -> None:
    _atomic_text(path, "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows))


def _week_key(day: str) -> str:
    try:
        value = date_cls.fromisoformat(day)
    except ValueError:
        return day
    year, week, _ = value.isocalendar()
    return f"{year}-W{week:02d}"


def _group(rows: list[dict], key) -> list[tuple[str, list[dict]]]:
    groups: dict[str, list[dict]] = {}
    for row in rows:
        groups.setdefault(key(row["date"]), []).append(row)
    return list(groups.items())


def _max_drawdown(values: list[float]) -> float:
    peak, worst = None, 0.0
    for value in values:
        peak = value if peak is None else max(peak, value)
        if peak:
            worst = min(worst, value / peak - 1)
    return abs(worst)


def _returns(rows: list[dict], daily: dict[str, float]) -> list[float]:
    return [daily.get(row["date"], 0.0) for row in rows]


def _trade_rows(fills: list[dict], orders: list[dict]) -> list[dict]:
    order_map = {str(order.get("client_order_id")): order for order in orders or []}
    rows = []
    for fill in fills or []:
        order = order_map.get(str(fill.get("client_order_id")))
        if not order:
            continue
        quantity = int(fill.get("quantity") or 0)
        price = _round(fill.get("price"), 4)
        if quantity <= 0 or price <= 0:
            continue
        rows.append({
            "date": str(fill.get("trade_date")),
            "trade_id": str(fill.get("trade_id") or fill.get("client_order_id")),
            "order_id": str(fill.get("client_order_id")),
            "instrument_id": str(order.get("instrument_id")),
            "side": str(order.get("side")),
            "quantity": quantity,
            "price": price,
            "fee": _round(fill.get("fee"), 2),
            "notional": _round(price * quantity, 2),
        })
    return sorted(rows, key=lambda item: (item["date"], item["trade_id"]))


def _realized_trades(trades: list[dict]) -> list[dict]:
    lots: dict[str, deque] = defaultdict(deque)
    realized = []
    for trade in trades:
        instrument = trade["instrument_id"]
        if trade["side"] == "BUY":
            fee_per_share = trade["fee"] / trade["quantity"] if trade["quantity"] else 0.0
            lots[instrument].append({
                "quantity": trade["quantity"], "price": trade["price"],
                "fee_per_share": fee_per_share,
            })
            continue
        if trade["side"] != "SELL":
            continue
        remaining, cost, buy_fee = trade["quantity"], 0.0, 0.0
        while remaining > 0 and lots[instrument]:
            lot = lots[instrument][0]
            take = min(remaining, lot["quantity"])
            cost += take * lot["price"]
            buy_fee += take * lot["fee_per_share"]
            lot["quantity"] -= take
            remaining -= take
            if lot["quantity"] <= 0:
                lots[instrument].popleft()
        matched = trade["quantity"] - remaining
        if matched <= 0:
            continue
        sell_fee = trade["fee"] * matched / trade["quantity"]
        pnl = matched * trade["price"] - sell_fee - cost - buy_fee
        realized.append({
            "date": trade["date"], "instrument_id": instrument,
            "quantity": matched, "pnl": _money(pnl),
        })
    return realized


def _benchmark(closes: list[tuple[str, float]], start: str, end: str) -> float | None:
    if not closes:
        return None
    days = [item[0] for item in closes]
    left = bisect_left(days, start) - 1
    if left < 0:
        left = bisect_left(days, start)
    right = bisect_right(days, end) - 1
    if left < 0 or right < 0 or left >= len(closes) or right >= len(closes) or left > right:
        return None
    first, last = closes[left][1], closes[right][1]
    return _round(last / first - 1) if first > 0 else None


def _trade_stats(items: list[dict]) -> dict:
    values = [item["pnl"] for item in items]
    wins = [value for value in values if value > 0]
    losses = [value for value in values if value < 0]
    gross_win, gross_loss = sum(wins), abs(sum(losses))
    return {
        "count": len(values),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": _round(len(wins) / (len(wins) + len(losses))) if wins or losses else 0.0,
        "pnl": _money(sum(values)),
        "profit_factor": _round(gross_win / gross_loss) if gross_loss else None,
        "avg_win": _money(gross_win / len(wins)) if wins else 0.0,
        "avg_loss": _money(-gross_loss / len(losses)) if losses else 0.0,
    }


def _period_metrics(rows: list[dict], start_equity: float, daily: dict[str, float],
                    trades: list[dict], realized: list[dict],
                    benchmark: float | None) -> dict:
    first, last = rows[0], rows[-1]
    values = [start_equity] + [row["equity"] for row in rows]
    returns = _returns(rows, daily)
    positive = sum(1 for value in returns if value > 0)
    negative = sum(1 for value in returns if value < 0)
    gains = sum(value for value in returns if value > 0)
    losses = abs(sum(value for value in returns if value < 0))
    mean = statistics.fmean(returns) if returns else 0.0
    deviation = statistics.stdev(returns) if len(returns) > 1 else 0.0
    end_equity = last["equity"]
    period_return = _round(end_equity / start_equity - 1) if start_equity else 0.0
    fees = sum(trade["fee"] for trade in trades)
    notional = sum(trade["notional"] for trade in trades)
    average_equity = (start_equity + end_equity) / 2
    exposures = [
        row["market_value"] / row["equity"] for row in rows if row["equity"] > 0
    ]
    return {
        "start": first["date"],
        "end": last["date"],
        "days": len(rows),
        "start_equity": _money(start_equity),
        "end_equity": _money(end_equity),
        "return": period_return,
        "benchmark_return": benchmark,
        "excess_return": _round(period_return - benchmark) if benchmark is not None else None,
        "max_drawdown": _round(_max_drawdown(values)),
        "volatility": _round(deviation * math.sqrt(TRADING_DAYS)),
        "sharpe": _round(mean / deviation * math.sqrt(TRADING_DAYS)) if deviation > 0 else None,
        "win_rate": _round(positive / (positive + negative)) if positive + negative else 0.0,
        "profit_factor": _round(gains / losses) if losses else None,
        "best_day": _round(max(returns)) if returns else 0.0,
        "worst_day": _round(min(returns)) if returns else 0.0,
        "fees": _money(fees),
        "turnover": _round(notional / average_equity) if average_equity > 0 else 0.0,
        "trades": len(trades),
        "buys": sum(1 for trade in trades if trade["side"] == "BUY"),
        "sells": sum(1 for trade in trades if trade["side"] == "SELL"),
        "exposure": _round(statistics.fmean(exposures)) if exposures else 0.0,
        "realized": _trade_stats(realized),
    }


def build_analysis(equity_rows: list[dict], bars: list[dict], fills: list[dict],
                   orders: list[dict], config: dict, initial_cash,
                   session: str, manifest: dict | None = None) -> dict:
    rows = _normalize_rows(equity_rows, initial_cash) if equity_rows else []
    if not rows:
        return {
            "status": "empty", "session": session,
            "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "message": "暂无权益记录",
        }
    initial = _round(initial_cash, 2)
    instruments = list((config.get("instruments") or {}).keys())
    primary = str((config.get("strategy") or {}).get("instrument") or (instruments[0] if instruments else ""))
    by_day: dict[str, dict] = {}
    for bar in bars or []:
        by_day.setdefault(str(bar["trade_date"]), {})[str(bar["instrument_id"])] = bar
    closes = sorted(
        (day, _round(values[primary]["close"], 4))
        for day, values in by_day.items()
        if primary in values and str(values[primary].get("tradestatus", "1")) == "1"
    )

    daily: dict[str, float] = {}
    previous = initial
    for row in rows:
        daily[row["date"]] = _round(row["equity"] / previous - 1) if previous > 0 else 0.0
        previous = row["equity"]
    trades = _trade_rows(fills, orders)
    realized = _realized_trades(trades)

    def period_metrics(group: list[dict], start_equity: float) -> dict:
        start, end = group[0]["date"], group[-1]["date"]
        group_trades = [trade for trade in trades if start <= trade["date"] <= end]
        group_realized = [trade for trade in realized if start <= trade["date"] <= end]
        return _period_metrics(
            group, start_equity, daily, group_trades, group_realized,
            _benchmark(closes, start, end),
        )

    monthly, weekly = [], []
    for label, group in _group(rows, lambda day: day[:7]):
        index = rows.index(group[0])
        start_equity = rows[index - 1]["equity"] if index > 0 else initial
        monthly.append({"period": label, **period_metrics(group, start_equity)})
    for label, group in _group(rows, _week_key):
        index = rows.index(group[0])
        start_equity = rows[index - 1]["equity"] if index > 0 else initial
        weekly.append({"period": label, **period_metrics(group, start_equity)})

    overall = period_metrics(rows, initial)
    sessions = max(1, len(rows) - 1)
    final_equity = rows[-1]["equity"]
    overall.update({
        "total_return": _round(final_equity / initial - 1) if initial else 0.0,
        "cagr": _round((final_equity / initial) ** (TRADING_DAYS / sessions) - 1)
        if initial > 0 and final_equity > 0 else None,
        "start_equity": _money(initial),
        "end_equity": _money(final_equity),
        "trading_days": len(rows),
        "benchmark": {
            "instrument_id": primary,
            "return": _benchmark(closes, rows[0]["date"], rows[-1]["date"]),
        },
        "best_month": max(monthly, key=lambda item: item["return"])["period"] if monthly else None,
        "worst_month": min(monthly, key=lambda item: item["return"])["period"] if monthly else None,
    })
    return {
        "status": "ready",
        "session": session,
        "snapshot": (manifest or {}).get("snapshot_id") or (manifest or {}).get("alias") or "",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "start": rows[0]["date"],
        "end": rows[-1]["date"],
        "initial_cash": _money(initial),
        "ending_equity": _money(final_equity),
        "overall": overall,
        "monthly": monthly,
        "weekly": weekly,
        "equity_curve": [{"date": row["date"], "equity": row["equity"]} for row in rows],
        "last_week": weekly[-1] if weekly else None,
        "last_month": monthly[-1] if monthly else None,
        "assumptions": [
            "日线快照、次日开盘代理成交；没有盘口排队、分钟或逐笔行情。",
            "T+1、100 股整手、涨跌停/停牌、滑点、参与率、佣金最低值、过户费和卖出印花税按配置执行。",
            "基准为主配置证券的买入持有；无风险利率按 0，收益率使用简单日收益。",
            "公司行动只支持现金分红，且需要显式提供事件文件；送转/拆股/配股会拒绝。",
            "周/月为自然周与自然月，当前未结束周期按已有交易日计算。",
        ],
    }


# ---------------------------------------------------------------------------
# HTML


def _esc(value) -> str:
    return html_module.escape(str(value if value is not None else ""))


def _pct(value, digits: int = 2) -> str:
    if value is None:
        return "—"
    return f"{float(value) * 100:+.{digits}f}%"


def _tone(value) -> str:
    if value is None:
        return "flat"
    return "pos" if float(value) > 0 else "neg" if float(value) < 0 else "flat"


def _card(label: str, value: str, sub: str, tone: str = "") -> str:
    return (
        f'<div class="metric"><div class="label">{_esc(label)}</div>'
        f'<div class="value {tone}">{_esc(value)}</div>'
        f'<div class="sub">{_esc(sub)}</div></div>'
    )


def _equity_svg(rows: list[dict], initial: float) -> str:
    values = [initial] + [row["equity"] for row in rows]
    width, height, pad = 1000, 230, 18
    low, high = min(values), max(values)
    span = high - low or 1.0
    points = []
    for index, value in enumerate(values):
        x = pad + index / max(1, len(values) - 1) * (width - 2 * pad)
        y = height - pad - (value - low) / span * (height - 2 * pad)
        points.append(f"{x:.1f},{y:.1f}")
    zero_y = height - pad - (initial - low) / span * (height - 2 * pad)
    return (
        f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="权益曲线">'
        f'<rect x="0" y="0" width="{width}" height="{height}" fill="#11151a"/>'
        f'<line x1="{pad}" y1="{zero_y:.1f}" x2="{width - pad}" y2="{zero_y:.1f}" '
        'stroke="#2b3139" stroke-dasharray="4 4"/>'
        f'<polyline fill="none" stroke="#fcd535" stroke-width="2.2" points="{" ".join(points)}"/>'
        f'<text x="{pad}" y="14" fill="#848e9c" font-size="11">'
        f'{_esc(rows[0]["date"])} · {initial:,.2f}</text>'
        f'<text x="{width - pad}" y="14" fill="#848e9c" font-size="11" text-anchor="end">'
        f'{_esc(rows[-1]["date"])} · {rows[-1]["equity"]:,.2f}</text>'
        "</svg>"
    )


def _period_table(periods: list[dict], unit: str) -> str:
    if not periods:
        return '<p class="muted">暂无记录。</p>'
    rows = "".join(
        "<tr>"
        f'<td class="nowrap">{_esc(item["period"])}</td>'
        f'<td class="num">{_esc(item["start"])} → {_esc(item["end"])}</td>'
        f'<td class="num {_tone(item["return"])}">{_pct(item["return"])}</td>'
        f'<td class="num {_tone(item["benchmark_return"])}">{_pct(item["benchmark_return"])}</td>'
        f'<td class="num {_tone(item["excess_return"])}">{_pct(item["excess_return"])}</td>'
        f'<td class="num">{_pct(-item["max_drawdown"])}</td>'
        f'<td class="num">{_pct(item["volatility"])}</td>'
        f'<td class="num">{item["win_rate"] * 100:.0f}%</td>'
        f'<td class="num">{_esc(item["trades"])}</td>'
        f'<td class="num {_tone(item["realized"]["pnl"])}">{item["realized"]["pnl"]:+,.2f}</td>'
        f'<td class="num">{item["fees"]:,.2f}</td>'
        f'<td class="num">{item["turnover"]:.2f}</td>'
        f'<td class="num">{item["exposure"] * 100:.0f}%</td>'
        "</tr>"
        for item in reversed(periods)
    )
    return (
        '<div class="scroll"><table><thead><tr>'
        f'<th>{_esc(unit)}</th><th>区间</th><th>收益</th><th>基准</th><th>超额</th>'
        '<th>最大回撤</th><th>年化波动</th><th>日胜率</th><th>成交</th>'
        '<th>已实现盈亏</th><th>费用</th><th>换手</th><th>仓位</th>'
        "</tr></thead><tbody>" + rows + "</tbody></table></div>"
    )


def render_analysis(analysis: dict) -> str:
    if analysis.get("status") != "ready":
        return (
            "<!doctype html><html lang='zh-CN'><meta charset='utf-8'>"
            "<title>模拟盘绩效分析</title><body style='background:#0b0e11;color:#eaecef;"
            "font-family:Microsoft YaHei'><h1>模拟盘绩效分析</h1>"
            f"<p>{_esc(analysis.get('message') or '暂无数据')}</p></body></html>"
        )
    overall = analysis["overall"]
    last_week = analysis.get("last_week") or {}
    last_month = analysis.get("last_month") or {}
    benchmark = overall.get("benchmark") or {}
    warnings = "".join(f"<li>{_esc(item)}</li>" for item in analysis.get("assumptions") or [])
    return f"""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>模拟盘周/月绩效 · {_esc(analysis.get("session"))} · {_esc(analysis.get("end"))}</title>
<style>
:root{{color-scheme:dark;--bg:#0b0e11;--panel:#181a20;--card:#1e2329;--line:#2b3139;--text:#eaecef;--muted:#848e9c;--yellow:#fcd535;--green:#0ecb81;--red:#f6465d}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--text);font:15px/1.65 "Microsoft YaHei UI","Segoe UI","Microsoft YaHei",sans-serif}}
main{{max-width:1220px;margin:0 auto;padding:34px 22px 50px}}h1{{font-size:30px;margin:8px 0 6px}}h2{{font-size:20px;margin:30px 0 12px}}
.brand{{color:var(--yellow);font-weight:800;letter-spacing:.08em;font-size:13px}}.muted{{color:var(--muted)}}
header{{border-bottom:1px solid var(--line);padding-bottom:20px;margin-bottom:22px}}
.grid{{display:grid;grid-template-columns:repeat(6,1fr);gap:10px}}.metric,.panel{{background:var(--card);border:1px solid var(--line);border-radius:10px}}
.metric{{padding:13px 15px}}.label{{color:var(--muted);font-size:12px}}.value{{font-size:22px;font-weight:800;margin-top:2px}}.sub{{color:var(--muted);font-size:11px;margin-top:2px}}
.pos{{color:var(--green)}}.neg{{color:var(--red)}}.flat{{color:var(--text)}}
.panel{{padding:16px;margin:10px 0}}.scroll{{overflow-x:auto}}table{{border-collapse:collapse;width:100%;font-size:12px;font-variant-numeric:tabular-nums}}
th,td{{text-align:left;padding:7px 9px;border-bottom:1px solid var(--line)}}th{{color:var(--muted);font-size:11px;font-weight:600;background:var(--panel)}}td.num{{text-align:right;white-space:nowrap}}.nowrap{{white-space:nowrap}}
svg{{width:100%;height:auto;border:1px solid var(--line);border-radius:10px;background:#11151a}}
.two{{display:grid;grid-template-columns:1fr 1fr;gap:10px}}.notice{{background:var(--card);border:1px solid var(--line);border-left:3px solid var(--yellow);border-radius:10px;padding:14px 18px;margin-top:22px}}
.notice ul{{margin:8px 0 0;padding-left:20px;color:var(--muted)}}footer{{margin-top:38px;padding-top:16px;border-top:1px solid var(--line);color:var(--muted);font-size:12px}}
@media(max-width:1000px){{.grid{{grid-template-columns:repeat(3,1fr)}}.two{{grid-template-columns:1fr}}}}
</style>
<main>
<header><div class="brand">BILLIONAIRE QUANT · PAPER LEDGER</div><h1>模拟盘周/月绩效分析</h1>
<p class="muted">会话 {_esc(analysis.get("session"))} · {_esc(analysis.get("start"))} ~ {_esc(analysis.get("end"))} ·
快照 {_esc(analysis.get("snapshot") or "—")} · 生成 {_esc(analysis.get("generated_at"))}</p>
<p class="muted">基准：{_esc(benchmark.get("instrument_id") or "—")} 买入持有 {_pct(benchmark.get("return"))}；无风险利率 0。</p></header>
<section class="grid">
{_card("总收益", _pct(overall["total_return"]), f"期末 {overall['end_equity']:,.2f}", _tone(overall["total_return"]))}
{_card("年化收益", _pct(overall["cagr"]), f"{overall['trading_days']} 个交易日", _tone(overall["cagr"]))}
{_card("最大回撤", _pct(-overall["max_drawdown"]), "全周期峰谷", "neg")}
{_card("夏普", "—" if overall["sharpe"] is None else f"{overall['sharpe']:.2f}", f"年化波动 {_pct(overall['volatility'])}")}
{_card("累计费用", f"{overall['fees']:,.2f}", f"换手 {overall['turnover']:.2f}")}
{_card("已实现盈亏", f"{overall['realized']['pnl']:+,.2f}", f"闭环 {overall['realized']['count']} 笔 · 胜率 {overall['realized']['win_rate']*100:.0f}%", _tone(overall["realized"]["pnl"]))}
</section>
<h2>权益曲线</h2>
<div class="panel">{_equity_svg(analysis.get("equity_curve") or [], analysis["initial_cash"])}</div>
<div class="two">
<div class="panel"><h2 style="margin:0 0 6px">最近一周</h2>
<p class="muted">{_esc(last_week.get("period") or "—")} · 收益 <span class="{_tone(last_week.get('return'))}">{_pct(last_week.get("return"))}</span> ·
基准 {_pct(last_week.get("benchmark_return"))} · 成交 {_esc(last_week.get("trades", 0))} 笔</p></div>
<div class="panel"><h2 style="margin:0 0 6px">最近一月</h2>
<p class="muted">{_esc(last_month.get("period") or "—")} · 收益 <span class="{_tone(last_month.get('return'))}">{_pct(last_month.get("return"))}</span> ·
基准 {_pct(last_month.get("benchmark_return"))} · 成交 {_esc(last_month.get("trades", 0))} 笔</p></div>
</div>
<h2>月度分析</h2>
{_period_table(analysis["monthly"], "月份")}
<h2>周度分析</h2>
{_period_table(analysis["weekly"], "周")}
<section class="notice"><strong>口径与限制</strong><ul>{warnings}</ul></section>
<footer>本报告由本地模拟账本生成，不连接券商、不代表实盘成交。{_esc(analysis.get("generated_at"))}</footer>
</main></html>"""


def write_analysis(root: Path, directory: Path, analysis: dict) -> dict:
    root, directory = Path(root), Path(directory)
    end = str(analysis.get("end") or "latest")
    reports = directory / "reports"
    content = render_analysis(analysis)
    dated = reports / f"paper-analysis-{end}.html"
    latest = reports / "paper-analysis-latest.html"
    _atomic_text(dated, content)
    _atomic_text(latest, content)
    report_relative = str(dated.relative_to(root)).replace("\\", "/")
    latest_relative = str(latest.relative_to(root)).replace("\\", "/")
    payload = dict(analysis)
    payload["report"] = report_relative
    payload["latest_report"] = latest_relative
    json_path = directory / "analysis.json"
    dated_json = directory / f"analysis-{end}.json"
    _write_json(json_path, payload)
    _write_json(dated_json, payload)
    return {
        "report": report_relative,
        "latest_report": latest_relative,
        "json": str(json_path.relative_to(root)).replace("\\", "/"),
        "dated_json": str(dated_json.relative_to(root)).replace("\\", "/"),
    }

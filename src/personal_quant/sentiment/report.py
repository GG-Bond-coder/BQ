"""Self-contained HTML daily sentiment report."""
from __future__ import annotations

from datetime import datetime
import html
from pathlib import Path
import uuid

from personal_quant.sentiment.store import atomic_replace

from personal_quant.sentiment.sources import CST

SOURCE_LABELS = {
    "eastmoney_guba": "东方财富股吧",
    "sina_guba": "新浪股吧",
    "taoguba": "淘股吧",
    "xueqiu": "雪球",
    "10jqka": "同花顺",
    "manual_import": "手工导入",
}


def _esc(value) -> str:
    return html.escape(str(value if value is not None else ""))


def _tone(score) -> str:
    value = float(score or 0)
    return "pos" if value >= .18 else "neg" if value <= -.18 else "flat"


def _fmt_score(value) -> str:
    return f"{float(value or 0):+.2f}"


def _spark(history) -> str:
    if not history:
        return '<span class="muted">暂无历史</span>'
    bars = []
    for item in history:
        score = float(item.get("score") or 0)
        height = 4 + min(24, abs(score) / .6 * 24)
        tone = _tone(score)
        title = f"{item.get('date')}  情绪 {score:+.2f}  提及 {item.get('mentions', 0)}"
        bars.append(f'<span class="sparkbar {tone}" style="height:{height:.1f}px" title="{_esc(title)}"></span>')
    return '<span class="spark">' + "".join(bars) + "</span>"


def _overall_cards(daily: dict) -> str:
    overall = daily.get("overall") or {}
    cards = (
        ("舆情分", _fmt_score(overall.get("score")), _tone(overall.get("score")), overall.get("label", "中性")),
        ("提及帖子", str(overall.get("mentions", 0)), "", "当日有效帖子"),
        ("看多 / 看空", f"{overall.get('bullish', 0)} / {overall.get('bearish', 0)}", "", "按帖子数统计"),
        ("舆情热度", str(overall.get("heat", 0)), "", "0–100 互动热度"),
    )
    return "".join(
        f'<div class="metric"><div class="label">{_esc(label)}</div>'
        f'<div class="value {tone}">{_esc(value)}</div>'
        f'<div class="sub">{_esc(sub)}</div></div>'
        for label, value, tone, sub in cards
    )


def _symbol_card(symbol: dict) -> str:
    score = float(symbol.get("score") or 0)
    position = max(0, min(100, (score + 1) / 2 * 100))
    tone = _tone(score)
    history = _spark(symbol.get("history") or [])
    rows = []
    for post in symbol.get("top_posts") or []:
        source = SOURCE_LABELS.get(post.get("source"), post.get("source", ""))
        title = _esc(post.get("title", ""))
        url = post.get("url", "")
        if url:
            title = f'<a href="{_esc(url)}" target="_blank" rel="noreferrer noopener">{title}</a>'
        rows.append(
            "<tr>"
            f"<td class=\"nowrap\">{_esc(str(post.get('published_at', ''))[5:16].replace('T', ' '))}</td>"
            f"<td class=\"nowrap\">{_esc(source)}</td>"
            f"<td class=\"nowrap\">{_esc(post.get('author', ''))}</td>"
            f"<td>{title}</td>"
            f"<td class=\"nowrap {_tone(post.get('score'))}\">{_fmt_score(post.get('score'))} {_esc(post.get('label', ''))}</td>"
            f"<td class=\"num\">{_esc(post.get('reads', 0))}</td>"
            f"<td class=\"num\">{_esc(post.get('comments', 0))}</td>"
            "</tr>"
        )
    table = (
        '<div class="scroll"><table><thead><tr><th>时间</th><th>来源</th><th>作者</th>'
        '<th>标题</th><th>情绪</th><th>阅读</th><th>评论</th></tr></thead><tbody>'
        + "".join(rows)
        + "</tbody></table></div>"
        if rows else '<p class="muted empty">当日没有可分析帖子。可能原因：板块当天无新帖、帖子全部被广告规则过滤，或抓取尚未运行。</p>'
    )
    return f"""
<article class="symbol">
  <div class="symbol-head">
    <div>
      <h3>{_esc(symbol.get('name'))} <span class="code">{_esc(symbol.get('board'))}</span></h3>
      <div class="badges"><span class="badge {tone}">{_esc(symbol.get('label'))}</span>
      <span class="badge flat">置信度 {_esc(symbol.get('confidence'))}</span></div>
    </div>
    <div class="big-score {tone}">{_fmt_score(score)}</div>
  </div>
  <div class="symbol-metrics">
    <span>帖子 <b>{_esc(symbol.get('mentions', 0))}</b></span>
    <span>作者 <b>{_esc(symbol.get('unique_authors', 0))}</b></span>
    <span>阅读 <b>{_esc(symbol.get('reads', 0))}</b></span>
    <span>评论 <b>{_esc(symbol.get('comments', 0))}</b></span>
    <span>热度 <b>{_esc(symbol.get('heat', 0))}</b></span>
    <span>广告过滤 <b>{_esc(symbol.get('spam_filtered', 0))}</b></span>
  </div>
  <div class="bar" title="情绪分 {_fmt_score(score)}"><span class="center"></span><span class="mark {tone}" style="left:{position:.1f}%"></span></div>
  <div class="trend"><span class="muted">近 7 次</span>{history}</div>
  {table}
</article>"""


def render_report(daily: dict) -> str:
    symbols = list((daily.get("symbols") or {}).values())
    warnings = daily.get("warnings") or []
    warning_html = (
        '<section class="notice"><strong>抓取提示</strong><ul>'
        + "".join(f"<li>{_esc(item)}</li>" for item in warnings)
        + "</ul></section>"
        if warnings else ""
    )
    sources = "、".join(SOURCE_LABELS.get(item, item) for item in daily.get("sources") or []) or "暂无"
    generated = daily.get("generated_at", "")
    insights = daily.get("insights") or {}
    insight_html = ""
    if insights.get("report"):
        insight_html = (
            '<section class="notice"><strong>清洗与深度分析</strong>'
            f'<p class="muted">数据质量 {_esc(insights.get("grade") or "-")} · '
            f'风险提示 {_esc(insights.get("risk_count", 0))} 条 · '
            f'<a href="{_esc(Path(insights["report"]).name)}">打开分析报告 →</a></p></section>'
        )
    return f"""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>BILLIONAIRE QUANT · 舆情日报 {_esc(daily.get('date'))}</title>
<style>
:root{{color-scheme:dark;--bg:#0b0e11;--panel:#181a20;--card:#1e2329;--line:#2b3139;--text:#eaecef;--muted:#848e9c;--yellow:#fcd535;--green:#0ecb81;--red:#f6465d}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--text);font:15px/1.65 "Microsoft YaHei UI","Segoe UI","Microsoft YaHei",sans-serif}}
main{{max-width:1180px;margin:0 auto;padding:34px 22px 50px}}a{{color:var(--yellow);text-decoration:none}}a:hover{{text-decoration:underline}}
header{{border-bottom:1px solid var(--line);padding-bottom:22px;margin-bottom:22px}}.brand{{color:var(--yellow);font-weight:800;letter-spacing:.08em;font-size:13px}}
h1{{font-size:30px;margin:8px 0 6px}}h2{{font-size:20px;margin:30px 0 12px}}h3{{font-size:18px;margin:0}}.muted{{color:var(--muted)}}.code{{color:var(--muted);font-size:14px;font-weight:400;margin-left:6px}}
.grid{{display:grid;grid-template-columns:repeat(4,1fr);gap:10px}}.metric,.symbol,.notice{{background:var(--card);border:1px solid var(--line);border-radius:10px}}
.metric{{padding:13px 15px}}.label{{color:var(--muted);font-size:12px}}.value{{font-size:22px;font-weight:800;margin-top:2px}}.sub{{color:var(--muted);font-size:11px;margin-top:2px}}
.pos{{color:var(--green)}}.neg{{color:var(--red)}}.flat{{color:var(--text)}}
.symbol{{padding:18px;margin:12px 0}}.symbol-head{{display:flex;justify-content:space-between;gap:16px;align-items:flex-start}}.big-score{{font-size:32px;font-weight:800;line-height:1}}
.badges{{margin-top:7px;display:flex;gap:6px;flex-wrap:wrap}}.badge{{display:inline-block;padding:2px 9px;border-radius:10px;font-size:11px;font-weight:700;border:1px solid var(--line);background:var(--panel)}}
.badge.pos{{background:rgba(14,203,129,.12);border-color:rgba(14,203,129,.35)}}.badge.neg{{background:rgba(246,70,93,.12);border-color:rgba(246,70,93,.35)}}.badge.flat{{color:var(--muted)}}
.symbol-metrics{{display:flex;gap:20px;flex-wrap:wrap;color:var(--muted);font-size:12px;margin:14px 0 10px}}.symbol-metrics b{{color:var(--text);font-weight:700}}
.bar{{position:relative;height:6px;background:#2b3139;border-radius:4px;margin:8px 0 14px}}.bar .center{{position:absolute;left:50%;top:-3px;bottom:-3px;width:1px;background:#474d57}}.bar .mark{{position:absolute;top:-4px;width:14px;height:14px;margin-left:-7px;border-radius:50%;background:var(--yellow);box-shadow:0 0 0 3px var(--card)}}
.bar .mark.pos{{background:var(--green)}}.bar .mark.neg{{background:var(--red)}}
.trend{{display:flex;align-items:flex-end;gap:10px;min-height:32px;margin-bottom:10px;font-size:11px}}.spark{{display:flex;align-items:flex-end;gap:3px;height:30px}}.sparkbar{{width:8px;border-radius:2px;background:#474d57;display:inline-block}}.sparkbar.pos{{background:var(--green)}}.sparkbar.neg{{background:var(--red)}}
.scroll{{overflow-x:auto}}table{{border-collapse:collapse;width:100%;font-size:13px;font-variant-numeric:tabular-nums}}th,td{{text-align:left;padding:8px 10px;border-bottom:1px solid var(--line);white-space:normal}}th{{color:var(--muted);font-size:11px;font-weight:600;background:var(--panel)}}td.num{{text-align:right}}.nowrap{{white-space:nowrap}}
.notice{{padding:14px 18px;margin-top:22px;border-left:3px solid var(--yellow)}}.notice ul{{margin:8px 0 0;padding-left:20px;color:var(--muted)}}
.empty{{padding:12px 0}}footer{{margin-top:38px;padding-top:16px;border-top:1px solid var(--line);color:var(--muted);font-size:12px}}
@media(max-width:760px){{.grid{{grid-template-columns:repeat(2,1fr)}}.big-score{{font-size:26px}}h1{{font-size:24px}}}}
</style>
<main>
<header><div class="brand">BILLIONAIRE QUANT</div><h1>股民舆情日报</h1>
<p class="muted">{_esc(daily.get('date'))} · 生成 {_esc(generated)} · 来源：{_esc(sources)}</p>
<p class="muted">东方财富 / 新浪 / 淘股吧公开列表 · 互动量加权 · 本地金融词典。仅作研究参考，不构成投资建议。</p></header>
<section class="grid">{_overall_cards(daily)}</section>
<h2>分证券情绪</h2>
{''.join(_symbol_card(symbol) for symbol in symbols)}
{warning_html}
{insight_html}
<section class="notice"><strong>口径与限制</strong>
<ul>
<li>只抓取公开列表页中的标题、作者、阅读和评论数；详情页需要登录或验证码时不抓取，也不绕过任何访问控制。</li>
<li>情绪由本地金融词典、否定词、程度词和不确定性规则打分，再按阅读/评论互动量加权；反讽、暗语和跨板块噪音仍可能误判。</li>
<li>舆情是参考指标，不进入回测撮合，也不代表真实资金流或公司基本面。</li>
</ul></section>
<footer>BILLIONAIRE QUANT · 本机离线报告 · 数据归档于 local/sentiment · {_esc(datetime.now(CST).strftime('%Y-%m-%d %H:%M'))}</footer>
</main></html>"""


def write_report(root: Path, daily: dict) -> str:
    reports = Path(root) / "local" / "sentiment" / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    content = render_report(daily)
    target = reports / f"{daily['date']}.html"
    for path in (target, reports / "latest.html"):
        temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
        temporary.write_text(content, encoding="utf-8")
        atomic_replace(temporary, path)
    return str(target.relative_to(Path(root))).replace("\\", "/")

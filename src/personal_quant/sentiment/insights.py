"""Cleaning-aware insight analysis and a self-contained HTML report.

The report answers questions a single sentiment score cannot:

* how much of the raw archive survived cleaning, and why
* whether the sample is broad or dominated by a few authors / media feeds
* which sources disagree, when posts arrive, and what topics recur
* which anomalies (author floods, duplicate bursts, mention spikes) need a
  human read before the sentiment score is trusted

Everything is local and deterministic; no network or external NLP is used.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime
import html as html_module
import math
from pathlib import Path
import re
import statistics
import uuid

from personal_quant.sentiment.lexicon import analyze_text
from personal_quant.sentiment.report import SOURCE_LABELS
from personal_quant.sentiment.sources import CST
from personal_quant.sentiment.store import atomic_replace

_STOP_CHARS = set(
    "的了是在有和与及就都而也不没我你他她它这那啊吗呢吧哦嗯呀哈很太更最又还但可把被让给对从到为以于之其或如所"
)
_GRADE_ORDER = {"D": 0, "C": 1, "B": 2, "A": 3}
_BOILERPLATE = (
    "上海浦东发展银行", "股份有限公司", "有限责任公司", "有限公司",
    "董事会", "会议决议", "关于",
)
_LIMITS = (
    "只使用公开列表中的标题与摘要，未抓取需要登录或验证码的详情页正文。",
    "情绪由本地金融词典打分，反讽、暗语和跨板块内容仍可能误判。",
    "作者集中度只能识别账号层面的刷屏，无法证明账号之间是否关联。",
    "舆情是参考指标，不进入回测撮合，也不代表真实资金流或公司基本面。",
)


def _round(value, digits: int = 4) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(number):
        return 0.0
    return round(number, digits)


def _hour(published_at) -> int | None:
    match = re.search(r"[T ](\d{1,2}):", str(published_at or ""))
    if not match:
        return None
    hour = int(match.group(1))
    return hour if 0 <= hour <= 23 else None


def _weight(post: dict) -> float:
    reads = int(post.get("reads") or 0)
    comments = int(post.get("comments") or 0)
    return 1 + min(8.0, math.log1p(reads) + 1.5 * math.log1p(comments))


def _scored_posts(cleaning: dict, spam_keywords) -> list[dict]:
    rows = []
    for post in cleaning.get("posts") or []:
        title = post.get("title_normalized") or post.get("title", "")
        content = post.get("content_normalized") or post.get("content", "")
        result = analyze_text(title, content, spam_keywords)
        rows.append({
            "instrument_id": str(post.get("instrument_id") or ""),
            "title": title,
            "content": content,
            "author": str(post.get("author") or "未知"),
            "author_type": str(post.get("author_type") or "personal"),
            "source": str(post.get("source") or ""),
            "published_at": post.get("published_at", ""),
            "hour": _hour(post.get("published_at")),
            "reads": int(post.get("reads") or 0),
            "comments": int(post.get("comments") or 0),
            "score": result["score"],
            "label": result["label"],
            "positive_hits": result["positive_hits"],
            "negative_hits": result["negative_hits"],
            "weight": _weight(post),
        })
    return rows


def _weighted_score(rows: list[dict]) -> float:
    total = sum(row["weight"] for row in rows)
    if not total:
        return 0.0
    return _round(sum(row["score"] * row["weight"] for row in rows) / total)


def _phrases(rows: list[dict], names: tuple[str, ...], min_count: int) -> list[dict]:
    """Extract maximal high-frequency Chinese fragments from titles.

    Configured stock names and legal-name boilerplate are removed first, then
    n-grams (2-5 chars) are kept only when neither one-character extension is
    at least as frequent. This prevents "份有限公" style fragments from
    surviving when "股份有限公司" is the actual repeated phrase.
    """
    boilerplate = tuple(dict.fromkeys(tuple(names) + _BOILERPLATE))
    counts: Counter[str] = Counter()
    left_ext: Counter[str] = Counter()
    right_ext: Counter[str] = Counter()
    for row in rows:
        text = row["title"]
        for token in boilerplate:
            if token:
                text = text.replace(token, " ")
        for segment in re.sub(r"[^\u4e00-\u9fff]+", " ", text).split():
            for size in range(2, 6):
                for index in range(max(0, len(segment) - size + 1)):
                    gram = segment[index:index + size]
                    if sum(char not in _STOP_CHARS for char in gram) < 2:
                        continue
                    counts[gram] += 1
                    if size > 2:
                        right_ext[gram[:-1]] += 1
                        left_ext[gram[1:]] += 1
    selected: list[str] = []
    for gram, count in sorted(counts.items(), key=lambda item: (-item[1], -len(item[0]), item[0])):
        if count < min_count:
            break
        if len(gram) <= 4 and (left_ext.get(gram, 0) >= count or right_ext.get(gram, 0) >= count):
            continue
        if any(gram in other and counts[other] >= count for other in selected):
            continue
        selected.append(gram)
        if len(selected) >= 20:
            break
    return [{"text": gram, "count": counts[gram]} for gram in selected]


def _source_divergence(rows: list[dict]) -> dict:
    buckets: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        buckets[row["source"]].append(row)
    items = []
    for source, values in sorted(buckets.items(), key=lambda item: (-len(item[1]), item[0])):
        items.append({
            "source": source,
            "posts": len(values),
            "share": _round(len(values) / len(rows) if rows else 0),
            "avg_score": _weighted_score(values),
        })
    spread = None
    if len(items) >= 2:
        averages = [item["avg_score"] for item in items]
        spread = _round(max(averages) - min(averages))
    return {
        "items": items,
        "spread": spread,
        "alert": spread is not None and spread >= .3,
    }


def _quality_overall(quality: dict, by_instrument: dict | None = None) -> dict:
    by_instrument = by_instrument or {}
    graded = [
        (instrument, value) for instrument, value in (quality or {}).items()
        if isinstance(value, dict) and value.get("grade")
        and (not by_instrument or int((by_instrument.get(instrument) or {}).get("kept") or 0) > 0)
    ]
    if not graded:
        return {"grade": "-", "score": 0.0, "by_instrument": {}}
    worst = min(graded, key=lambda item: (float(item[1].get("score") or 0), item[0]))
    return {
        "grade": worst[1]["grade"],
        "score": _round(worst[1].get("score")),
        "by_instrument": {instrument: value.get("grade") for instrument, value in graded},
    }


def _archive(days: list[dict]) -> dict:
    """Aggregate cleaning coverage and quality across every archived date."""
    rows = []
    removed_total: Counter[str] = Counter()
    grades: Counter[str] = Counter()
    sources: set[str] = set()
    mentions = 0
    weighted = 0.0
    media_posts = 0
    for day in days:
        cleaning = day.get("cleaning") or {}
        quality = day.get("quality") or {}
        by_instrument = cleaning.get("by_instrument") or {}
        graded = [
            (instrument, value) for instrument, value in quality.items()
            if isinstance(value, dict) and value.get("grade")
            and (not by_instrument or int((by_instrument.get(instrument) or {}).get("kept") or 0) > 0)
        ]
        if graded:
            grade = min(graded, key=lambda item: float(item[1].get("score") or 0))[1].get("grade")
        else:
            grade = "-"
        overall = day.get("overall") or {}
        day_mentions = int(overall.get("mentions") or 0)
        removed = cleaning.get("removed") or {}
        for key, value in removed.items():
            removed_total[key] += int(value or 0)
        grades[grade] += 1
        day_sources = [str(item) for item in day.get("sources") or []]
        sources.update(day_sources)
        day_media = sum(
            int((value or {}).get("media_posts") or 0)
            for value in (cleaning.get("authors") or {}).values()
        )
        media_posts += day_media
        score = _round(overall.get("score"))
        mentions += day_mentions
        weighted += score * day_mentions
        rows.append({
            "date": day.get("date"),
            "input_posts": int(cleaning.get("input_posts") or 0),
            "kept_posts": int(cleaning.get("kept_posts") or 0),
            "removed_total": int(cleaning.get("removed_total") or 0),
            "low_information": int(removed.get("low_information") or 0),
            "spam": int(removed.get("spam") or 0),
            "duplicates": int(removed.get("duplicate_exact") or 0)
            + int(removed.get("duplicate_near") or 0),
            "grade": grade,
            "score": score,
            "mentions": day_mentions,
            "heat": int(overall.get("heat") or 0),
            "sources": len(day_sources),
        })
    return {
        "days": len(rows),
        "start": rows[0]["date"] if rows else None,
        "end": rows[-1]["date"] if rows else None,
        "input_posts": sum(row["input_posts"] for row in rows),
        "kept_posts": sum(row["kept_posts"] for row in rows),
        "removed": dict(removed_total),
        "removed_total": sum(removed_total.values()),
        "mentions": mentions,
        "avg_score": _round(weighted / mentions) if mentions else 0.0,
        "media_posts": media_posts,
        "sources": sorted(sources),
        "grades": dict(grades),
        "rows": rows,
    }


def _trend(history: list[dict] | None, daily: dict, instruments: list[str],
           limit: int = 7) -> dict:
    days = list(history or [])
    if not days or str(days[-1].get("date")) != str(daily.get("date")):
        days.append(daily)
    days = days[-limit:]
    overall, symbols = [], {}
    for day in days:
        value = day.get("overall") or {}
        quality = (day.get("cleaning") or {}).get("quality") or day.get("quality") or {}
        by_instrument = (day.get("cleaning") or {}).get("by_instrument") or {}
        grades = [
            item.get("grade") for instrument, item in quality.items()
            if isinstance(item, dict) and item.get("grade")
            and (not by_instrument or int((by_instrument.get(instrument) or {}).get("kept") or 0) > 0)
        ]
        overall.append({
            "date": day.get("date"),
            "score": _round(value.get("score")),
            "mentions": int(value.get("mentions") or 0),
            "heat": int(value.get("heat") or 0),
            "grade": "-" if not grades else min(grades, key=lambda grade: _GRADE_ORDER.get(grade, 9)),
        })
    for instrument in instruments:
        series = []
        for day in days:
            entry = (day.get("symbols") or {}).get(instrument) or {}
            series.append({
                "date": day.get("date"),
                "score": _round(entry.get("score")),
                "mentions": int(entry.get("mentions") or 0),
            })
        symbols[instrument] = series
    return {"days": overall, "symbols": symbols}


def _anomalies(daily: dict, cleaning: dict, scored: list[dict], instruments: list[str],
               config: dict, prior: list[dict]) -> list[dict]:
    analysis = config.get("analysis") or {}
    try:
        min_posts = max(1, int(analysis.get("min_posts", 5)))
    except (TypeError, ValueError):
        min_posts = 5
    try:
        alert_share = float(analysis.get("author_alert_share", .4))
    except (TypeError, ValueError):
        alert_share = .4
    alert_share = min(.95, max(.1, alert_share))

    found: list[dict] = []

    def add(severity: str, code: str, instrument: str | None, message: str) -> None:
        found.append({"severity": severity, "code": code,
                      "instrument_id": instrument, "message": message})

    by_instrument: dict[str, list[dict]] = defaultdict(list)
    for row in scored:
        by_instrument[row["instrument_id"]].append(row)

    for instrument in instruments:
        rows = by_instrument.get(instrument, [])
        stats = (cleaning.get("authors") or {}).get(instrument) or {}
        symbol = (daily.get("symbols") or {}).get(instrument) or {}
        if not rows:
            add("medium", "no_data", instrument, "当日无有效帖子，无法形成舆情结论")
            continue
        if len(rows) < min_posts:
            add("low", "small_sample", instrument,
                f"有效样本仅 {len(rows)} 帖，低于置信阈值 {min_posts}")
        sources = {row["source"] for row in rows}
        if len(sources) == 1:
            label = SOURCE_LABELS.get(next(iter(sources)), next(iter(sources)))
            add("low", "single_source", instrument, f"仅单一来源（{label}），无法交叉验证")
        top_share = float(stats.get("top_share") or 0)
        if top_share >= alert_share:
            add("high" if top_share >= .6 else "medium", "author_concentration", instrument,
                f"头部作者“{stats.get('top_author')}”占 {top_share:.0%}"
                f"（{stats.get('top_posts')}/{len(rows)} 帖），观点独立性不足")
        effective = float(stats.get("effective_authors") or 0)
        if effective < 2.5 and len(rows) >= 5:
            add("medium", "author_diversity", instrument,
                f"有效作者数仅 {effective:.1f}，接近单账号刷屏")
        media_share = float(stats.get("media_share") or 0)
        if media_share >= .5 and len(rows) >= 5:
            add("medium", "media_dominance", instrument,
                f"疑似资讯/媒体号占 {media_share:.0%}，散户观点样本有限")
        groups = [
            group for group in cleaning.get("duplicate_groups") or []
            if group.get("instrument_id") == instrument
        ]
        dropped = sum(int(group.get("dropped_count") or 0) for group in groups)
        if dropped:
            add("high" if dropped >= 3 else "medium", "duplicate_burst", instrument,
                f"合并 {dropped} 条重复/近似重复帖子，存在复制转发迹象")
        hours = Counter(row["hour"] for row in rows if row["hour"] is not None)
        if hours and len(rows) >= 8:
            hour, count = hours.most_common(1)[0]
            if count / len(rows) >= .6:
                add("low", "time_concentration", instrument,
                    f"{hour:02d} 时发帖占 {count / len(rows):.0%}，发帖时间集中")
        past = [
            day for day in prior
            if ((day.get("symbols") or {}).get(instrument) or {}).get("mentions")
        ]
        if past:
            mean_mentions = sum(
                int(((day.get("symbols") or {}).get(instrument) or {}).get("mentions") or 0)
                for day in past
            ) / len(past)
            current_mentions = int(symbol.get("mentions") or len(rows))
            if mean_mentions and current_mentions >= max(8, mean_mentions * 2):
                ratio = current_mentions / mean_mentions
                add("high" if ratio >= 3 else "medium", "mention_spike", instrument,
                    f"提及量 {current_mentions} 帖，为近期均值 {mean_mentions:.1f} 的 {ratio:.1f} 倍")
            total_mentions = sum(
                int(((day.get("symbols") or {}).get(instrument) or {}).get("mentions") or 0)
                for day in past
            )
            if total_mentions:
                mean_score = sum(
                    _round(((day.get("symbols") or {}).get(instrument) or {}).get("score"))
                    * int(((day.get("symbols") or {}).get(instrument) or {}).get("mentions") or 0)
                    for day in past
                ) / total_mentions
                current_score = _round(symbol.get("score"))
                if abs(current_score - mean_score) >= .3:
                    add("medium", "score_shift", instrument,
                        f"情绪分 {current_score:+.2f}，较近期均值 {mean_score:+.2f} "
                        f"变化 {current_score - mean_score:+.2f}")

    input_posts = int(cleaning.get("input_posts") or 0)
    removed = int(cleaning.get("removed_total") or 0)
    if input_posts and removed / input_posts > .3:
        add("medium", "high_removal", None,
            f"清洗剔除 {removed}/{input_posts} 帖（{removed / input_posts:.0%}），原始数据噪音较高")

    unique, seen = [], set()
    for item in found:
        key = (item["code"], item["instrument_id"], item["message"])
        if key not in seen:
            seen.add(key)
            unique.append(item)
    order = {"high": 0, "medium": 1, "low": 2}
    unique.sort(key=lambda item: (order.get(item["severity"], 9), item["code"],
                                  str(item["instrument_id"] or "")))
    return unique


def build_insights(cleaning: dict, daily: dict, config: dict,
                   history: list[dict] | None = None) -> dict:
    """Build a JSON-safe insight payload from cleaned posts and a daily result."""
    analysis = config.get("analysis") or {}
    spam_keywords = analysis.get("spam_keywords") or ()
    instruments = list((config.get("universe") or {}).get("instruments") or [])
    report = cleaning.get("report") or {}
    scored = _scored_posts(cleaning, spam_keywords)
    overall = daily.get("overall") or {}
    overview_quality = _quality_overall(report.get("quality") or {}, report.get("by_instrument") or {})

    scores = [row["score"] for row in scored]
    dispersion = round(statistics.pstdev(scores), 4) if len(scores) > 1 else 0.0
    mentions = len(scored)
    reads = sum(row["reads"] for row in scored)
    sources: dict[str, list[dict]] = defaultdict(list)
    for row in scored:
        sources[row["source"]].append(row)
    source_items = [
        {"source": source, "posts": len(rows),
         "share": _round(len(rows) / mentions if mentions else 0),
         "avg_score": _weighted_score(rows)}
        for source, rows in sorted(sources.items(), key=lambda item: (-len(item[1]), item[0]))
    ]

    authors = {}
    divergence = {}
    for instrument in instruments:
        rows = [row for row in scored if row["instrument_id"] == instrument]
        stats = (report.get("authors") or {}).get(instrument) or {}
        counts = Counter(row["author"] for row in rows)
        scores_by_author: dict[str, list[dict]] = defaultdict(list)
        for row in rows:
            scores_by_author[row["author"]].append(row)
        top = []
        for author, count in counts.most_common(8):
            top.append({
                "author": author,
                "posts": count,
                "share": _round(count / len(rows) if rows else 0),
                "avg_score": _weighted_score(scores_by_author[author]),
                "type": scores_by_author[author][0]["author_type"],
            })
        authors[instrument] = {"stats": stats, "top": top}
        divergence[instrument] = _source_divergence(rows)

    hour_buckets: dict[int, list[dict]] = {hour: [] for hour in range(24)}
    unknown_hour = 0
    for row in scored:
        if row["hour"] is None:
            unknown_hour += 1
        else:
            hour_buckets[row["hour"]].append(row)
    hours = [
        {
            "hour": hour,
            "posts": len(rows),
            "avg_score": _weighted_score(rows) if rows else None,
        }
        for hour, rows in hour_buckets.items()
    ]

    positive, negative = Counter(), Counter()
    for row in scored:
        positive.update(set(row["positive_hits"]))
        negative.update(set(row["negative_hits"]))
    names = tuple(str(value) for value in (config.get("names") or {}).values())
    min_phrase = max(2, int(math.ceil(mentions * .08))) if mentions else 2
    keywords = {
        "positive": [{"term": term, "count": count} for term, count in positive.most_common(12)],
        "negative": [{"term": term, "count": count} for term, count in negative.most_common(12)],
        "phrases": _phrases(scored, names, min_phrase),
    }

    # The anomaly detector and archive summary need full daily history, while
    # the visible trend stays compact.
    days_source = list(history or [])
    if not days_source or str(days_source[-1].get("date")) != str(daily.get("date")):
        days_source.append(daily)
    archive = _archive(days_source)
    trend = _trend(days_source, daily, instruments)
    prior_source = [
        day for day in days_source if str(day.get("date")) < str(daily.get("date"))
    ][-3:]
    anomalies = _anomalies(daily, report, scored, instruments, config, prior_source)

    added = int(report.get("removed_total") or 0)
    insights = {
        "date": daily.get("date"),
        "generated_at": datetime.now(CST).isoformat(timespec="seconds"),
        "status": "ready" if scored else "empty",
        "overview": {
            "score": _round(overall.get("score")),
            "label": overall.get("label", "中性"),
            "mentions": mentions,
            "inputs": int(report.get("input_posts") or 0),
            "removed": added,
            "removed_ratio": _round(added / (int(report.get("input_posts") or 0) or 1)),
            "reads": reads,
            "reads_per_post": _round(reads / mentions, 1) if mentions else 0.0,
            "dispersion": dispersion,
            "agreement": _round(max(0.0, min(100.0, (1 - dispersion / .55) * 100)), 1) if mentions else 0.0,
            "quality": overview_quality,
            "sources": source_items,
            "unknown_time": unknown_hour,
        },
        "quality": report.get("quality") or {},
        "names": {
            instrument: str((config.get("names") or {}).get(instrument, instrument))
            for instrument in instruments
        },
        "cleaning": {
            key: report.get(key)
            for key in ("input_posts", "kept_posts", "removed", "removed_total",
                        "normalized_posts", "missing_author", "by_instrument",
                        "duplicate_groups", "duplicate_group_count", "notes")
        },
        "authors": authors,
        "divergence": divergence,
        "hours": hours,
        "keywords": keywords,
        "archive": archive,
        "trend": trend,
        "anomalies": anomalies,
        "warnings": daily.get("warnings") or [],
        "limits": list(_LIMITS),
    }
    return insights


# ---------------------------------------------------------------------------
# HTML rendering


def _esc(value) -> str:
    return html_module.escape(str(value if value is not None else ""))


def _tone(score) -> str:
    value = float(score or 0)
    return "pos" if value >= .18 else "neg" if value <= -.18 else "flat"


def _fmt_score(value) -> str:
    return f"{float(value or 0):+.2f}"


def _grade_class(grade: str) -> str:
    return {"A": "grade-a", "B": "grade-b", "C": "grade-c", "D": "grade-d"}.get(grade, "grade-d")


def _card(label: str, value: str, sub: str, tone: str = "") -> str:
    return (
        f'<div class="metric"><div class="label">{_esc(label)}</div>'
        f'<div class="value {tone}">{_esc(value)}</div>'
        f'<div class="sub">{_esc(sub)}</div></div>'
    )


def _quality_table(insight: dict) -> str:
    quality = insight.get("quality") or {}
    authors = insight.get("authors") or {}
    if not quality:
        return '<p class="muted">没有可用的质量评估。</p>'
    rows = []
    names = insight.get("names") or {}
    for instrument, value in quality.items():
        stats = (authors.get(instrument) or {}).get("stats") or {}
        rows.append(
            "<tr>"
            f'<td class="nowrap">{_esc(names.get(instrument, instrument))} '
            f'<span class="code">{_esc(instrument.split(".")[-1])}</span></td>'
            f'<td><span class="grade {_grade_class(value.get("grade"))}">{_esc(value.get("grade"))}</span></td>'
            f'<td class="num">{_esc(value.get("score"))}</td>'
            f'<td class="num">{_esc(stats.get("posts", 0))}</td>'
            f'<td class="num">{_esc(stats.get("unique_authors", 0))} / {_esc(stats.get("effective_authors", 0))}</td>'
            f'<td class="num">{float(stats.get("top_share") or 0):.0%}</td>'
            f'<td class="num">{float(stats.get("media_share") or 0):.0%}</td>'
            f'<td class="muted">{_esc("；".join(value.get("reasons") or []))}</td>'
            "</tr>"
        )
    return (
        '<div class="scroll"><table><thead><tr><th>证券</th><th>质量</th><th>得分</th>'
        '<th>有效帖</th><th>作者 / 有效</th><th>头部占比</th><th>资讯号占比</th><th>依据</th>'
        "</tr></thead><tbody>" + "".join(rows) + "</tbody></table></div>"
    )


def _funnel(insight: dict) -> str:
    cleaning = insight.get("cleaning") or {}
    removed = cleaning.get("removed") or {}
    labels = {
        "invalid_date": "日期不符", "outside_universe": "非配置证券",
        "empty_title": "空标题", "low_information": "低信息",
        "spam": "广告/荐股", "duplicate_exact": "精确重复",
        "duplicate_near": "近似重复",
    }
    chips = "".join(
        f'<span class="chip">{_esc(labels.get(key, key))} <b>{int(value or 0)}</b></span>'
        for key, value in removed.items()
    )
    return (
        '<div class="funnel">'
        f'<div class="step"><span class="muted">原始归档</span><b>{_esc(cleaning.get("input_posts", 0))}</b></div>'
        '<div class="arrow">→</div>'
        f'<div class="step kept"><span class="muted">清洗后</span><b>{_esc(cleaning.get("kept_posts", 0))}</b></div>'
        '<div class="arrow">→</div>'
        f'<div class="step"><span class="muted">剔除合计</span><b>{_esc(cleaning.get("removed_total", 0))}</b></div>'
        f'<div class="chips">{chips or "<span class=muted>无剔除</span>"}</div>'
        "</div>"
    )


def _archive_section(insight: dict) -> str:
    archive = insight.get("archive") or {}
    rows = archive.get("rows") or []
    if not rows:
        return '<p class="muted">暂无归档数据。</p>'
    labels = {
        "invalid_date": "日期不符", "outside_universe": "非配置证券",
        "empty_title": "空标题", "low_information": "低信息",
        "spam": "广告/荐股", "duplicate_exact": "精确重复",
        "duplicate_near": "近似重复",
    }
    removed_chips = "".join(
        f'<span class="chip">{_esc(labels.get(key, key))} <b>{int(value or 0)}</b></span>'
        for key, value in (archive.get("removed") or {}).items() if int(value or 0)
    ) or '<span class="muted">无剔除</span>'
    grade_chips = "".join(
        f'<span class="chip">质量 {_esc(grade)} <b>{count}</b></span>'
        for grade, count in sorted((archive.get("grades") or {}).items())
    )
    table_rows = "".join(
        "<tr>"
        f'<td class="nowrap">{_esc(row.get("date"))}</td>'
        f'<td class="num">{_esc(row.get("input_posts"))} → {_esc(row.get("kept_posts"))}</td>'
        f'<td class="num">{_esc(row.get("removed_total"))}</td>'
        f'<td class="num">{_esc(row.get("low_information"))}</td>'
        f'<td class="num">{_esc(row.get("spam"))}</td>'
        f'<td class="num">{_esc(row.get("duplicates"))}</td>'
        f'<td><span class="grade {_grade_class(row.get("grade"))}">{_esc(row.get("grade"))}</span></td>'
        f'<td class="num {_tone(row.get("score"))}">{_fmt_score(row.get("score"))}</td>'
        f'<td class="num">{_esc(row.get("mentions"))}</td>'
        f'<td class="num">{_esc(row.get("sources"))}</td>'
        "</tr>"
        for row in rows
    )
    return (
        '<div class="panel">'
        f'<p class="muted">{_esc(archive.get("start"))} ~ {_esc(archive.get("end"))} · '
        f'{_esc(archive.get("days"))} 个归档日 · 原始 {_esc(archive.get("input_posts"))} → '
        f'有效 {_esc(archive.get("kept_posts"))} · 剔除 {_esc(archive.get("removed_total"))} · '
        f'加权情绪 {_fmt_score(archive.get("avg_score"))} · 资讯号帖 {_esc(archive.get("media_posts"))}</p>'
        f'<div class="chips">{removed_chips} {grade_chips}</div>'
        '<div class="scroll"><table><thead><tr><th>日期</th><th>原始 → 有效</th><th>剔除</th>'
        '<th>低信息</th><th>广告</th><th>重复</th><th>质量</th><th>情绪</th><th>提及</th><th>来源</th>'
        '</tr></thead><tbody>' + table_rows + "</tbody></table></div></div>"
    )


def _author_tables(insight: dict) -> str:
    authors = insight.get("authors") or {}
    names = insight.get("names") or {}
    blocks = []
    for instrument, payload in authors.items():
        stats = payload.get("stats") or {}
        rows = []
        for item in payload.get("top") or []:
            tag = "资讯" if item.get("type") == "media" else "个人" if item.get("type") == "personal" else "未知"
            tag_class = "tag-media" if item.get("type") == "media" else "tag-personal"
            rows.append(
                "<tr>"
                f'<td>{_esc(item.get("author"))}</td>'
                f'<td><span class="tag {tag_class}">{tag}</span></td>'
                f'<td class="num">{_esc(item.get("posts"))}</td>'
                f'<td class="num">{float(item.get("share") or 0):.0%}</td>'
                f'<td class="num {_tone(item.get("avg_score"))}">{_fmt_score(item.get("avg_score"))}</td>'
                "</tr>"
            )
        alerts = "".join(f"<li>{_esc(item)}</li>" for item in stats.get("alerts") or [])
        blocks.append(
            f'<div class="panel"><h3>{_esc(names.get(instrument, instrument))} '
            f'<span class="code">{_esc(instrument.split(".")[-1])}</span> '
            f'<span class="muted">作者 {_esc(stats.get("unique_authors", 0))} · '
            f'有效 {_esc(stats.get("effective_authors", 0))}</span></h3>'
            + ('<ul class="alerts">' + alerts + "</ul>" if alerts else "")
            + '<div class="scroll"><table><thead><tr><th>作者</th><th>类型</th>'
              '<th>帖子</th><th>占比</th><th>平均情绪</th></tr></thead><tbody>'
            + "".join(rows) + "</tbody></table></div></div>"
        )
    return "".join(blocks) or '<p class="muted">没有作者数据。</p>'


def _source_tables(insight: dict) -> str:
    divergence = insight.get("divergence") or {}
    names = insight.get("names") or {}
    blocks = []
    for instrument, payload in divergence.items():
        items = payload.get("items") or []
        rows = "".join(
            f"<tr><td>{_esc(SOURCE_LABELS.get(item.get('source'), item.get('source')))}</td>"
            f'<td class="num">{_esc(item.get("posts"))}</td>'
            f'<td class="num">{float(item.get("share") or 0):.0%}</td>'
            f'<td class="num {_tone(item.get("avg_score"))}">{_fmt_score(item.get("avg_score"))}</td></tr>'
            for item in items
        )
        spread = payload.get("spread")
        note = (
            f'<p class="risk">来源分歧 {float(spread):+.2f}，不同论坛观点明显不一致。</p>'
            if payload.get("alert") else
            f'<p class="muted">来源分歧 {"—" if spread is None else f"{float(spread):+.2f}"}</p>'
        )
        blocks.append(
            f'<div class="panel"><h3>{_esc(names.get(instrument, instrument))} '
            f'<span class="code">{_esc(instrument.split(".")[-1])}</span></h3>'
            '<div class="scroll"><table><thead><tr><th>来源</th><th>帖子</th><th>占比</th>'
            '<th>平均情绪</th></tr></thead><tbody>' + rows + "</tbody></table></div>"
            + note + "</div>"
        )
    return "".join(blocks) or '<p class="muted">没有来源数据。</p>'


def _hour_chart(insight: dict) -> str:
    hours = insight.get("hours") or []
    maximum = max((int(item.get("posts") or 0) for item in hours), default=0)
    if not maximum:
        return '<p class="muted">没有可用的发帖时间。</p>'
    bars = []
    for item in hours:
        posts = int(item.get("posts") or 0)
        height = 4 + posts / maximum * 54 if posts else 2
        tone = _tone(item.get("avg_score"))
        title = f'{item.get("hour"):02d} 时 · {posts} 帖 · 情绪 {_fmt_score(item.get("avg_score"))}' if posts else f'{item.get("hour"):02d} 时 · 0 帖'
        bars.append(
            f'<span class="hourbar {tone}" style="height:{height:.1f}px" title="{_esc(title)}">'
            f'<i>{item.get("hour"):02d}</i></span>'
        )
    unknown = int((insight.get("overview") or {}).get("unknown_time") or 0)
    return '<div class="hours">' + "".join(bars) + "</div>" + (
        f'<p class="muted">另有 {unknown} 条帖子缺少可解析时间。</p>' if unknown else ""
    )


def _keyword_chips(insight: dict) -> str:
    keywords = insight.get("keywords") or {}
    def chips(items, tone):
        return "".join(
            f'<span class="chip {tone}">{_esc(item.get("term") or item.get("text"))} '
            f'<b>{_esc(item.get("count"))}</b></span>'
            for item in items or []
        )
    positive = chips(keywords.get("positive"), "pos")
    negative = chips(keywords.get("negative"), "neg")
    phrases = chips(keywords.get("phrases"), "")
    return (
        '<div class="panel"><h3>正面词</h3><div class="chips">' + (positive or '<span class="muted">无</span>') + "</div></div>"
        '<div class="panel"><h3>负面词</h3><div class="chips">' + (negative or '<span class="muted">无</span>') + "</div></div>"
        '<div class="panel"><h3>高频片段</h3><div class="chips">' + (phrases or '<span class="muted">无</span>') + "</div></div>"
    )


def _anomaly_list(insight: dict) -> str:
    anomalies = insight.get("anomalies") or []
    if not anomalies:
        return '<p class="muted">未触发异常规则；仍需结合样本量阅读情绪分。</p>'
    labels = {"high": "高", "medium": "中", "low": "低"}
    items = "".join(
        f'<li class="risk {item.get("severity")}"><span class="severity">{labels.get(item.get("severity"), "?")}</span>'
        f'<span>{_esc(item.get("message"))}</span></li>'
        for item in anomalies
    )
    return f'<ul class="risk-list">{items}</ul>'


def _trend_table(insight: dict) -> str:
    trend = insight.get("trend") or {}
    days = trend.get("days") or []
    if not days:
        return '<p class="muted">暂无历史。</p>'
    rows = "".join(
        f"<tr><td>{_esc(item.get('date'))}</td>"
        f'<td class="num {_tone(item.get("score"))}">{_fmt_score(item.get("score"))}</td>'
        f'<td class="num">{_esc(item.get("mentions"))}</td>'
        f'<td class="num">{_esc(item.get("heat"))}</td>'
        f'<td><span class="grade {_grade_class(item.get("grade"))}">{_esc(item.get("grade"))}</span></td></tr>'
        for item in days
    )
    return (
        '<div class="scroll"><table><thead><tr><th>日期</th><th>情绪分</th><th>提及</th>'
        '<th>热度</th><th>质量</th></tr></thead><tbody>' + rows + "</tbody></table></div>"
    )


def _duplicate_table(insight: dict) -> str:
    groups = (insight.get("cleaning") or {}).get("duplicate_groups") or []
    if not groups:
        return '<p class="muted">未发现重复或近似重复帖子。</p>'
    rows = "".join(
        f"<tr><td>{_esc('精确' if group.get('type') == 'exact' else '近似')}</td>"
        f"<td>{_esc(group.get('instrument_id'))}</td>"
        f"<td>{_esc(group.get('kept_title'))}</td>"
        f'<td class="num">{_esc(group.get("dropped_count"))}</td>'
        f'<td class="num">{_esc(group.get("similarity", "—"))}</td>'
        f'<td class="num">{_esc(group.get("kept_engagement"))}</td></tr>'
        for group in groups[:12]
    )
    more = ""
    total = int((insight.get("cleaning") or {}).get("duplicate_group_count") or len(groups))
    if total > 12:
        more = f'<p class="muted">仅展示前 12 组，共 {total} 组。</p>'
    return (
        '<div class="scroll"><table><thead><tr><th>类型</th><th>证券</th><th>保留标题</th>'
        '<th>合并数</th><th>相似度</th><th>互动量</th></tr></thead><tbody>'
        + rows + "</tbody></table></div>" + more
    )


def render_insights(insight: dict) -> str:
    cleaning = insight.get("cleaning") or {}
    overview = insight.get("overview") or {}
    quality = overview.get("quality") or {}
    grade = quality.get("grade", "-")
    by_grade = " / ".join(
        f"{instrument.split('.')[-1]} {value}" for instrument, value in (quality.get("by_instrument") or {}).items()
    ) or "—"
    warnings = insight.get("warnings") or []
    warning_html = (
        '<section class="notice"><strong>抓取提示</strong><ul>'
        + "".join(f"<li>{_esc(item)}</li>" for item in warnings)
        + "</ul></section>"
        if warnings else ""
    )
    sources = "、".join(
        SOURCE_LABELS.get(item.get("source"), item.get("source"))
        for item in overview.get("sources") or []
    ) or "暂无"
    top_share = max(
        (float((payload.get("stats") or {}).get("top_share") or 0)
         for payload in (insight.get("authors") or {}).values()),
        default=0.0,
    )
    report_name = f"{insight.get('date')}.html"
    return f"""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>BILLIONAIRE QUANT · 舆情清洗与深度分析 {_esc(insight.get('date'))}</title>
<style>
:root{{color-scheme:dark;--bg:#0b0e11;--panel:#181a20;--card:#1e2329;--line:#2b3139;--text:#eaecef;--muted:#848e9c;--yellow:#fcd535;--green:#0ecb81;--red:#f6465d;--orange:#f0a020}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--text);font:15px/1.65 "Microsoft YaHei UI","Segoe UI","Microsoft YaHei",sans-serif}}
main{{max-width:1180px;margin:0 auto;padding:34px 22px 50px}}a{{color:var(--yellow);text-decoration:none}}a:hover{{text-decoration:underline}}
header{{border-bottom:1px solid var(--line);padding-bottom:22px;margin-bottom:22px}}.brand{{color:var(--yellow);font-weight:800;letter-spacing:.08em;font-size:13px}}
h1{{font-size:30px;margin:8px 0 6px}}h2{{font-size:20px;margin:30px 0 12px}}h3{{font-size:16px;margin:0 0 8px}}.muted{{color:var(--muted)}}.code{{color:var(--muted);font-size:14px;font-weight:400;margin-left:6px}}
.grid{{display:grid;grid-template-columns:repeat(5,1fr);gap:10px}}.metric,.panel,.notice,.funnel{{background:var(--card);border:1px solid var(--line);border-radius:10px}}
.metric{{padding:13px 15px}}.label{{color:var(--muted);font-size:12px}}.value{{font-size:22px;font-weight:800;margin-top:2px}}.sub{{color:var(--muted);font-size:11px;margin-top:2px}}
.pos{{color:var(--green)}}.neg{{color:var(--red)}}.flat{{color:var(--text)}}
.funnel{{padding:14px 16px;display:flex;align-items:center;gap:14px;flex-wrap:wrap}}.step{{display:flex;flex-direction:column;min-width:78px}}.step b{{font-size:22px}}.step.kept b{{color:var(--yellow)}}.arrow{{color:var(--muted)}}
.chips{{display:flex;gap:6px;flex-wrap:wrap}}.chip{{display:inline-block;padding:2px 9px;border-radius:10px;font-size:11px;border:1px solid var(--line);background:var(--panel);color:var(--muted)}}.chip b{{color:var(--text)}}.chip.pos{{border-color:rgba(14,203,129,.35);color:var(--green)}}.chip.neg{{border-color:rgba(246,70,93,.35);color:var(--red)}}
.panel{{padding:16px;margin:10px 0}}.scroll{{overflow-x:auto}}table{{border-collapse:collapse;width:100%;font-size:13px;font-variant-numeric:tabular-nums}}th,td{{text-align:left;padding:8px 10px;border-bottom:1px solid var(--line)}}th{{color:var(--muted);font-size:11px;font-weight:600;background:var(--panel)}}td.num{{text-align:right}}.nowrap{{white-space:nowrap}}
.grade{{display:inline-block;min-width:22px;text-align:center;padding:1px 7px;border-radius:9px;font-size:11px;font-weight:800;border:1px solid var(--line)}}.grade-a{{color:var(--green);border-color:rgba(14,203,129,.4);background:rgba(14,203,129,.1)}}.grade-b{{color:var(--yellow);border-color:rgba(252,213,53,.4);background:rgba(252,213,53,.1)}}.grade-c{{color:var(--orange);border-color:rgba(240,160,32,.4);background:rgba(240,160,32,.1)}}.grade-d{{color:var(--red);border-color:rgba(246,70,93,.4);background:rgba(246,70,93,.1)}}
.tag{{display:inline-block;padding:1px 7px;border-radius:9px;font-size:11px;border:1px solid var(--line)}}.tag-media{{color:var(--orange)}}.tag-personal{{color:var(--muted)}}
.alerts{{margin:0 0 8px;padding-left:18px;color:var(--orange);font-size:12px}}
.hours{{display:flex;align-items:flex-end;gap:4px;height:82px;padding:8px 4px 0;background:var(--panel);border:1px solid var(--line);border-radius:10px;overflow-x:auto}}.hourbar{{position:relative;flex:1;min-width:16px;background:#474d57;border-radius:2px 2px 0 0;display:inline-block}}.hourbar.pos{{background:var(--green)}}.hourbar.neg{{background:var(--red)}}.hourbar i{{position:absolute;top:100%;left:50%;transform:translateX(-50%);font-style:normal;font-size:9px;color:var(--muted);margin-top:2px}}
.risk-list{{list-style:none;margin:0;padding:0}}.risk{{display:flex;gap:10px;align-items:flex-start;padding:9px 12px;margin:6px 0;background:var(--card);border:1px solid var(--line);border-radius:8px;font-size:13px}}.risk.high{{border-left:3px solid var(--red)}}.risk.medium{{border-left:3px solid var(--orange)}}.risk.low{{border-left:3px solid var(--yellow)}}
.severity{{flex:0 0 auto;font-size:11px;font-weight:800;padding:1px 7px;border-radius:9px;background:var(--panel);border:1px solid var(--line);color:var(--muted)}}
.notice{{padding:14px 18px;margin-top:22px;border-left:3px solid var(--yellow)}}.notice ul{{margin:8px 0 0;padding-left:20px;color:var(--muted)}}
footer{{margin-top:38px;padding-top:16px;border-top:1px solid var(--line);color:var(--muted);font-size:12px}}
@media(max-width:900px){{.grid{{grid-template-columns:repeat(2,1fr)}}h1{{font-size:24px}}}}
</style>
<main>
<header><div class="brand">BILLIONAIRE QUANT</div><h1>舆情清洗与深度分析</h1>
<p class="muted">{_esc(insight.get('date'))} · 生成 {_esc(insight.get('generated_at'))} · 来源：{_esc(sources)}</p>
<p class="muted">清洗漏斗 · 数据质量 · 作者集中度 · 来源分歧 · 关键词 · 异常提示。仅作研究参考，不构成投资建议。
<a href="{_esc(report_name)}">查看舆情日报 →</a></p></header>
<section class="grid">
{_card("有效帖子", str(overview.get("mentions", 0)), f"清洗剔除 {overview.get('removed', 0)} / {overview.get('inputs', 0)}")}
{_card("舆情分", _fmt_score(overview.get("score")), overview.get("label", "中性"), _tone(overview.get("score")))}
{_card("情绪一致性", f"{float(overview.get('agreement') or 0):.0f}", f"离散度 {float(overview.get('dispersion') or 0):.2f}")}
{_card("头部作者占比", f"{top_share:.0%}", "跨证券最高值")}
{_card("数据质量", str(grade), by_grade, "pos" if grade == "A" else "neg" if grade == "D" else "")}
</section>
{warning_html}
<h2>清洗漏斗</h2>
{_funnel(insight)}
<h2>归档清洗汇总</h2>
{_archive_section(insight)}
<h2>数据质量</h2>
{_quality_table(insight)}
<h2>作者集中度</h2>
{_author_tables(insight)}
<h2>来源分布与分歧</h2>
{_source_tables(insight)}
<h2>发帖时间分布</h2>
{_hour_chart(insight)}
<h2>关键词与话题</h2>
{_keyword_chips(insight)}
<h2>异常与风险</h2>
{_anomaly_list(insight)}
<h2>近 7 次趋势</h2>
{_trend_table(insight)}
<h2>重复合并明细</h2>
{_duplicate_table(insight)}
<section class="notice"><strong>口径与限制</strong><ul>
{"".join(f"<li>{_esc(item)}</li>" for item in insight.get("limits") or _LIMITS)}
</ul></section>
<p class="muted">清洗后有效 {_esc(cleaning.get('kept_posts', 0))} 条；原始 {_esc(cleaning.get('input_posts', 0))} 条；规范化 {_esc(cleaning.get('normalized_posts', 0))} 条；重复组 {_esc(cleaning.get('duplicate_group_count', 0))} 组。</p>
<footer>BILLIONAIRE QUANT · 本机离线分析 · 数据归档于 local/sentiment · {_esc(datetime.now(CST).strftime('%Y-%m-%d %H:%M'))}</footer>
</main></html>"""


def write_insights(root: Path, insight: dict) -> dict:
    """Persist JSON and self-contained HTML; return workspace-relative paths."""
    from personal_quant.sentiment import store

    root = Path(root)
    trade_date = str(insight.get("date"))
    json_path = root / "local" / "sentiment" / "insights" / f"{trade_date}.json"
    store._write_json(json_path, insight)
    reports = root / "local" / "sentiment" / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    content = render_insights(insight)
    targets = (reports / f"insights-{trade_date}.html", reports / "insights-latest.html")
    for target in targets:
        temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
        temporary.write_text(content, encoding="utf-8")
        atomic_replace(temporary, target)
    return {
        "json": str(json_path.relative_to(root)).replace("\\", "/"),
        "report": str(targets[0].relative_to(root)).replace("\\", "/"),
    }

"""Daily engagement-weighted sentiment aggregation."""
from __future__ import annotations

from collections import Counter
from datetime import datetime
import math

from personal_quant.sentiment.cleaning import clean_posts
from personal_quant.sentiment.lexicon import analyze_text, label_for
from personal_quant.sentiment.sources import CST


def _heat(reads: int, comments: int, mentions: int) -> int:
    signal = reads + 5 * comments
    if signal <= 0:
        signal = mentions * 20
    if signal <= 0:
        return 0
    return min(100, round(100 * math.log1p(signal) / math.log1p(200_000)))


def _confidence(mentions: int, analysis: dict) -> tuple[str, float]:
    minimum = max(1, int(analysis.get("min_posts", 5)))
    strong = max(minimum + 1, int(analysis.get("confidence_posts", 30)))
    if mentions < minimum:
        return "低", round(min(1.0, mentions / strong), 2)
    if mentions < strong:
        return "中", round(min(1.0, mentions / strong), 2)
    return "高", 1.0


def analyze_posts(posts: list[dict], trade_date: str, config: dict,
                  previous: dict | None = None, errors: list[str] | None = None,
                  cleaning: dict | None = None) -> dict:
    analysis = config.get("analysis") or {}
    spam_keywords = analysis.get("spam_keywords") or []
    names = config.get("names") or {}
    instruments = (config.get("universe") or {}).get("instruments") or []
    cleaning = cleaning or clean_posts(posts, trade_date, config)
    cleaned_report = cleaning["report"]
    grouped = {}
    for post in cleaning["posts"]:
        grouped.setdefault(str(post.get("instrument_id")), []).append(post)

    symbols, warnings = {}, list(errors or [])
    total_spam = 0
    for instrument in instruments:
        rows = grouped.get(instrument, [])
        instrument_cleaning = (cleaned_report.get("by_instrument") or {}).get(instrument) or {}
        instrument_removed = instrument_cleaning.get("removed") or {}
        analyzed, spam_count = [], int(instrument_removed.get("spam") or 0)
        for post in rows:
            title = post.get("title_normalized") or post.get("title", "")
            content = post.get("content_normalized") or post.get("content", "")
            result = analyze_text(title, content, spam_keywords)
            reads = int(post.get("reads") or 0)
            comments = int(post.get("comments") or 0)
            weight = 1 + min(8.0, math.log1p(reads) + 1.5 * math.log1p(comments))
            analyzed.append({
                "title": title,
                "author": post.get("author", ""),
                "published_at": post.get("published_at", ""),
                "url": post.get("url", ""),
                "source": post.get("source", ""),
                "post_id": post.get("post_id", ""),
                "reads": reads,
                "comments": comments,
                "score": result["score"],
                "label": result["label"],
                "weight": weight,
            })
        total_spam += spam_count
        mentions = len(analyzed)
        reads_sum = sum(row["reads"] for row in analyzed)
        comments_sum = sum(row["comments"] for row in analyzed)
        total_weight = sum(row["weight"] for row in analyzed)
        score = round(
            sum(row["score"] * row["weight"] for row in analyzed) / total_weight, 4
        ) if total_weight else 0.0
        bullish = sum(1 for row in analyzed if row["score"] >= .18)
        bearish = sum(1 for row in analyzed if row["score"] <= -.18)
        neutral = mentions - bullish - bearish
        confidence_label, confidence_value = _confidence(mentions, analysis)
        positive = sorted(
            (row for row in analyzed if row["score"] >= .18),
            key=lambda row: row["score"] * row["weight"], reverse=True,
        )[:3]
        negative = sorted(
            (row for row in analyzed if row["score"] <= -.18),
            key=lambda row: abs(row["score"]) * row["weight"], reverse=True,
        )[:3]
        neutral_posts = sorted(
            (row for row in analyzed if -.18 < row["score"] < .18),
            key=lambda row: row["weight"], reverse=True,
        )[:2]
        top_posts, seen_posts = [], set()
        for row in positive + negative + neutral_posts:
            if row["post_id"] in seen_posts:
                continue
            seen_posts.add(row["post_id"])
            top_posts.append(row)
        top_posts = top_posts[:6]
        previous_symbol = ((previous or {}).get("symbols") or {}).get(instrument) or {}
        symbol = {
            "instrument_id": instrument,
            "board": instrument.split(".")[-1],
            "name": names.get(instrument, instrument),
            "status": "ready" if mentions else "no_data",
            "score": score,
            "label": label_for(score),
            "mentions": mentions,
            "unique_authors": len({row["author"] for row in analyzed if row["author"]}),
            "reads": reads_sum,
            "comments": comments_sum,
            "heat": _heat(reads_sum, comments_sum, mentions),
            "confidence": confidence_label,
            "confidence_value": confidence_value,
            "bullish": bullish,
            "bearish": bearish,
            "neutral": neutral,
            "bullish_ratio": round(bullish / mentions, 4) if mentions else 0.0,
            "bearish_ratio": round(bearish / mentions, 4) if mentions else 0.0,
            "neutral_ratio": round(neutral / mentions, 4) if mentions else 0.0,
            "spam_filtered": spam_count,
            "low_info_filtered": int(instrument_removed.get("low_information") or 0),
            "duplicates_removed": int(instrument_removed.get("duplicate_exact") or 0)
            + int(instrument_removed.get("duplicate_near") or 0),
            "cleaning_removed": max(
                0, int(instrument_cleaning.get("input") or 0) - int(instrument_cleaning.get("kept") or mentions)
            ),
            "source_counts": dict(Counter(row["source"] for row in analyzed)),
            "delta_score": round(score - float(previous_symbol.get("score", 0)), 4)
            if previous_symbol else None,
            "delta_mentions": mentions - int(previous_symbol.get("mentions", 0))
            if previous_symbol else None,
            "top_posts": [
                {
                    "title": row["title"],
                    "author": row["author"],
                    "published_at": row["published_at"],
                    "url": row["url"],
                    "source": row["source"],
                    "score": row["score"],
                    "label": row["label"],
                    "reads": row["reads"],
                    "comments": row["comments"],
                }
                for row in top_posts
            ],
        }
        if not mentions:
            warnings.append(f"{instrument}: 当日暂无可分析帖子")
        symbols[instrument] = symbol

    ready = [symbol for symbol in symbols.values() if symbol["mentions"]]
    mentions = sum(symbol["mentions"] for symbol in ready)
    overall_score = round(
        sum(symbol["score"] * symbol["mentions"] for symbol in ready) / mentions, 4
    ) if mentions else 0.0
    reads_sum = sum(symbol["reads"] for symbol in ready)
    comments_sum = sum(symbol["comments"] for symbol in ready)
    bullish = sum(symbol["bullish"] for symbol in ready)
    bearish = sum(symbol["bearish"] for symbol in ready)
    previous_overall = ((previous or {}).get("overall") or {})
    overall = {
        "score": overall_score,
        "label": label_for(overall_score),
        "mentions": mentions,
        "reads": reads_sum,
        "comments": comments_sum,
        "heat": _heat(reads_sum, comments_sum, mentions),
        "bullish": bullish,
        "bearish": bearish,
        "neutral": mentions - bullish - bearish,
        "bullish_ratio": round(bullish / mentions, 4) if mentions else 0.0,
        "bearish_ratio": round(bearish / mentions, 4) if mentions else 0.0,
        "delta_score": round(overall_score - float(previous_overall.get("score", 0)), 4)
        if previous_overall else None,
        "delta_mentions": mentions - int(previous_overall.get("mentions", 0))
        if previous_overall else None,
    }
    sources = sorted({row["source"] for row in posts if row.get("trade_date") == trade_date})
    return {
        "date": trade_date,
        "generated_at": datetime.now(CST).isoformat(timespec="seconds"),
        "status": "ready" if mentions else "empty",
        "method": "公开列表标题/摘要 + 文本清洗 + 本地金融词典；按阅读/评论互动量加权",
        "sources": sources,
        "overall": overall,
        "symbols": symbols,
        "post_count": mentions,
        "spam_filtered": total_spam,
        "cleaning": cleaned_report,
        "quality": cleaned_report.get("quality") or {},
        "warnings": list(dict.fromkeys(warnings)),
    }

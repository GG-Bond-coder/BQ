"""Deterministic cleaning and quality scoring for archived forum posts.

The cleaner is intentionally local and explainable:

* text normalisation (HTML entities/tags, full-width forms, zero-width chars)
* invalid-date / out-of-universe / empty / low-information / spam filtering
* exact and near-duplicate merging (character 3-grams + containment), keeping
  the post with the highest interaction volume
* per-instrument author concentration and a 0-100 data-quality grade

It never drops media/announcement posts silently; they are counted separately
so a feed account is not mistaken for independent retail opinion.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from itertools import combinations
import html as html_module
import re
import unicodedata

from personal_quant.sentiment.lexicon import DEFAULT_SPAM

_HTML_TAG = re.compile(r"<[^>\n]{1,200}>")
_URL = re.compile(r"https?://\S+")
_STOCK_TAG = re.compile(r"\$[^$\n]{1,60}\$")
_MENTION = re.compile(r"@[\w\u4e00-\u9fff-]{1,24}")
_SPACE = re.compile(r"\s+")
_NON_WORD = re.compile(r"[\W_]+", re.UNICODE)
_NUMERIC = re.compile(r"^[0-9.]+$")
_EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]")
_ZERO_WIDTH = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff"))
_MEDIA_HINTS = ("资讯", "快讯", "公告", "新闻", "财经", "日报", "晚报", "时报", "观察", "数据")

# Near-duplicate comparisons are capped so a bot flood cannot make cleaning
# quadratic. Posting lists above this size are boilerplate, not a signal.
_MAX_DF = 64
_MAX_PAIR_CHECKS = 200_000
# Short titles need at least 10 characters (8 trigrams) before near-duplicate
# comparison; otherwise "利好涨停100" and "利好涨停1007" collapse by prefix.
_MIN_NEAR_GRAMS = 8


def normalize_text(value) -> str:
    """Normalise a title/snippet while keeping the original wording."""
    text = str(value or "")
    text = html_module.unescape(text)
    text = _HTML_TAG.sub(" ", text)
    text = text.translate(_ZERO_WIDTH)
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("\u3000", " ")
    text = _URL.sub(" ", text)
    text = _EMOJI.sub("", text)
    text = _SPACE.sub(" ", text)
    return text.strip()


def _title_key(title: str) -> str:
    return _NON_WORD.sub("", str(title or "").lower())


def _informative_core(title: str) -> str:
    text = _STOCK_TAG.sub(" ", title)
    text = _MENTION.sub(" ", text)
    return _NON_WORD.sub("", text)


def _is_low_information(title: str, min_chars: int, tokens: tuple[str, ...]) -> bool:
    core = _informative_core(title)
    if len(core) < min_chars:
        return True
    if _NUMERIC.fullmatch(core):
        return True
    if len(core) < 12 and len(set(core)) <= 2:
        return True
    stripped = core
    for token in tokens:
        if token:
            stripped = stripped.replace(token, "")
    return len(stripped) < 2


def _is_spam(title: str, content: str, keywords: tuple[str, ...]) -> bool:
    text = f"{title} {content}"[:2500].lower()
    return any(keyword in text for keyword in keywords)


def author_type(author: str) -> str:
    name = str(author or "").strip()
    if not name or name == "未知":
        return "unknown"
    return "media" if any(hint in name for hint in _MEDIA_HINTS) else "personal"


def _engagement(post: dict) -> int:
    return int(post.get("reads") or 0) + 5 * int(post.get("comments") or 0)


def _trigrams(text: str) -> set[str]:
    key = _title_key(text)[:500]
    return {key[index:index + 3] for index in range(max(0, len(key) - 2))}


def _similar(left: set[str], right: set[str], threshold: float) -> float:
    """Return the similarity of two gram sets, or 0 when below threshold."""
    if len(left) < _MIN_NEAR_GRAMS or len(right) < _MIN_NEAR_GRAMS:
        return 0.0
    intersection = len(left & right)
    if not intersection:
        return 0.0
    similarity = intersection / len(left | right)
    if similarity >= threshold:
        return similarity
    shorter, longer = sorted((left, right), key=len)
    # A short official announcement is often re-posted with an added prefix.
    if len(shorter) >= 10 and len(shorter & longer) / len(shorter) >= .85:
        return max(threshold, .85)
    return 0.0


class _UnionFind:
    def __init__(self, size: int):
        self.parent = list(range(size))

    def find(self, index: int) -> int:
        while self.parent[index] != index:
            self.parent[index] = self.parent[self.parent[index]]
            index = self.parent[index]
        return index

    def union(self, left: int, right: int) -> None:
        left_root, right_root = self.find(left), self.find(right)
        if left_root != right_root:
            self.parent[right_root] = left_root


def _exact_duplicates(rows: list[dict]) -> tuple[list[dict], list[dict], int]:
    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for row in rows:
        groups[(str(row.get("instrument_id")), _title_key(row["title_normalized"]))].append(row)
    kept, details, removed = [], [], 0
    for members in groups.values():
        keeper = max(members, key=lambda row: (row["engagement"], -row["_index"]))
        kept.append(keeper)
        if len(members) < 2:
            continue
        dropped = [row for row in members if row is not keeper]
        removed += len(dropped)
        details.append({
            "type": "exact",
            "instrument_id": keeper.get("instrument_id"),
            "kept_title": keeper.get("title", ""),
            "kept_post_id": keeper.get("post_id", ""),
            "kept_engagement": keeper["engagement"],
            "dropped": [
                {"title": row.get("title", ""), "post_id": row.get("post_id", ""),
                 "source": row.get("source", ""), "author": row.get("author", ""),
                 "engagement": row["engagement"]}
                for row in dropped[:5]
            ],
            "dropped_count": len(dropped),
        })
    kept.sort(key=lambda row: row["_index"])
    return kept, details, removed


def _near_duplicates(rows: list[dict], threshold: float) -> tuple[list[dict], list[dict], int]:
    if len(rows) < 2:
        return rows, [], 0
    grams = [_trigrams(row["title_normalized"]) for row in rows]
    index: dict[str, list[int]] = defaultdict(list)
    for position, values in enumerate(grams):
        for gram in values:
            index[gram].append(position)
    union = _UnionFind(len(rows))
    checked: set[tuple[int, int]] = set()
    checks = 0
    for positions in index.values():
        if not (2 <= len(positions) <= _MAX_DF):
            continue
        for left, right in combinations(positions, 2):
            pair = (left, right) if left < right else (right, left)
            if pair in checked or union.find(pair[0]) == union.find(pair[1]):
                continue
            checked.add(pair)
            checks += 1
            if checks > _MAX_PAIR_CHECKS:
                break
            if _similar(grams[pair[0]], grams[pair[1]], threshold):
                union.union(pair[0], pair[1])
        if checks > _MAX_PAIR_CHECKS:
            break
    groups: dict[int, list[int]] = defaultdict(list)
    for position in range(len(rows)):
        groups[union.find(position)].append(position)
    drop: set[int] = set()
    details = []
    for members in groups.values():
        if len(members) < 2:
            continue
        keeper = max(members, key=lambda index: (rows[index]["engagement"], -rows[index]["_index"]))
        dropped = [index for index in members if index != keeper]
        drop.update(dropped)
        similarities = [
            _similar(grams[keeper], grams[index], threshold) for index in dropped
        ]
        details.append({
            "type": "near",
            "instrument_id": rows[keeper].get("instrument_id"),
            "kept_title": rows[keeper].get("title", ""),
            "kept_post_id": rows[keeper].get("post_id", ""),
            "kept_engagement": rows[keeper]["engagement"],
            "similarity": round(max(similarities) if similarities else threshold, 4),
            "dropped": [
                {"title": rows[index].get("title", ""), "post_id": rows[index].get("post_id", ""),
                 "source": rows[index].get("source", ""), "author": rows[index].get("author", ""),
                 "engagement": rows[index]["engagement"]}
                for index in dropped[:5]
            ],
            "dropped_count": len(dropped),
        })
    kept = [row for position, row in enumerate(rows) if position not in drop]
    return kept, details, len(drop)


def _author_stats(rows: list[dict], alert_share: float) -> dict:
    total = len(rows)
    counts = Counter(str(row.get("author") or "未知") for row in rows)
    if not counts:
        return {
            "posts": 0, "unique_authors": 0, "effective_authors": 0.0,
            "top_author": "", "top_posts": 0, "top_share": 0.0,
            "media_posts": 0, "media_share": 0.0,
            "personal_posts": 0, "personal_authors": 0,
            "top_personal_author": "", "top_personal_share": 0.0,
            "hhi": 0.0, "alert": False, "alerts": [],
        }
    media = [name for name in counts if author_type(name) == "media"]
    media_posts = sum(counts[name] for name in media)
    personal = {name: count for name, count in counts.items() if name not in media}
    hhi = sum((count / total) ** 2 for count in counts.values())
    effective = round(1 / hhi, 2) if hhi else 0.0
    top_author, top_posts = sorted(counts.items(), key=lambda item: (-item[1], item[0]))[0]
    top_share = round(top_posts / total, 4)
    top_personal_author, top_personal_posts = (
        sorted(personal.items(), key=lambda item: (-item[1], item[0]))[0]
        if personal else ("", 0)
    )
    top_personal_share = round(top_personal_posts / total, 4) if total else 0.0
    alerts = []
    if total >= 5 and top_share >= alert_share:
        alerts.append(f"头部作者“{top_author}”占 {top_share:.0%}（{top_posts}/{total} 帖）")
    if total >= 5 and effective < 2.5:
        alerts.append(f"有效作者数仅 {effective:.1f}（账号集中度偏高）")
    if total >= 5 and media_posts / total >= .6:
        alerts.append(f"疑似资讯/媒体号占 {media_posts / total:.0%}（{media_posts}/{total} 帖）")
    return {
        "posts": total,
        "unique_authors": len(counts),
        "effective_authors": effective,
        "top_author": top_author,
        "top_posts": top_posts,
        "top_share": top_share,
        "media_posts": media_posts,
        "media_share": round(media_posts / total, 4),
        "personal_posts": total - media_posts,
        "personal_authors": len(personal),
        "top_personal_author": top_personal_author,
        "top_personal_share": top_personal_share,
        "hhi": round(hhi, 4),
        "alert": bool(alerts),
        "alerts": alerts,
    }


def _quality(mentions: int, removed: int, stats: dict, sources: int) -> dict:
    score = 0.0
    score += 40 * min(1.0, mentions / 30)
    score += 25 * min(1.0, float(stats.get("effective_authors") or 0) / 8)
    score += {0: 0, 1: 4}.get(sources, 10)
    top_share = float(stats.get("top_share") or 0)
    if top_share >= .7:
        score -= 25
    elif top_share >= .5:
        score -= 15
    elif top_share >= .35:
        score -= 5
    media_share = float(stats.get("media_share") or 0)
    if media_share >= .7:
        score -= 10
    elif media_share >= .5:
        score -= 5
    removed_ratio = removed / (mentions + removed) if mentions + removed else 0.0
    if removed_ratio > .3:
        score -= 8
    score = round(max(0.0, min(100.0, score)), 1)
    grade = "A" if score >= 75 else "B" if score >= 55 else "C" if score >= 35 else "D"
    reasons = [
        f"有效帖子 {mentions} 条",
        f"独立作者 {stats.get('unique_authors', 0)}（有效 {stats.get('effective_authors', 0):.1f}）",
        f"来源 {sources} 个",
    ]
    if stats.get("top_author"):
        reasons.append(f"头部作者占比 {top_share:.0%}")
    if stats.get("media_posts"):
        reasons.append(f"疑似资讯号占比 {media_share:.0%}")
    if removed:
        reasons.append(f"清洗剔除 {removed} 条（{removed_ratio:.0%}）")
    if not mentions:
        reasons = ["当日无有效帖子"]
    return {"grade": grade, "score": score, "reasons": reasons}


def clean_posts(posts: list[dict], trade_date: str, config: dict) -> dict:
    """Clean one trading day of posts and return the kept rows plus a report."""
    analysis = config.get("analysis") or {}
    spam_keywords = tuple(
        dict.fromkeys(DEFAULT_SPAM + tuple(str(item) for item in analysis.get("spam_keywords") or ()))
    )
    try:
        min_chars = max(2, int(analysis.get("min_title_chars", 4)))
    except (TypeError, ValueError):
        min_chars = 4
    try:
        threshold = float(analysis.get("near_duplicate_threshold", .82))
    except (TypeError, ValueError):
        threshold = .82
    threshold = min(.99, max(.5, threshold))
    try:
        alert_share = float(analysis.get("author_alert_share", .4))
    except (TypeError, ValueError):
        alert_share = .4
    alert_share = min(.95, max(.1, alert_share))

    instruments = tuple((config.get("universe") or {}).get("instruments") or ())
    allowed = set(instruments) if instruments else None
    names = tuple(str(value) for value in (config.get("names") or {}).values())
    tokens = tuple(dict.fromkeys(names + tuple(instrument.split(".")[-1] for instrument in instruments)))

    removed_names = (
        "invalid_date", "outside_universe", "empty_title", "low_information",
        "spam", "duplicate_exact", "duplicate_near",
    )
    removed = {name: 0 for name in removed_names}
    by_instrument = {
        instrument: {"input": 0, "kept": 0, "removed": {name: 0 for name in removed_names}}
        for instrument in instruments
    }
    normalized = 0
    missing_author = 0
    candidates: list[dict] = []

    for index, raw in enumerate(posts):
        post = dict(raw)
        instrument = str(post.get("instrument_id") or "")
        if str(post.get("trade_date")) != trade_date:
            removed["invalid_date"] += 1
            continue
        if allowed is not None and instrument not in allowed:
            removed["outside_universe"] += 1
            continue
        stats = by_instrument.setdefault(
            instrument, {"input": 0, "kept": 0, "removed": {name: 0 for name in removed_names}}
        )
        stats["input"] += 1
        title = normalize_text(post.get("title"))
        content = normalize_text(post.get("content"))
        if title != str(post.get("title") or "") or content != str(post.get("content") or ""):
            normalized += 1
        if not title:
            removed["empty_title"] += 1
            stats["removed"]["empty_title"] += 1
            continue
        if _is_low_information(title, min_chars, tokens):
            removed["low_information"] += 1
            stats["removed"]["low_information"] += 1
            continue
        if _is_spam(title, content, spam_keywords):
            removed["spam"] += 1
            stats["removed"]["spam"] += 1
            continue
        author = str(post.get("author") or "未知").strip() or "未知"
        if author == "未知":
            missing_author += 1
        post.update({
            "title_normalized": title,
            "content_normalized": content,
            "author": author,
            "author_type": author_type(author),
            "engagement": _engagement(post),
            "_index": index,
        })
        candidates.append(post)

    # Exact duplicates come from overlapping list pages; near-duplicates are
    # compared inside one instrument so the same news can still inform both.
    exact_kept, duplicate_details, exact_removed = _exact_duplicates(candidates)
    removed["duplicate_exact"] = exact_removed
    for detail in duplicate_details:
        by_instrument[str(detail["instrument_id"])]["removed"]["duplicate_exact"] += detail["dropped_count"]
    per_instrument: dict[str, list[dict]] = defaultdict(list)
    for post in exact_kept:
        per_instrument[str(post.get("instrument_id"))].append(post)
    kept_rows: list[dict] = []
    for instrument, rows in per_instrument.items():
        kept, details, count = _near_duplicates(rows, threshold)
        kept_rows.extend(kept)
        duplicate_details.extend(details)
        removed["duplicate_near"] += count
        by_instrument[instrument]["removed"]["duplicate_near"] += count
    kept_rows.sort(key=lambda row: row["_index"])
    for row in kept_rows:
        row.pop("_index", None)
        by_instrument[str(row.get("instrument_id"))]["kept"] += 1

    authors = {}
    quality = {}
    for instrument in by_instrument:
        rows = [row for row in kept_rows if row.get("instrument_id") == instrument]
        stats = _author_stats(rows, alert_share)
        sources = len({str(row.get("source") or "") for row in rows})
        authors[instrument] = stats
        quality[instrument] = _quality(
            len(rows), by_instrument[instrument]["input"] - len(rows), stats, sources
        )
        by_instrument[instrument]["sources"] = sources

    duplicate_details.sort(key=lambda item: (-item["dropped_count"], item["type"]))
    notes = []
    if not posts:
        notes.append("当日归档为空")
    elif not kept_rows:
        notes.append("清洗后没有有效帖子")
    if len({str(row.get("source") or "") for row in kept_rows}) <= 1 and kept_rows:
        notes.append("单一来源，无法做来源交叉验证")
    if removed["duplicate_exact"] or removed["duplicate_near"]:
        notes.append(f"合并 {removed['duplicate_exact'] + removed['duplicate_near']} 条重复/近似重复帖子")
    if missing_author:
        notes.append(f"{missing_author} 条帖子缺少作者，按“未知”计")
    media_posts = sum(item["media_posts"] for item in authors.values())
    if media_posts:
        notes.append(f"{media_posts} 条来自疑似资讯/媒体号，已与个人观点分开统计")

    report = {
        "date": trade_date,
        "input_posts": len(posts),
        "kept_posts": len(kept_rows),
        "removed": removed,
        "removed_total": sum(removed.values()),
        "normalized_posts": normalized,
        "missing_author": missing_author,
        "by_instrument": by_instrument,
        "authors": authors,
        "quality": quality,
        "duplicate_groups": duplicate_details[:20],
        "duplicate_group_count": len(duplicate_details),
        "notes": notes,
    }
    return {"date": trade_date, "posts": kept_rows, "report": report}

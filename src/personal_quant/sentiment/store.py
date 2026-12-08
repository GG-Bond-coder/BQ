"""Local archive and daily-summary storage for sentiment data."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import date
import json
import os
from pathlib import Path
import time
import uuid

import pyarrow as pa
import pyarrow.parquet as pq

COLUMNS = (
    "source", "post_id", "instrument_id", "board", "title", "content", "author",
    "author_url", "published_at", "trade_date", "reads", "comments", "url",
    "post_type", "fetched_at", "content_hash",
)


def sentiment_root(root: Path) -> Path:
    return Path(root) / "local" / "sentiment"


def posts_file(root: Path, trade_date: str) -> Path:
    return sentiment_root(root) / "posts" / f"{trade_date}.parquet"


def daily_file(root: Path, trade_date: str) -> Path:
    return sentiment_root(root) / "daily" / f"{trade_date}.json"


def latest_file(root: Path) -> Path:
    return sentiment_root(root) / "latest.json"


def report_file(root: Path, trade_date: str) -> Path:
    return sentiment_root(root) / "reports" / f"{trade_date}.html"


def load_posts(root: Path, trade_date: str) -> list[dict]:
    path = posts_file(root, trade_date)
    if not path.exists():
        return []
    return pq.read_table(path).to_pylist()


def _key(post: dict) -> str:
    return str(post.get("source", "")) + "|" + str(
        post.get("post_id") or post.get("content_hash") or ""
    )


@contextmanager
def _locked(lock_path: Path, timeout: float = 30.0):
    """跨进程/线程的写锁，避免并发抓取合并同一 Parquet 时丢帖。"""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = lock_path.open("a+b")
    handle.seek(0, 2)
    if handle.tell() == 0:
        handle.write(b"0")
        handle.flush()
    deadline = time.monotonic() + timeout
    try:
        while True:
            try:
                handle.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"SENTIMENT_STORE_LOCK_TIMEOUT: {lock_path}")
                time.sleep(0.05)
        yield
    finally:
        try:
            handle.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        handle.close()


def write_posts(root: Path, trade_date: str, posts: list[dict]) -> tuple[Path, int]:
    path = posts_file(root, trade_date)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _locked(path.with_suffix(path.suffix + ".lock")):
        merged = {_key(post): post for post in load_posts(root, trade_date)}
        for post in posts:
            if post.get("trade_date") == trade_date:
                merged[_key(post)] = post
        rows = []
        for post in merged.values():
            row = {column: post.get(column) for column in COLUMNS}
            row["reads"] = int(row.get("reads") or 0)
            row["comments"] = int(row.get("comments") or 0)
            rows.append(row)
        if rows:
            temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
            pq.write_table(pa.Table.from_pylist(rows), temporary, compression="zstd")
            atomic_replace(temporary, path)
    return path, len(rows)


def group_by_date(posts: list[dict]) -> dict[str, list[dict]]:
    grouped = {}
    for post in posts:
        grouped.setdefault(str(post.get("trade_date")), []).append(post)
    return grouped


def atomic_replace(temporary: Path, target: Path, timeout: float = 5.0) -> None:
    """Windows 下并发替换同一目标可能短暂返回 PermissionError，重试而非失败。"""
    deadline = time.monotonic() + timeout
    while True:
        try:
            os.replace(temporary, target)
            return
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.02)


def _write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    atomic_replace(temporary, path)


def write_daily(root: Path, trade_date: str, daily: dict, report_relative: str) -> dict:
    daily = dict(daily)
    daily["report"] = report_relative
    _write_json(daily_file(root, trade_date), daily)
    _write_json(latest_file(root), daily)
    return daily


def read_daily(root: Path, trade_date: str) -> dict | None:
    path = daily_file(root, trade_date)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def read_latest(root: Path) -> dict:
    path = latest_file(root)
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def recent_history(root: Path, trade_date: str, instrument_id: str, days: int = 7) -> list[dict]:
    target = date.fromisoformat(trade_date)
    history = []
    for offset in range(days - 1, -1, -1):
        current = date.fromordinal(target.toordinal() - offset).isoformat()
        value = read_daily(root, current)
        if value:
            symbol = (value.get("symbols") or {}).get(instrument_id) or {}
            history.append({
                "date": current,
                "score": symbol.get("score", 0),
                "mentions": symbol.get("mentions", 0),
            })
    return history

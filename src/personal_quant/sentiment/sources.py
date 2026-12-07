"""Public forum sources and parsers for the sentiment indicator.

Only public list pages are requested. Detail pages that require login or a
captcha are intentionally not fetched. Other forums can be supplied through a
normalized CSV/JSON import, which keeps the pipeline usable without bypassing
site access controls.
"""
from __future__ import annotations

import csv
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from html.parser import HTMLParser
from pathlib import Path
import re
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

CST = timezone(timedelta(hours=8))
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36"
)


class SourceError(RuntimeError):
    """Raised when a public source cannot be fetched or parsed."""


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip()


def parse_count(value) -> int:
    text = str(value or "").replace(",", "").strip()
    match = re.search(r"([\d.]+)\s*(万|亿)?", text)
    if not match:
        return 0
    number = float(match.group(1))
    if match.group(2) == "万":
        number *= 10_000
    elif match.group(2) == "亿":
        number *= 100_000_000
    return int(number)


def _absolute_url(href: str, base_url: str) -> str:
    if not href:
        return ""
    if href.startswith("//"):
        return "https:" + href
    if href.startswith("http://") or href.startswith("https://"):
        return href
    if href.startswith("/"):
        return base_url.rstrip("/") + href
    return base_url.rstrip("/") + "/" + href


def _parse_update(value: str, reference: date) -> datetime | None:
    match = re.search(r"(\d{1,2})-(\d{1,2})\s+(\d{1,2}):(\d{2})", value or "")
    if not match:
        return None
    month, day, hour, minute = map(int, match.groups())
    year = reference.year
    try:
        result = datetime(year, month, day, hour, minute, tzinfo=CST)
    except ValueError:
        return None
    if result.date() > reference + timedelta(days=1):
        try:
            result = result.replace(year=year - 1)
        except ValueError:
            return None
    return result


class GubaListParser(HTMLParser):
    """Extract the server-rendered list rows without external HTML libraries."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows = []
        self.row = None
        self.fields = []
        self.anchor = None
        self.anchor_field = ""

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        classes = (values.get("class") or "").split()
        if tag == "tr" and "listitem" in classes:
            self.row = {"read": "", "reply": "", "title": "", "author": "",
                        "update": "", "href": "", "author_href": "",
                        "post_id": "", "post_type": ""}
            self.fields = []
        elif self.row is not None:
            if tag == "div":
                self.fields.append(classes[0] if classes else "")
            elif tag == "a":
                self.anchor = {
                    "href": values.get("href", ""),
                    "post_id": values.get("data-postid", ""),
                    "post_type": values.get("data-posttype", ""),
                    "text": "",
                }
                self.anchor_field = next((field for field in reversed(self.fields) if field), "")

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_data(self, data):
        if self.row is None:
            return
        if self.anchor is not None:
            self.anchor["text"] += data
        elif self.fields:
            field = self.fields[-1]
            if field in self.row:
                self.row[field] += data

    def handle_endtag(self, tag):
        if self.row is None:
            return
        if tag == "a" and self.anchor is not None:
            text = _clean(self.anchor["text"])
            if self.anchor_field == "title":
                self.row["title"] = text
                self.row["href"] = self.anchor["href"]
                self.row["post_id"] = self.anchor["post_id"]
                self.row["post_type"] = self.anchor["post_type"]
            elif self.anchor_field == "author":
                self.row["author"] = text
                self.row["author_href"] = self.anchor["href"]
            self.anchor = None
            self.anchor_field = ""
        elif tag == "div" and self.fields:
            self.fields.pop()
        elif tag == "tr":
            if self.row.get("title"):
                self.rows.append(self.row)
            self.row = None
            self.fields = []


def _content_hash(instrument_id: str, title: str, author: str, trade_date: str) -> str:
    value = "|".join((instrument_id, _clean(title), _clean(author), trade_date))
    return hashlib.sha1(value.encode("utf-8")).hexdigest()


def parse_list_html(html: str, instrument_id: str, board: str,
                    base_url: str, reference: date) -> list[dict]:
    parser = GubaListParser()
    parser.feed(html)
    fetched_at = datetime.now(CST).isoformat(timespec="seconds")
    posts = []
    for row in parser.rows:
        href = row.get("href", "")
        if not href:
            continue
        if f",{board}," not in href and "caifuhao.eastmoney.com" not in href:
            continue
        updated = _parse_update(row.get("update", ""), reference)
        if updated is None:
            continue
        title = row.get("title", "").strip()
        if not title:
            continue
        post_id = row.get("post_id", "") or hashlib.sha1(
            (instrument_id + title + href).encode("utf-8")
        ).hexdigest()[:20]
        trade_date = updated.date().isoformat()
        posts.append({
            "source": "eastmoney_guba",
            "post_id": post_id,
            "instrument_id": instrument_id,
            "board": board,
            "title": title,
            "content": "",
            "author": row.get("author", "").strip(),
            "author_url": _absolute_url(row.get("author_href", ""), base_url),
            "published_at": updated.isoformat(timespec="minutes"),
            "trade_date": trade_date,
            "reads": parse_count(row.get("read", "")),
            "comments": parse_count(row.get("reply", "")),
            "url": _absolute_url(href, base_url),
            "post_type": row.get("post_type", ""),
            "fetched_at": fetched_at,
            "content_hash": _content_hash(instrument_id, title, row.get("author", ""), trade_date),
        })
    return posts


def _http_get(url: str, timeout: int, user_agent: str) -> str:
    request = Request(url, headers={
        "User-Agent": user_agent,
        "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Accept-Encoding": "identity",
        "Referer": "https://guba.eastmoney.com/",
    })
    try:
        with urlopen(request, timeout=timeout) as response:
            raw = response.read()
            charset = response.headers.get_content_charset() or "utf-8"
            return raw.decode(charset, errors="replace")
    except (HTTPError, URLError, TimeoutError, OSError) as exc:
        raise SourceError(f"{url}: {exc}") from exc


def fetch_eastmoney(config: dict, root: Path, target_date: date,
                    allow_network: bool = False) -> dict:
    if not allow_network:
        raise SourceError("NETWORK_NOT_ENABLED: 舆情抓取需要显式 --allow-network")
    source = (config.get("sources") or {}).get("eastmoney_guba") or {}
    if not source.get("enabled", True):
        return {"posts": [], "errors": [], "raw_files": [], "fetched_pages": 0}
    base_url = str(source.get("base_url", "https://guba.eastmoney.com")).rstrip("/")
    pages = max(1, min(int(source.get("pages", 2)), 10))
    delay = max(0.0, float(source.get("delay_seconds", 1.5)))
    timeout = max(5, int(source.get("timeout_seconds", 20)))
    user_agent = str(source.get("user_agent", DEFAULT_USER_AGENT))
    lookback = max(0, int(source.get("lookback_days", config.get("analysis", {}).get("lookback_days", 0))))
    raw_dir = root / "local" / "sentiment" / "raw" / target_date.isoformat()
    raw_dir.mkdir(parents=True, exist_ok=True)
    instruments = (config.get("universe") or {}).get("instruments") or []
    all_posts, errors, raw_files = [], [], []
    fetched_pages = 0
    for instrument in instruments:
        board = str(instrument).split(".")[-1]
        for page in range(1, pages + 1):
            url = f"{base_url}/list,{board}.html" if page == 1 else f"{base_url}/list,{board}_{page}.html"
            try:
                html = _http_get(url, timeout, user_agent)
            except SourceError as exc:
                errors.append(str(exc))
                break
            raw_path = raw_dir / f"eastmoney_{board}_p{page}.html"
            raw_path.write_text(html, encoding="utf-8")
            raw_files.append(str(raw_path))
            fetched_pages += 1
            parsed = parse_list_html(html, str(instrument), board, base_url, target_date)
            window_start = target_date - timedelta(days=lookback)
            parsed = [
                post for post in parsed
                if window_start.isoformat() <= post["trade_date"] <= target_date.isoformat()
            ]
            all_posts.extend(parsed)
            if len(parsed) < 5 and page > 1:
                break
            if page < pages and delay:
                time.sleep(delay)
        if delay:
            time.sleep(delay)
    unique = {}
    for post in all_posts:
        unique[(post["source"], post["post_id"])] = post
    return {"posts": list(unique.values()), "errors": errors,
            "raw_files": raw_files, "fetched_pages": fetched_pages}


def _parse_datetime(value: str, fallback_date: date) -> datetime:
    text = _clean(value)
    if not text:
        return datetime.combine(fallback_date, datetime.min.time(), tzinfo=CST)
    text = text.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        for pattern in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M"):
            try:
                parsed = datetime.strptime(text, pattern)
                break
            except ValueError:
                parsed = None
        if parsed is None:
            parsed = datetime.combine(fallback_date, datetime.min.time())
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=CST)
    return parsed.astimezone(CST)


def load_import_file(path: Path, fallback_date: date) -> list[dict]:
    """Load normalized posts from CSV or JSON exported by another forum."""
    path = Path(path)
    if path.suffix.lower() == ".json":
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(raw, dict):
            raw = raw.get("posts", [])
    else:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            raw = list(csv.DictReader(handle))
    posts = []
    for row in raw:
        if not isinstance(row, dict):
            continue
        instrument = str(row.get("instrument_id") or row.get("symbol") or "").strip()
        title = _clean(str(row.get("title") or ""))
        if not instrument or not title:
            continue
        published = _parse_datetime(str(row.get("published_at") or ""), fallback_date)
        trade_date = str(row.get("trade_date") or published.date().isoformat())
        source = str(row.get("source") or "manual_import").strip()
        author = _clean(str(row.get("author") or ""))
        post_id = str(row.get("post_id") or "").strip() or hashlib.sha1(
            (instrument + title + author + trade_date).encode("utf-8")
        ).hexdigest()[:20]
        posts.append({
            "source": source,
            "post_id": post_id,
            "instrument_id": instrument,
            "board": instrument.split(".")[-1],
            "title": title,
            "content": _clean(str(row.get("content") or "")),
            "author": author,
            "author_url": str(row.get("author_url") or ""),
            "published_at": published.isoformat(timespec="minutes"),
            "trade_date": trade_date,
            "reads": parse_count(row.get("reads")),
            "comments": parse_count(row.get("comments")),
            "url": str(row.get("url") or ""),
            "post_type": str(row.get("post_type") or "import"),
            "fetched_at": datetime.now(CST).isoformat(timespec="seconds"),
            "content_hash": _content_hash(instrument, title, author, trade_date),
        })
    return posts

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
from html import unescape
from html.parser import HTMLParser
import json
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


def _strip_tags(value: str) -> str:
    return _clean(unescape(re.sub(r"<[^>]+>", " ", value or "")))


class SinaListParser(HTMLParser):
    """Extract the server-rendered 新浪股吧 table (click/reply/title/author/time)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows = []
        self.row = None
        self.cell = None
        self.anchor = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.row = {"cells": [], "links": []}
            self.cell = None
        elif self.row is not None and tag == "td":
            self.row["cells"].append("")
            self.row["links"].append([])
            self.cell = len(self.row["cells"]) - 1
        elif self.cell is not None and tag == "a":
            self.anchor = {"href": dict(attrs).get("href", ""), "text": ""}
        elif self.cell is not None and tag in {"br", "p"}:
            self.row["cells"][self.cell] += " "

    def handle_data(self, data):
        if self.cell is None:
            return
        self.row["cells"][self.cell] += data
        if self.anchor is not None:
            self.anchor["text"] += data

    def handle_endtag(self, tag):
        if tag == "a" and self.anchor is not None:
            if self.cell is not None and self.anchor["href"]:
                self.row["links"][self.cell].append(self.anchor["href"])
            self.anchor = None
        elif tag == "td":
            self.cell = None
        elif tag == "tr" and self.row is not None:
            if len(self.row["cells"]) >= 5:
                self.rows.append(self.row)
            self.row, self.cell = None, None


def _parse_sina_update(value: str, reference: date) -> datetime | None:
    text = _clean(value)
    if not text:
        return None
    time_match = re.search(r"(\d{1,2}):(\d{2})", text)
    hour, minute = (int(time_match.group(1)), int(time_match.group(2))) if time_match else (0, 0)
    for label, offset in (("今天", 0), ("昨天", -1), ("前天", -2)):
        if text.startswith(label):
            day = reference + timedelta(days=offset)
            try:
                return datetime(day.year, day.month, day.day, hour, minute, tzinfo=CST)
            except ValueError:
                return None
    match = re.search(r"(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})", text)
    if match:
        year, month, day = map(int, match.groups())
    else:
        match = re.search(r"(\d{1,2})月(\d{1,2})日", text)
        if not match:
            return None
        month, day = map(int, match.groups())
        year = reference.year
    try:
        result = datetime(year, month, day, hour, minute, tzinfo=CST)
    except ValueError:
        return None
    if result.date() > reference + timedelta(days=1):
        try:
            result = datetime(year - 1, month, day, hour, minute, tzinfo=CST)
        except ValueError:
            return None
    return result


def parse_sina_list_html(html: str, instrument_id: str, board: str,
                         base_url: str, reference: date) -> list[dict]:
    parser = SinaListParser()
    parser.feed(html)
    fetched_at = datetime.now(CST).isoformat(timespec="seconds")
    posts = []
    for row in parser.rows:
        cells, links = row["cells"], row["links"]
        href = next((link for link in links[2] if "tid=" in link or "thread" in link), "")
        if not href:
            continue
        updated = _parse_sina_update(cells[4], reference)
        title = _clean(cells[2])
        if updated is None or not title:
            continue
        tid = re.search(r"tid=(\d+)", href)
        post_id = "sina" + (tid.group(1) if tid else hashlib.sha1(
            (instrument_id + title + href).encode("utf-8")
        ).hexdigest()[:20])
        author = _clean(cells[3])
        trade_date = updated.date().isoformat()
        posts.append({
            "source": "sina_guba",
            "post_id": post_id,
            "instrument_id": instrument_id,
            "board": board,
            "title": title,
            "content": "",
            "author": author,
            "author_url": _absolute_url(next((link for link in links[3] if "/u/" in link), ""), base_url),
            "published_at": updated.isoformat(timespec="minutes"),
            "trade_date": trade_date,
            "reads": parse_count(cells[0]),
            "comments": parse_count(cells[1]),
            "url": _absolute_url(href, base_url),
            "post_type": "thread",
            "fetched_at": fetched_at,
            "content_hash": _content_hash(instrument_id, title, author, trade_date),
        })
    return posts


def parse_taoguba_list_html(html: str, instrument_id: str, board: str,
                            base_url: str, reference: date) -> list[dict]:
    """Parse 淘股吧个股讨论列表；页面为服务端渲染，不访问登录后内容。"""
    fetched_at = datetime.now(CST).isoformat(timespec="seconds")
    posts = []
    pattern = re.compile(r'<div id="forumRow_(\d+)"(.*?)(?=<div id="forumRow_|\Z)', re.S)
    for match in pattern.finditer(html or ""):
        chunk = match.group(2)
        stamp = re.search(r"(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2})", chunk)
        if not stamp:
            continue
        try:
            updated = datetime.fromisoformat(f"{stamp.group(1)}T{stamp.group(2)}").replace(tzinfo=CST)
        except ValueError:
            continue
        title_match = re.search(
            r'class="related-subject".*?<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', chunk, re.S
        )
        body_match = re.search(r'class="related-body".*?<span>(.*?)</span>', chunk, re.S)
        author_match = re.search(r'class="user-name[^"]*".*?<a[^>]*>(.*?)</a>', chunk, re.S)
        body = _strip_tags(body_match.group(1)) if body_match else ""
        title = _strip_tags(title_match.group(2)) if title_match else body[:60]
        if not title:
            continue
        href = unescape(title_match.group(1)) if title_match else ""
        author = _strip_tags(author_match.group(1)) if author_match else ""
        trade_date = updated.date().isoformat()
        posts.append({
            "source": "taoguba",
            "post_id": "tgb" + match.group(1),
            "instrument_id": instrument_id,
            "board": board,
            "title": title[:200],
            "content": body[:2000],
            "author": author,
            "author_url": "",
            "published_at": updated.isoformat(timespec="minutes"),
            "trade_date": trade_date,
            "reads": 0,
            "comments": 0,
            "url": href or f"{base_url.rstrip('/')}/quotes/{board}",
            "post_type": "topic",
            "fetched_at": fetched_at,
            "content_hash": _content_hash(instrument_id, title, author, trade_date),
        })
    return posts


def _content_hash(instrument_id: str, title: str, author: str, trade_date: str) -> str:
    value = "|".join((instrument_id, _clean(title), _clean(author), trade_date))
    return hashlib.sha1(value.encode("utf-8")).hexdigest()


def parse_list_html(html: str, instrument_id: str, board: str,
                    base_url: str, reference: date, names=()) -> list[dict]:
    parser = GubaListParser()
    parser.feed(html)
    fetched_at = datetime.now(CST).isoformat(timespec="seconds")
    posts = []
    for row in parser.rows:
        href = row.get("href", "")
        if not href:
            continue
        updated = _parse_update(row.get("update", ""), reference)
        if updated is None:
            continue
        title = row.get("title", "").strip()
        if not title:
            continue
        if f",{board}," not in href:
            if "caifuhao.eastmoney.com" not in href:
                continue
            # 财富号文章没有板块路径，必须由标题中的证券名/代码证明归属。
            if names and not any(str(name) and str(name) in title for name in names):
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


def _decode_html(raw: bytes, charset: str | None) -> str:
    candidates = [charset, "utf-8", "gb18030"]
    meta = re.search(rb'charset=["\']?([\w-]+)', raw[:4096], re.I)
    if meta:
        candidates.insert(1, meta.group(1).decode("ascii", "ignore"))
    for encoding in dict.fromkeys(item for item in candidates if item):
        try:
            return raw.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode("utf-8", errors="replace")


def _http_get(url: str, timeout: int, user_agent: str, referer: str = "") -> str:
    request = Request(url, headers={
        "User-Agent": user_agent,
        "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Accept-Encoding": "identity",
        "Referer": referer or url,
    })
    try:
        with urlopen(request, timeout=timeout) as response:
            raw = response.read()
            return _decode_html(raw, response.headers.get_content_charset())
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
            display_name = str((config.get("names") or {}).get(instrument) or "")
            parsed = parse_list_html(html, str(instrument), board, base_url, target_date,
                                     names=(display_name, board))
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


def _source_settings(config: dict, name: str) -> dict:
    return (config.get("sources") or {}).get(name) or {}


def _in_window(post: dict, target_date: date, lookback: int) -> bool:
    start = (target_date - timedelta(days=max(0, lookback))).isoformat()
    return start <= str(post.get("trade_date", "")) <= target_date.isoformat()


def fetch_sina(config: dict, root: Path, target_date: date,
               allow_network: bool = False) -> dict:
    if not allow_network:
        raise SourceError("NETWORK_NOT_ENABLED: 舆情抓取需要显式 --allow-network")
    source = _source_settings(config, "sina_guba")
    if not source.get("enabled", False):
        return {"posts": [], "errors": [], "raw_files": [], "fetched_pages": 0}
    base_url = str(source.get("base_url", "https://guba.sina.com.cn")).rstrip("/")
    pages = max(1, min(int(source.get("pages", 2)), 5))
    delay = max(0.0, float(source.get("delay_seconds", 1.5)))
    timeout = max(5, int(source.get("timeout_seconds", 20)))
    user_agent = str(source.get("user_agent", DEFAULT_USER_AGENT))
    lookback = max(0, int(source.get("lookback_days", 1)))
    raw_dir = root / "local" / "sentiment" / "raw" / target_date.isoformat()
    raw_dir.mkdir(parents=True, exist_ok=True)
    exchanges = {"XSHG": "sh", "XSHE": "sz"}
    posts, errors, raw_files, fetched_pages = [], [], [], 0
    for instrument in (config.get("universe") or {}).get("instruments") or []:
        exchange, _, board = str(instrument).partition(".")
        prefix = exchanges.get(exchange)
        if not prefix:
            errors.append(f"{instrument}: 新浪股吧仅支持沪深代码")
            continue
        name = f"{prefix}{board}"
        for page in range(1, pages + 1):
            url = f"{base_url}/?s=bar&name={name}" + (f"&page={page}" if page > 1 else "")
            try:
                html = _http_get(url, timeout, user_agent, referer=f"{base_url}/")
            except SourceError as exc:
                errors.append(str(exc))
                break
            raw_path = raw_dir / f"sina_{board}_p{page}.html"
            raw_path.write_text(html, encoding="utf-8")
            raw_files.append(str(raw_path))
            fetched_pages += 1
            parsed = [post for post in parse_sina_list_html(
                html, str(instrument), board, base_url, target_date
            ) if _in_window(post, target_date, lookback)]
            posts.extend(parsed)
            if len(parsed) < 5 and page > 1:
                break
            if page < pages and delay:
                time.sleep(delay)
        if delay:
            time.sleep(delay)
    unique = {(post["source"], post["post_id"]): post for post in posts}
    return {"posts": list(unique.values()), "errors": errors,
            "raw_files": raw_files, "fetched_pages": fetched_pages}


def fetch_taoguba(config: dict, root: Path, target_date: date,
                  allow_network: bool = False) -> dict:
    if not allow_network:
        raise SourceError("NETWORK_NOT_ENABLED: 舆情抓取需要显式 --allow-network")
    source = _source_settings(config, "taoguba")
    if not source.get("enabled", False):
        return {"posts": [], "errors": [], "raw_files": [], "fetched_pages": 0}
    base_url = str(source.get("base_url", "https://www.tgb.cn")).rstrip("/")
    delay = max(0.0, float(source.get("delay_seconds", 1.5)))
    timeout = max(5, int(source.get("timeout_seconds", 20)))
    user_agent = str(source.get("user_agent", DEFAULT_USER_AGENT))
    lookback = max(0, int(source.get("lookback_days", 1)))
    raw_dir = root / "local" / "sentiment" / "raw" / target_date.isoformat()
    raw_dir.mkdir(parents=True, exist_ok=True)
    posts, errors, raw_files, fetched_pages = [], [], [], 0
    for instrument in (config.get("universe") or {}).get("instruments") or []:
        board = str(instrument).split(".")[-1]
        url = f"{base_url}/quotes/{board}"
        try:
            html = _http_get(url, timeout, user_agent, referer=f"{base_url}/")
        except SourceError as exc:
            errors.append(str(exc))
            continue
        raw_path = raw_dir / f"taoguba_{board}_p1.html"
        raw_path.write_text(html, encoding="utf-8")
        raw_files.append(str(raw_path))
        fetched_pages += 1
        posts.extend([
            post for post in parse_taoguba_list_html(
                html, str(instrument), board, base_url, target_date
            ) if _in_window(post, target_date, lookback)
        ])
        if delay:
            time.sleep(delay)
    unique = {(post["source"], post["post_id"]): post for post in posts}
    return {"posts": list(unique.values()), "errors": errors,
            "raw_files": raw_files, "fetched_pages": fetched_pages}


def fetch_all(config: dict, root: Path, target_date: date,
              allow_network: bool = False) -> dict:
    """按配置顺序抓取所有启用的公开列表源；单源失败不阻断其他来源。"""
    if not allow_network:
        raise SourceError("NETWORK_NOT_ENABLED: 舆情抓取需要显式 --allow-network")
    fetchers = (("eastmoney_guba", fetch_eastmoney),
                ("sina_guba", fetch_sina),
                ("taoguba", fetch_taoguba))
    posts, errors, raw_files, pages, source_status = [], [], [], 0, {}
    for name, fetcher in fetchers:
        if not _source_settings(config, name).get("enabled", name == "eastmoney_guba"):
            source_status[name] = "disabled"
            continue
        try:
            result = fetcher(config, root, target_date, allow_network=True)
        except SourceError as exc:
            errors.append(f"{name}: {exc}")
            source_status[name] = "failed"
            continue
        posts.extend(result["posts"])
        errors.extend(result["errors"])
        raw_files.extend(result["raw_files"])
        pages += result["fetched_pages"]
        source_status[name] = "ok" if result["posts"] else (
            "failed" if result["errors"] else "empty"
        )
    unique = {(post["source"], post["post_id"]): post for post in posts}
    return {"posts": list(unique.values()), "errors": errors, "raw_files": raw_files,
            "fetched_pages": pages, "source_status": source_status}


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

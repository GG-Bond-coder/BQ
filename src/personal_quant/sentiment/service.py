"""Orchestration for fetch -> archive -> analyze -> report -> sync."""
from __future__ import annotations

from datetime import date, datetime, timedelta
import json
from pathlib import Path
import tomllib
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from personal_quant.sentiment.analysis import analyze_posts
from personal_quant.sentiment.cleaning import clean_posts
from personal_quant.sentiment.insights import build_insights, write_insights
from personal_quant.sentiment.report import write_report
from personal_quant.sentiment.sources import (
    CST, DEFAULT_USER_AGENT, SourceError, fetch_all, load_import_file,
)
from personal_quant.sentiment import store


def load_sentiment_config(path: Path | str) -> tuple[dict, Path]:
    config_path = Path(path)
    if not config_path.exists():
        raise ValueError(f"SENTIMENT_CONFIG_NOT_FOUND: {config_path}")
    try:
        config = tomllib.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"SENTIMENT_CONFIG_INVALID: {exc}") from exc
    instruments = (config.get("universe") or {}).get("instruments") or []
    if not instruments:
        raise ValueError("SENTIMENT_UNIVERSE_EMPTY: 请配置 universe.instruments")
    root = config_path.resolve().parent.parent if config_path.resolve().parent.name == "configs" else config_path.resolve().parent
    return config, root


def _group_and_store(root: Path, posts: list[dict]) -> dict:
    grouped = store.group_by_date(posts)
    counts = {}
    for trade_date, rows in grouped.items():
        if trade_date and trade_date != "None":
            _, count = store.write_posts(root, trade_date, rows)
            counts[trade_date] = count
    return counts


def run_fetch(config_path: Path | str, target_date: str, allow_network: bool = False) -> dict:
    config, root = load_sentiment_config(config_path)
    parsed_date = date.fromisoformat(target_date)
    result = fetch_all(config, root, parsed_date, allow_network=allow_network)
    counts = _group_and_store(root, result["posts"])
    return {
        "status": "ok" if result["posts"] else "empty",
        "date": target_date,
        "fetched_posts": len(result["posts"]),
        "stored_by_date": counts,
        "fetched_pages": result["fetched_pages"],
        "sources": result.get("source_status", {}),
        "errors": result["errors"],
        "raw_files": result["raw_files"],
    }


def run_import(config_path: Path | str, file_path: Path | str, target_date: str) -> dict:
    _, root = load_sentiment_config(config_path)
    posts = load_import_file(Path(file_path), date.fromisoformat(target_date))
    counts = _group_and_store(root, posts)
    return {"status": "ok", "date": target_date, "imported_posts": len(posts), "stored_by_date": counts}


def _daily_history(root: Path, target_date: str, daily: dict, days: int = 30) -> list[dict]:
    target = date.fromisoformat(target_date)
    rows = []
    for offset in range(days - 1, -1, -1):
        current = (target - timedelta(days=offset)).isoformat()
        value = daily if current == target_date else store.read_daily(root, current)
        if value:
            rows.append(value)
    return rows


def run_analyze(config_path: Path | str, target_date: str,
                errors: list[str] | None = None, fetch_info: dict | None = None) -> dict:
    config, root = load_sentiment_config(config_path)
    posts = store.load_posts(root, target_date)
    previous_date = (date.fromisoformat(target_date) - timedelta(days=1)).isoformat()
    previous = store.read_daily(root, previous_date)
    cleaning = clean_posts(posts, target_date, config)
    daily = analyze_posts(posts, target_date, config, previous=previous,
                          errors=errors, cleaning=cleaning)
    for instrument, symbol in (daily.get("symbols") or {}).items():
        history = [item for item in store.recent_history(root, target_date, instrument)
                   if item.get("date") != target_date]
        history.append({
            "date": target_date,
            "score": symbol.get("score", 0),
            "mentions": symbol.get("mentions", 0),
        })
        symbol["history"] = history[-7:]
    if fetch_info:
        daily["fetch"] = fetch_info
    insight = build_insights(
        cleaning, daily, config,
        history=_daily_history(root, target_date, daily),
    )
    paths = write_insights(root, insight)
    overall_quality = (insight.get("overview") or {}).get("quality") or {}
    daily["insights"] = {
        "report": paths["report"],
        "json": paths["json"],
        "grade": overall_quality.get("grade"),
        "quality": insight.get("quality") or {},
        "risk_count": len(insight.get("anomalies") or []),
    }
    report_relative = write_report(root, daily)
    store.write_daily(root, target_date, daily, report_relative)
    return daily


def run_insights(config_path: Path | str, target_date: str) -> dict:
    config, root = load_sentiment_config(config_path)
    run_analyze(config_path, target_date)
    path = root / "local" / "sentiment" / "insights" / f"{target_date}.json"
    if not path.exists():
        raise ValueError(f"INSIGHTS_NOT_FOUND: {path}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"INSIGHTS_INVALID: {exc}") from exc


def run_daily(config_path: Path | str, target_date: str, allow_network: bool = False) -> dict:
    errors, fetch_info, backfilled = [], None, []
    if allow_network:
        fetch = run_fetch(config_path, target_date, allow_network=True)
        errors = fetch.get("errors") or []
        for stored_date in (fetch.get("stored_by_date") or {}):
            if stored_date == target_date:
                continue
            try:
                run_analyze(config_path, stored_date)
                backfilled.append(stored_date)
            except (ValueError, OSError, RuntimeError) as exc:
                errors.append(f"{stored_date} backfill: {exc}")
        fetch_info = {
            "fetched_posts": fetch.get("fetched_posts", 0),
            "fetched_pages": fetch.get("fetched_pages", 0),
            "stored_by_date": fetch.get("stored_by_date", {}),
            "backfilled": sorted(backfilled),
        }
    return run_analyze(config_path, target_date, errors=errors, fetch_info=fetch_info)


def run_status(config_path: Path | str) -> dict:
    config, root = load_sentiment_config(config_path)
    latest = store.read_latest(root)
    if not latest:
        return {
            "status": "empty",
            "date": None,
            "report": None,
            "symbols": [],
            "message": "尚未生成舆情日报；先运行 sentiment daily --allow-network",
        }
    return {
        "status": latest.get("status", "ready"),
        "date": latest.get("date"),
        "generated_at": latest.get("generated_at"),
        "report": latest.get("report"),
        "insights": latest.get("insights"),
        "quality": latest.get("quality"),
        "overall": latest.get("overall", {}),
        "symbols": list((latest.get("symbols") or {}).keys()),
        "post_count": latest.get("post_count", 0),
    }


def _download(url: str, timeout: int = 25) -> bytes:
    request = Request(url, headers={
        "User-Agent": DEFAULT_USER_AGENT,
        "Accept": "application/json,text/html;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9",
    })
    try:
        with urlopen(request, timeout=timeout) as response:
            return response.read()
    except (HTTPError, URLError, TimeoutError, OSError) as exc:
        raise SourceError(f"{url}: {exc}") from exc


def run_sync(config_path: Path | str, base_url: str, allow_network: bool = False,
             force: bool = False) -> dict:
    if not allow_network:
        raise SourceError("NETWORK_NOT_ENABLED: 同步云端舆情需要显式 --allow-network")
    config, root = load_sentiment_config(config_path)
    configured = str((config.get("cloud") or {}).get("base_url") or "").strip()
    base = (base_url or configured).rstrip("/")
    if not base.startswith(("http://", "https://")):
        raise ValueError("CLOUD_URL_REQUIRED: 请提供 --base-url 或配置 cloud.base_url")
    latest_raw = _download(f"{base}/latest.json")
    try:
        latest = json.loads(latest_raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError(f"CLOUD_LATEST_INVALID: {exc}") from exc
    cloud_date = str(latest.get("date") or "")
    if not cloud_date or not isinstance(latest.get("symbols"), dict):
        raise ValueError("CLOUD_LATEST_INVALID: latest.json 缺少 date 或 symbols")
    local = store.read_latest(root)
    if local.get("date") and not force and local["date"] > cloud_date:
        raise ValueError(f"CLOUD_DATA_OLDER: 本地 {local['date']} 比云端 {cloud_date} 更新；如需覆盖请加 --force")
    latest["synced_at"] = datetime.now(CST).isoformat(timespec="seconds")
    latest["sync_url"] = base
    reports = root / "local" / "sentiment" / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    report_candidates = [f"{base}/reports/{cloud_date}.html", f"{base}/index.html"]
    report_error = None
    for url in report_candidates:
        try:
            content = _download(url)
        except SourceError as exc:
            report_error = str(exc)
            continue
        target = reports / f"{cloud_date}.html"
        target.write_bytes(content)
        (reports / "latest.html").write_bytes(content)
        report_error = None
        break
    insight_error = None
    insight = latest.get("insights") or {}
    if insight.get("report"):
        name = Path(str(insight["report"])).name
        downloaded = None
        for url in (f"{base}/reports/{name}", f"{base}/reports/insights-latest.html"):
            try:
                downloaded = _download(url)
                break
            except SourceError as exc:
                insight_error = str(exc)
        if downloaded is not None:
            target = reports / name
            target.write_bytes(downloaded)
            (reports / "insights-latest.html").write_bytes(downloaded)
            latest["insights"]["report"] = str(target.relative_to(root)).replace("\\", "/")
            insight_error = None
    if insight.get("json"):
        name = Path(str(insight["json"])).name
        try:
            target = root / "local" / "sentiment" / "insights" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(_download(f"{base}/insights/{name}"))
            latest["insights"]["json"] = str(target.relative_to(root)).replace("\\", "/")
        except SourceError as exc:
            insight_error = insight_error or str(exc)
    store._write_json(root / "local" / "sentiment" / "cloud" / f"latest_{cloud_date}.json", latest)
    store._write_json(store.latest_file(root), latest)
    return {
        "status": "ok",
        "date": cloud_date,
        "synced_at": latest["synced_at"],
        "report": latest.get("report"),
        "report_error": report_error,
        "insights": latest.get("insights"),
        "insight_error": insight_error,
        "symbols": list(latest.get("symbols") or {}),
    }

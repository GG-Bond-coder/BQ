from datetime import date
import json
from pathlib import Path

import pytest

from personal_quant.sentiment.analysis import analyze_posts
from personal_quant.sentiment.lexicon import analyze_text
from personal_quant.sentiment.report import render_report
from personal_quant.sentiment.service import (
    run_analyze, run_daily, run_fetch, run_import, run_status, run_sync,
)
from personal_quant.sentiment.sources import (
    SourceError, fetch_all, parse_list_html, parse_sina_list_html, parse_taoguba_list_html,
)
from personal_quant.sentiment import store


GUBA_HTML = """
<html><body><table>
<tr class="listitem">
  <td><div class="read">1,234</div></td>
  <td><div class="reply">12</div></td>
  <td><div class="title"><a data-postid="p1" data-posttype="0" href="/news,600000,111.html">公司利好，业绩超预期</a></div></td>
  <td><div class="author"><a href="//i.eastmoney.com/1">张三</a></div></td>
  <td><div class="update">12-07 09:30</div></td>
</tr>
<tr class="listitem">
  <td><div class="read">88</div></td>
  <td><div class="reply">3</div></td>
  <td><div class="title"><a data-postid="p2" data-posttype="1" href="/news,601166,222.html">上海银行资讯</a></div></td>
  <td><div class="author"><a href="//i.eastmoney.com/2">李四</a></div></td>
  <td><div class="update">12-07 10:00</div></td>
</tr>
<tr class="listitem">
  <td><div class="read">66</div></td>
  <td><div class="reply">1</div></td>
  <td><div class="title"><a data-postid="p3" data-posttype="20" href="//caifuhao.eastmoney.com/news/333">浦发今天怎么走</a></div></td>
  <td><div class="author"><a href="//i.eastmoney.com/3">王五</a></div></td>
  <td><div class="update">12-07 11:00</div></td>
</tr>
</table></body></html>
"""


def _post(instrument, title, score_source="", reads=10, comments=1, author="用户", trade_date="2026-12-07", content=""):
    return {
        "source": "eastmoney_guba", "post_id": title[:12] + instrument,
        "instrument_id": instrument, "board": instrument.split(".")[-1],
        "title": title, "content": content, "author": author,
        "author_url": "", "published_at": f"{trade_date}T10:00+08:00",
        "trade_date": trade_date, "reads": reads, "comments": comments,
        "url": "https://guba.eastmoney.com/news,600000,1.html", "post_type": "0",
        "fetched_at": f"{trade_date}T12:00+08:00", "content_hash": title + instrument,
    }


def _config(tmp_path: Path, instruments=("XSHG.600000", "XSHG.510030")):
    config_dir = tmp_path / "configs"
    config_dir.mkdir()
    config_path = config_dir / "sentiment.toml"
    quoted = ", ".join(f'"{item}"' for item in instruments)
    config_path.write_text(
        "[universe]\n"
        f"instruments = [{quoted}]\n"
        "[names]\n"
        '"XSHG.600000" = "浦发银行"\n'
        '"XSHG.510030" = "价值ETF"\n'
        "[analysis]\n"
        "min_posts = 2\n"
        "confidence_posts = 5\n"
        "spam_keywords = [\"加微信\", \"荐股\"]\n",
        encoding="utf-8",
    )
    return config_path


SINA_HTML = """
<html><body><table>
<tr class="tit_tr"><th>点击</th><th>回复</th><th>标题</th><th>作者</th><th>发表时间</th></tr>
<tr><td><span class="red">1.2万</span></td><td><span>12</span></td>
<td><a href="/?s=thread&tid=949566&bid=977" class="linkblack f14">利好，主升浪</a></td>
<td><div class="author"><a href="/u/6195761309">张三</a></div></td><td>今天 09:30</td></tr>
<tr class="tr2"><td><span>88</span></td><td><span>3</span></td>
<td><a href="/?s=thread&tid=949563&bid=977" class="linkblack f14">利空，跌停</a></td>
<td><div class="author"><a href="/u/3031084391">李四</a></div></td><td>12月07日 10:05</td></tr>
</table></body></html>
"""

TAOGUBA_HTML = """
<html><body><div id="stockContent">
<div id="forumRow_8967765" class="stockNews 8349656">
  <div class="user-name left vertical"><a href="https://www.tgb.cn/blog/10495565">zjj50000</a></div>
  <div class="related-sources">2026-12-07 16:54  发布主帖</div>
  <div class="related-subject"><a href="https://www.tgb.cn/a/2wvl1K1nffE#T浦发银行">收盘复盘总结</a></div>
  <div class="related-body"><span>银行板块走强，<font color='#4793F1'>浦发银行</font>放量上涨。</span></div>
</div>
<div id="forumRow_8967766" class="stockNews">
  <div class="user-name left vertical"><a href="https://www.tgb.cn/blog/1">甲</a></div>
  <div class="related-sources">2026-12-06 09:10  跟帖回复</div>
  <div class="related-subject"><a href="https://www.tgb.cn/a/x">缩量调整</a></div>
  <div class="related-body"><span>继续观察，不追高。</span></div>
</div>
</div></body></html>
"""


def test_parse_sina_and_taoguba_list():
    sina = parse_sina_list_html(SINA_HTML, "XSHG.600000", "600000",
                                "https://guba.sina.com.cn", date(2026, 12, 8))
    assert len(sina) == 2
    assert sina[0]["title"] == "利好，主升浪"
    assert sina[0]["reads"] == 12000 and sina[0]["comments"] == 12
    assert sina[0]["trade_date"] == "2026-12-08"
    assert sina[1]["trade_date"] == "2026-12-07"
    assert sina[0]["url"].endswith("tid=949566&bid=977")
    taoguba = parse_taoguba_list_html(TAOGUBA_HTML, "XSHG.600000", "600000",
                                      "https://www.tgb.cn", date(2026, 12, 7))
    assert len(taoguba) == 2
    assert taoguba[0]["title"] == "收盘复盘总结"
    assert "放量上涨" in taoguba[0]["content"]
    assert taoguba[0]["author"] == "zjj50000"
    assert taoguba[0]["published_at"].startswith("2026-12-07T16:54")
    assert taoguba[1]["trade_date"] == "2026-12-06"


def test_fetch_all_collects_sources_and_isolates_failures(tmp_path, monkeypatch):
    config = {
        "universe": {"instruments": ["XSHG.600000"]},
        "sources": {
            "eastmoney_guba": {"enabled": True, "pages": 1, "delay_seconds": 0,
                               "lookback_days": 1},
            "sina_guba": {"enabled": True, "pages": 1, "delay_seconds": 0},
            "taoguba": {"enabled": True, "pages": 1, "delay_seconds": 0},
        },
    }

    def fake(url, timeout, user_agent, referer=""):
        if "eastmoney" in url:
            return GUBA_HTML
        if "sina" in url:
            return SINA_HTML
        if "tgb" in url:
            return TAOGUBA_HTML
        raise SourceError("unexpected host")

    monkeypatch.setattr("personal_quant.sentiment.sources._http_get", fake)
    result = fetch_all(config, tmp_path, date(2026, 12, 8), allow_network=True)
    assert result["source_status"] == {"eastmoney_guba": "ok", "sina_guba": "ok", "taoguba": "ok"}
    assert {post["source"] for post in result["posts"]} == {"eastmoney_guba", "sina_guba", "taoguba"}
    assert result["fetched_pages"] == 3 and result["errors"] == []

    def partially_broken(url, timeout, user_agent, referer=""):
        if "sina" in url:
            raise SourceError("sina timeout")
        return fake(url, timeout, user_agent, referer)

    monkeypatch.setattr("personal_quant.sentiment.sources._http_get", partially_broken)
    result = fetch_all(config, tmp_path, date(2026, 12, 8), allow_network=True)
    assert result["source_status"]["sina_guba"] == "failed"
    assert result["source_status"]["eastmoney_guba"] == "ok"
    assert any("sina timeout" in error for error in result["errors"])
    assert result["posts"]


def test_lexicon_positive_negative_and_negation():
    assert analyze_text("公司利好，业绩超预期，明天涨停")["score"] > .5
    assert analyze_text("垃圾，天天跌停，割肉了")["score"] < -.5
    assert analyze_text("不是利好，别被骗了")["score"] < 0
    assert analyze_text("不涨反跌，风险很大")["score"] < 0
    assert analyze_text("加微信进群荐股，稳赚")["spam"] is True


def test_parse_eastmoney_list_filters_cross_board():
    posts = parse_list_html(GUBA_HTML, "XSHG.600000", "600000",
                            "https://guba.eastmoney.com", date(2026, 12, 7))
    assert len(posts) == 2
    assert posts[0]["title"] == "公司利好，业绩超预期"
    assert posts[0]["reads"] == 1234
    assert posts[0]["comments"] == 12
    strict = parse_list_html(GUBA_HTML, "XSHG.600000", "600000",
                             "https://guba.eastmoney.com", date(2026, 12, 7),
                             names=("浦发银行", "600000"))
    assert [post["title"] for post in strict] == ["公司利好，业绩超预期"]
    assert posts[0]["author"] == "张三"
    assert posts[0]["published_at"].startswith("2026-12-07T09:30")
    assert posts[1]["url"].startswith("https://caifuhao.eastmoney.com/")


def test_aggregate_spam_duplicates_and_overall():
    posts = [
        _post("XSHG.600000", "公司利好，涨停", reads=100, comments=10, author="甲"),
        _post("XSHG.600000", "公司利好，涨停", reads=100, comments=10, author="乙"),
        _post("XSHG.600000", "垃圾，天天跌停", reads=80, comments=8, author="丙"),
        _post("XSHG.600000", "加微信进群荐股", reads=999, comments=99, author="广告"),
        _post("XSHG.600000", "业绩预增，主升浪", reads=20, comments=1, author="丁"),
    ]
    daily = analyze_posts(posts, "2026-12-07", {
        "universe": {"instruments": ["XSHG.600000", "XSHG.510030"]},
        "names": {"XSHG.600000": "浦发银行"},
        "analysis": {"min_posts": 2, "confidence_posts": 10, "spam_keywords": ["加微信", "荐股"]},
    })
    symbol = daily["symbols"]["XSHG.600000"]
    assert symbol["mentions"] == 3
    assert symbol["spam_filtered"] == 1
    assert symbol["bullish"] == 2
    assert symbol["bearish"] == 1
    assert symbol["score"] > 0
    assert symbol["top_posts"]
    assert daily["symbols"]["XSHG.510030"]["status"] == "no_data"
    assert daily["overall"]["mentions"] == 3
    assert daily["spam_filtered"] == 1


def test_store_analyze_report_and_import(tmp_path):
    config_path = _config(tmp_path)
    posts = [
        _post("XSHG.600000", "利好，涨停", reads=100, comments=3, author="甲"),
        _post("XSHG.600000", "利空，跌停", reads=60, comments=2, author="乙"),
        _post("XSHG.600000", "看多，主升浪", reads=30, comments=1, author="丙"),
    ]
    path, count = store.write_posts(tmp_path, "2026-12-07", posts)
    assert path.exists() and count == 3
    assert len(store.load_posts(tmp_path, "2026-12-07")) == 3
    daily = run_analyze(config_path, "2026-12-07")
    assert daily["status"] == "ready"
    assert (tmp_path / "local/sentiment/latest.json").exists()
    assert (tmp_path / "local/sentiment/reports/2026-12-07.html").exists()
    latest = store.read_latest(tmp_path)
    assert latest["symbols"]["XSHG.600000"]["mentions"] == 3
    assert latest["symbols"]["XSHG.600000"]["history"][-1]["date"] == "2026-12-07"
    html = (tmp_path / "local/sentiment/reports/2026-12-07.html").read_text(encoding="utf-8")
    assert "BILLIONAIRE QUANT" in html
    assert "浦发银行" in html
    assert run_status(config_path)["date"] == "2026-12-07"

    csv_path = tmp_path / "manual.csv"
    csv_path.write_text(
        "instrument_id,published_at,title,author,reads,comments,source\n"
        "XSHG.600000,2026-12-08 09:30,手工导入利好,小王,12,2,雪球\n",
        encoding="utf-8-sig",
    )
    imported = run_import(config_path, csv_path, "2026-12-08")
    assert imported["imported_posts"] == 1
    assert store.load_posts(tmp_path, "2026-12-08")[0]["source"] == "雪球"


def test_offline_daily_uses_stored_posts_and_network_is_explicit(tmp_path):
    config_path = _config(tmp_path)
    store.write_posts(tmp_path, "2026-12-07", [
        _post("XSHG.600000", "利好，涨停", reads=50, comments=2),
    ])
    daily = run_daily(config_path, "2026-12-07", allow_network=False)
    assert daily["status"] == "ready"
    with pytest.raises(SourceError, match="NETWORK_NOT_ENABLED"):
        run_fetch(config_path, "2026-12-07", allow_network=False)


def test_sync_downloads_latest_and_report(tmp_path, monkeypatch):
    config_path = _config(tmp_path)
    config_path.write_text(
        config_path.read_text(encoding="utf-8")
        + '\n[cloud]\nbase_url = "https://cloud.test/sentiment"\n',
        encoding="utf-8",
    )
    latest = {
        "date": "2026-12-09",
        "symbols": {"XSHG.600000": {"score": .2}},
        "report": "local/sentiment/reports/2026-12-09.html",
        "insights": {
            "report": "local/sentiment/reports/insights-2026-12-09.html",
            "json": "local/sentiment/insights/2026-12-09.json",
        },
    }

    def fake_download(url, timeout=25):
        if url.endswith("/latest.json"):
            return json.dumps(latest).encode("utf-8")
        if url.endswith("/reports/2026-12-09.html"):
            return b"<html>cloud report</html>"
        if url.endswith("/reports/insights-2026-12-09.html"):
            return b"<html>cloud insights</html>"
        if url.endswith("/insights/2026-12-09.json"):
            return b'{"date": "2026-12-09"}'
        raise AssertionError(url)

    monkeypatch.setattr("personal_quant.sentiment.service._download", fake_download)
    result = run_sync(config_path, "", allow_network=True)
    assert result["date"] == "2026-12-09"
    assert (tmp_path / "local/sentiment/reports/2026-12-09.html").read_text(encoding="utf-8") == "<html>cloud report</html>"
    assert (tmp_path / "local/sentiment/reports/insights-2026-12-09.html").read_text(encoding="utf-8") == "<html>cloud insights</html>"
    assert (tmp_path / "local/sentiment/insights/2026-12-09.json").exists()
    assert result["insight_error"] is None
    assert store.read_latest(tmp_path)["date"] == "2026-12-09"

    older = dict(latest, date="2026-12-08")
    monkeypatch.setattr(
        "personal_quant.sentiment.service._download",
        lambda url, timeout=25: json.dumps(older).encode("utf-8") if url.endswith("latest.json") else b"<html/>",
    )
    with pytest.raises(ValueError, match="CLOUD_DATA_OLDER"):
        run_sync(config_path, "", allow_network=True)


def test_report_renders_empty_state():
    daily = {
        "date": "2026-12-07", "generated_at": "2026-12-07T18:30:00+08:00",
        "status": "empty", "sources": [], "warnings": ["XSHG.600000: 当日暂无可分析帖子"],
        "overall": {"score": 0, "label": "中性", "mentions": 0, "bullish": 0, "bearish": 0, "heat": 0},
        "symbols": {"XSHG.600000": {
            "instrument_id": "XSHG.600000", "board": "600000", "name": "浦发银行",
            "score": 0, "label": "中性", "mentions": 0, "unique_authors": 0,
            "reads": 0, "comments": 0, "heat": 0, "confidence": "低",
            "spam_filtered": 0, "top_posts": [], "history": [],
        }},
    }
    html = render_report(daily)
    assert "BILLIONAIRE QUANT" in html
    assert "当日没有可分析帖子" in html
    assert "仅作研究参考" in html

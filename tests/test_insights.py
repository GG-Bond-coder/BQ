"""清洗、数据质量与深度分析回归。"""
from __future__ import annotations

import json
import math
import time
from pathlib import Path

from personal_quant.sentiment.analysis import analyze_posts
from personal_quant.sentiment.cleaning import clean_posts, normalize_text
from personal_quant.sentiment.insights import build_insights, render_insights, write_insights
from personal_quant.sentiment.service import run_analyze, run_insights
from personal_quant.sentiment import store


CONFIG = {
    "universe": {"instruments": ["XSHG.600000"]},
    "names": {"XSHG.600000": "浦发银行"},
    "analysis": {
        "min_posts": 2, "confidence_posts": 5,
        "spam_keywords": ["加微信", "荐股"],
    },
}


def _post(title, author="用户", reads=10, comments=0, source="eastmoney_guba",
          trade_date="2026-12-07", content="", post_id=None, hour=10):
    return {
        "source": source, "post_id": post_id or f"{title[:8]}-{author}",
        "instrument_id": "XSHG.600000", "board": "600000",
        "title": title, "content": content, "author": author,
        "author_url": "", "published_at": f"{trade_date}T{hour:02d}:00+08:00",
        "trade_date": trade_date, "reads": reads, "comments": comments,
        "url": "", "post_type": "0", "fetched_at": f"{trade_date}T12:00+08:00",
        "content_hash": title + author,
    }


def test_normalize_text_and_low_information_filter():
    assert normalize_text("<b>浦发银行</b>　ＡＢＣ\u200b") == "浦发银行 ABC"
    posts = [
        _post("$浦发银行(SH600000)$"),
        _post("？？？"),
        _post("哈哈哈哈"),
        _post("利好，涨停", author="甲"),
    ]
    result = clean_posts(posts, "2026-12-07", CONFIG)
    assert [row["title_normalized"] for row in result["posts"]] == ["利好,涨停"]
    assert result["report"]["removed"]["low_information"] == 3
    assert result["report"]["kept_posts"] == 1


def test_exact_and_near_duplicates_keep_highest_engagement():
    exact = clean_posts([
        _post("公司利好，涨停", author="甲", reads=10, post_id="p1"),
        _post("公司利好，涨停", author="乙", reads=99, post_id="p2"),
    ], "2026-12-07", CONFIG)
    assert exact["report"]["kept_posts"] == 1
    assert exact["report"]["removed"]["duplicate_exact"] == 1
    assert exact["posts"][0]["post_id"] == "p2"

    near = clean_posts([
        _post("浦发银行：关于变更会计师事务所的公告", author="资讯", reads=10, post_id="n1"),
        _post("浦发银行:上海浦东发展银行股份有限公司关于变更会计师事务所的公告",
              author="资讯", reads=100, post_id="n2"),
        _post("今天涨停了", author="丙", reads=50, post_id="n3"),
    ], "2026-12-07", CONFIG)
    assert near["report"]["kept_posts"] == 2
    assert near["report"]["removed"]["duplicate_near"] == 1
    assert near["report"]["duplicate_groups"][0]["kept_post_id"] == "n2"
    assert near["report"]["duplicate_groups"][0]["similarity"] >= .85


def test_author_concentration_and_quality_grade():
    posts = [
        _post(f"浦发银行今天又跌了{i}", author="刷屏王", reads=20)
        for i in range(10)
    ] + [
        _post("银行板块走强", author="甲", reads=30),
        _post("垃圾，天天跌停", author="乙", reads=25),
    ]
    report = clean_posts(posts, "2026-12-07", CONFIG)["report"]
    stats = report["authors"]["XSHG.600000"]
    assert stats["top_author"] == "刷屏王"
    assert stats["top_share"] == round(10 / 12, 4)
    assert stats["alert"] is True
    assert stats["effective_authors"] < 2.5
    assert report["quality"]["XSHG.600000"]["grade"] in {"C", "D"}


def test_insights_payload_is_finite_and_html_renders():
    posts = [
        _post("公司利好，业绩超预期，涨停", author="甲", reads=500, comments=20),
        _post("垃圾，天天跌停，割肉了", author="乙", reads=300, comments=12),
        _post("银行板块走强，继续看多", author="丙", reads=120, comments=3),
        _post("缩量调整，继续观察", author="丁", reads=80),
        _post("浦发银行今天又跌了", author="戊", reads=60),
        _post("年报分红值得期待", author="己", reads=50),
        _post("大盘一反弹，浦发怕死了", author="庚", reads=40),
        _post("维持中性判断", author="辛", reads=30),
    ]
    cleaning = clean_posts(posts, "2026-12-07", CONFIG)
    daily = analyze_posts(posts, "2026-12-07", CONFIG, cleaning=cleaning)
    history = [{
        "date": "2026-12-06",
        "overall": {"score": .1, "mentions": 2, "heat": 20},
        "symbols": {"XSHG.600000": {"score": .1, "mentions": 2}},
    }]
    insight = build_insights(cleaning, daily, CONFIG, history=history)
    payload = json.dumps(insight, ensure_ascii=False)
    assert "NaN" not in payload and "Infinity" not in payload
    assert insight["overview"]["mentions"] == 8
    assert insight["overview"]["quality"]["by_instrument"]["XSHG.600000"] in {"B", "C", "D"}
    assert insight["keywords"]["positive"] and insight["keywords"]["negative"]
    assert len(insight["trend"]["days"]) == 2
    assert insight["archive"]["days"] == 2
    assert insight["archive"]["input_posts"] == 8
    assert insight["archive"]["kept_posts"] == 8
    assert any(item["code"] == "mention_spike" for item in insight["anomalies"])
    html = render_insights(insight)
    for section in ("清洗漏斗", "归档清洗汇总", "数据质量", "作者集中度", "来源分布与分歧", "异常与风险"):
        assert section in html
    assert "NaN" not in html


def test_run_analyze_writes_insights_files(tmp_path: Path):
    config_dir = tmp_path / "configs"
    config_dir.mkdir()
    config_path = config_dir / "sentiment.toml"
    config_path.write_text(
        '[universe]\ninstruments = ["XSHG.600000"]\n'
        '[names]\n"XSHG.600000" = "浦发银行"\n'
        '[analysis]\nmin_posts = 2\nconfidence_posts = 5\n'
        'spam_keywords = ["加微信"]\n',
        encoding="utf-8",
    )
    store.write_posts(tmp_path, "2026-12-07", [
        _post("利好，涨停", author="甲", reads=100),
        _post("利空，跌停", author="乙", reads=80),
        _post("加微信进群荐股", author="广告", reads=999),
    ])
    daily = run_analyze(config_path, "2026-12-07")
    assert daily["insights"]["report"].endswith("insights-2026-12-07.html")
    assert (tmp_path / daily["insights"]["report"]).exists()
    assert (tmp_path / daily["insights"]["json"]).exists()
    assert (tmp_path / "local/sentiment/reports/insights-latest.html").exists()
    latest = store.read_latest(tmp_path)
    assert latest["insights"]["grade"] in {"B", "C", "D"}
    payload = run_insights(config_path, "2026-12-07")
    assert payload["date"] == "2026-12-07"
    assert payload["cleaning"]["kept_posts"] == 2


def test_insights_large_volume_stays_bounded():
    posts = []
    for index in range(3000):
        posts.append(_post(
            f"利好 涨停 {index}", author=f"u{index % 97}", reads=index,
            comments=index % 7, post_id=f"p{index}",
        ))
    started = time.monotonic()
    cleaning = clean_posts(posts, "2026-12-07", CONFIG)
    daily = analyze_posts(posts, "2026-12-07", CONFIG, cleaning=cleaning)
    insight = build_insights(cleaning, daily, CONFIG)
    html = render_insights(insight)
    elapsed = time.monotonic() - started
    assert insight["overview"]["mentions"] == 3000
    assert len(html) < 2_000_000
    assert elapsed < 30
    for value in (insight["overview"], insight["keywords"]):
        json.dumps(value, ensure_ascii=False)
        for item in value.values() if isinstance(value, dict) else []:
            if isinstance(item, float):
                assert math.isfinite(item)

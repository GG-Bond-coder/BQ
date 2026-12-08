"""压力与并发回归：解析器、存储、聚合、指标和回测的边界条件。"""
from __future__ import annotations

import copy
import json
import math
import os
import random
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import pytest

from personal_quant.backtest.engine import run_backtest
from personal_quant.config import load_config
from personal_quant.research.metrics import build_analysis, metrics
from personal_quant.sentiment.analysis import analyze_posts
from personal_quant.sentiment.report import render_report
from personal_quant.sentiment.sources import (
    parse_list_html, parse_sina_list_html, parse_taoguba_list_html,
)
from personal_quant.sentiment import store

ROOT = Path(__file__).resolve().parents[1]


def _post(index: int, instrument="XSHG.600000", trade_date="2026-12-07"):
    return {
        "source": "stress", "post_id": f"p{index}", "instrument_id": instrument,
        "board": instrument.split(".")[-1], "title": f"利好 涨停 {index}",
        "content": "业绩超预期，主升浪", "author": f"u{index % 97}",
        "author_url": "", "published_at": f"{trade_date}T10:00+08:00",
        "trade_date": trade_date, "reads": index, "comments": index % 7,
        "url": "", "post_type": "0", "fetched_at": f"{trade_date}T12:00+08:00",
        "content_hash": str(index),
    }


def test_concurrent_writes_do_not_lose_posts(tmp_path):
    def write(worker):
        store.write_posts(tmp_path, "2026-12-07", [
            _post(worker * 100 + index) for index in range(15)
        ])

    with ThreadPoolExecutor(max_workers=12) as pool:
        list(pool.map(write, range(12)))
    loaded = store.load_posts(tmp_path, "2026-12-07")
    assert len(loaded) == 180
    assert len({row["post_id"] for row in loaded}) == 180


def test_concurrent_writes_across_dates(tmp_path):
    def write(day):
        trade_date = f"2026-12-{day:02d}"
        store.write_posts(tmp_path, trade_date, [_post(day * 10 + index, trade_date=trade_date)
                                                 for index in range(10)])

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(write, range(1, 7)))
    for day in range(1, 7):
        assert len(store.load_posts(tmp_path, f"2026-12-{day:02d}")) == 10


def test_parsers_survive_fuzz_and_truncation():
    rng = random.Random(20261208)
    alphabet = "<>/=\"' tr div td a class listitem related-subject 利好 涨停 \\x00"
    parsers = (parse_list_html, parse_sina_list_html, parse_taoguba_list_html)
    for _ in range(120):
        text = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 4000)))
        for parser in parsers:
            result = parser(text, "XSHG.600000", "600000", "https://example.test", date(2026, 12, 8))
            assert isinstance(result, list)
    html = "<tr class='listitem'><td><div class='title'><a href='/" + "x" * 100_000
    assert parse_list_html(html, "XSHG.600000", "600000", "https://example.test", date(2026, 12, 8)) == []


def test_large_volume_analysis_and_report_stay_bounded():
    posts = [_post(index) for index in range(3000)]
    posts.append(_post(99999, "XSHG.510030"))
    posts[0]["title"] = "利好" * 20_000
    posts[0]["content"] = "涨停" * 20_000
    started = time.monotonic()
    daily = analyze_posts(posts, "2026-12-07", {
        "universe": {"instruments": ["XSHG.600000", "XSHG.510030"]},
        "names": {"XSHG.600000": "浦发银行"},
        "analysis": {"min_posts": 5, "confidence_posts": 30, "spam_keywords": ["加微信"]},
    })
    html = render_report(daily)
    elapsed = time.monotonic() - started
    assert daily["post_count"] == 3001
    assert daily["symbols"]["XSHG.600000"]["confidence"] == "高"
    assert "BILLIONAIRE QUANT" in html
    assert elapsed < 30


def test_metrics_edge_cases_are_finite_and_json_safe():
    cases = [
        ([], "10000", None),
        ([{"trade_date": "2026-01-05", "equity": "10000"}], "10000", None),
        ([{"trade_date": "2026-01-05", "equity": "10000"},
          {"trade_date": "2026-01-06", "equity": "10000"}], "10000", [10000, 10000]),
        ([{"trade_date": "2026-01-05", "equity": "9000"},
          {"trade_date": "2026-01-06", "equity": "11000"}], "10000", [10000, 12000]),
    ]
    for equity, initial, benchmark in cases:
        result = metrics(equity, initial, benchmark)
        payload = json.dumps(result, ensure_ascii=False)
        assert "NaN" not in payload and "Infinity" not in payload
        for value in result.values():
            if isinstance(value, float):
                assert math.isfinite(value)
        if result.get("analysis") is None:
            assert build_analysis(result)


def test_concurrent_analyze_processes_leave_consistent_files(tmp_path):
    config_dir = tmp_path / "configs"
    config_dir.mkdir()
    config_path = config_dir / "sentiment.toml"
    config_path.write_text(
        '[universe]\ninstruments = ["XSHG.600000"]\n'
        '[names]\n"XSHG.600000" = "浦发银行"\n'
        '[analysis]\nmin_posts = 2\nconfidence_posts = 5\nspam_keywords = ["加微信"]\n',
        encoding="utf-8",
    )
    store.write_posts(tmp_path, "2026-12-07", [_post(index) for index in range(40)])
    environment = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "PYTHONIOENCODING": "utf-8"}
    command = [sys.executable, "-m", "personal_quant", "sentiment", "analyze",
               "--config", str(config_path), "--date", "2026-12-07"]
    processes = [subprocess.Popen(command, cwd=tmp_path, env=environment,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                 for _ in range(4)]
    for process in processes:
        stdout, stderr = process.communicate(timeout=60)
        assert process.returncode == 0, (stdout, stderr)
    latest = json.loads((tmp_path / "local/sentiment/latest.json").read_text(encoding="utf-8"))
    assert latest["post_count"] == 40
    assert (tmp_path / "local/sentiment/reports/2026-12-07.html").exists()
    assert not list((tmp_path / "local/sentiment").rglob("*.tmp"))


def test_long_sample_metrics_and_analysis_are_complete():
    rng = random.Random(7)
    values, benchmark, strategy, market = [], [], 10000.0, 10000.0
    for index in range(120):
        market *= 1 + rng.uniform(-0.02, 0.02)
        strategy *= 1 + rng.uniform(-0.025, 0.03)
        values.append({"trade_date": f"2026-{index // 28 + 1:02d}-{index % 28 + 1:02d}",
                       "equity": f"{strategy:.2f}"})
        benchmark.append(market)
    result = metrics(values, 10000, benchmark)
    for key in ("annualized_return", "annual_volatility", "sharpe", "sortino", "calmar",
                "beta", "alpha", "information_ratio", "tracking_error", "var_95", "cvar_95",
                "max_drawdown", "win_rate", "profit_loss_ratio", "monthly_win_rate"):
        assert result[key] is not None, key
        if isinstance(result[key], float):
            assert math.isfinite(result[key]), key
    analysis = build_analysis(result)
    assert any("夏普" in line for line in analysis)
    assert any("最大回撤" in line for line in analysis)
    json.dumps(result, ensure_ascii=False)


def test_concurrent_backtests_are_deterministic():
    config, _ = load_config(ROOT / "configs/demo.toml")
    import csv
    with (ROOT / "tests/fixtures/bars.csv").open(encoding="utf-8", newline="") as handle:
        bars = list(csv.DictReader(handle))

    def execute(_):
        return run_backtest(copy.deepcopy(bars), copy.deepcopy(config), "hand_calculated")

    expected = execute(0)
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(execute, range(16)))
    assert {result["summary"]["final_equity"] for result in results} == {
        expected["summary"]["final_equity"]
    }
    assert all(len(result["fills"]) == len(expected["fills"]) for result in results)

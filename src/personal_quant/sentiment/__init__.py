"""Public-forum sentiment indicator for BILLIONAIRE QUANT.

The package is deliberately separate from the backtest engine: it produces a
daily reference dashboard and report, not trading instructions.
"""

from personal_quant.sentiment.analysis import analyze_posts
from personal_quant.sentiment.lexicon import analyze_text, label_for
from personal_quant.sentiment.service import run_analyze, run_daily, run_fetch, run_status, run_sync
from personal_quant.sentiment.sources import parse_list_html

__all__ = [
    "analyze_posts", "analyze_text", "label_for", "parse_list_html",
    "run_analyze", "run_daily", "run_fetch", "run_status", "run_sync",
]

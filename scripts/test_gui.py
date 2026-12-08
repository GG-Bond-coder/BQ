"""Offscreen Qt component + real-backend integration checks.

Run with the existing VeighNa interpreter (PySide6). This script does not
interact with the user's desktop or open any visible window, browser or dialog.
No screenshots are saved. Calculations use the independent research venv.
"""
from __future__ import annotations

import hashlib
import copy
import json
import os
from pathlib import Path
import sys
import time
import traceback

os.environ["QT_QPA_PLATFORM"] = "offscreen"
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from PySide6 import QtCore, QtGui, QtWidgets
from personal_quant.gui import Chart, MainWindow, RecordTable


def wait_idle(app, window, exceptions, timeout=120):
    """Wait for the backend and its deferred status refresh, not just one signal."""
    deadline = time.monotonic() + timeout
    idle_since = None
    while time.monotonic() < deadline:
        app.processEvents()
        if exceptions:
            raise AssertionError("Qt callback exception: " + exceptions[-1])
        if window.process is None:
            idle_since = idle_since or time.monotonic()
            if time.monotonic() - idle_since > .3:
                return
        else:
            idle_since = None
        time.sleep(.01)
    if window.process:
        window.process.kill()
        window.process.waitForFinished(3000)
    raise AssertionError("GUI_BACKEND_TIMEOUT\n" + window.log.toPlainText())


def render_component(widget, app, exceptions):
    """Exercise paintEvent into an in-memory image; never capture a desktop."""
    widget.resize(700, 300)
    widget.ensurePolished()
    app.processEvents()
    image = QtGui.QImage(widget.size(), QtGui.QImage.Format.Format_ARGB32)
    image.fill(QtGui.QColor("black"))
    painter = QtGui.QPainter(image)
    try:
        widget.render(painter, QtCore.QPoint())
    finally:
        painter.end()
    assert not image.isNull()
    assert not exceptions, "Paint callback exception: " + repr(exceptions)


def settle_layout(app, count=30):
    # Font polish and scroll-area layout requests may need multiple event turns.
    for _ in range(count):
        app.processEvents()
        time.sleep(.005)


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    app.setStyle("Fusion")
    exceptions, checks, messages = [], [], []
    old_hook = sys.excepthook
    sys.excepthook = lambda kind, value, tb: exceptions.append("".join(traceback.format_exception(kind, value, tb)))
    window = MainWindow(ROOT, auto_load=False)
    window.show_message = lambda title, message: messages.append({"title": title, "message": message})
    config = ROOT / "configs" / "demo.toml"
    config_before = hashlib.sha256(config.read_bytes()).hexdigest()
    started = time.monotonic()
    try:
        assert set(window.buttons) == {"demo", "run", "import", "validate", "refresh", "report", "config", "fetch"}
        assert set(window.table_map) == {"orders", "fills", "positions", "equity", "signals", "events"}
        assert window.strategy.count() == 3
        assert not window.buttons["report"].isEnabled()
        assert window.current_run is None
        checks.append("window_contract_8_buttons_6_tables")

        window.buttons["demo"].click()
        assert window.process is not None
        assert not window.buttons["run"].isEnabled()
        wait_idle(app, window, exceptions)
        assert not messages, messages
        assert window.current_run, window.log.toPlainText()
        demo = dict(window.current_run)
        assert demo["summary"]["final_equity"] == "10198.00"
        assert "10,198.00" in window.summary.text()
        assert "夏普" in window.summary.text()
        assert "区间收益" in window.analysis_view.toPlainText()
        assert "不构成投资建议" in window.analysis_view.toPlainText()
        assert window.table_map["fills"].rowCount() == 2
        assert window.table_map["equity"].rowCount() == 5
        assert len(window.equity_chart.rows) == 5
        assert window.symbol.count() == 2
        assert window.snapshot.count() >= 1
        assert window.history.topLevelItemCount() >= 1
        assert window.buttons["report"].isEnabled()
        assert window.buttons["run"].isEnabled()
        checks.append("demo_real_qprocess_equity_10198_2_fills_5_days")

        assert window.brand_label.text() == "BILLIONAIRE QUANT"
        assert window.sentiment_badge.text().startswith("舆情")
        assert window.details.indexOf(window.sentiment_table.parentWidget()) >= 0
        assert window.details.indexOf(window.analysis_view.parentWidget()) >= 0
        assert window.details.indexOf(window.paper_table.parentWidget()) >= 0
        assert set(window.nav_buttons) == {"market", "backtest", "data", "runs"}
        assert window.mode_badge.text() == "REPLAY · 离线"
        assert window.config_path.text() == "configs/demo.toml"
        assert window.request()["config"] == str(config.resolve())
        assert window.watchlist.topLevelItemCount() == 2
        assert window.watchlist.topLevelItem(0).text(0) == "510030"
        assert window.price_label.text() == "10.800"
        assert window.stat_cards["high"].value.text() == "11.100"
        window.nav_buttons["market"].click()
        assert window.chart_tabs.currentIndex() == 1
        window.nav_buttons["backtest"].click()
        assert window.chart_tabs.currentIndex() == 0
        checks.append("binance_shell_brand_nav_watchlist_market_header")

        window.details.setCurrentIndex(window.paper_tab_index)
        wait_idle(app, window, exceptions)
        assert not messages, messages
        assert "权益" in window.paper_summary.text(), window.paper_summary.text()
        assert window.paper_symbol.count() == 2
        assert window.paper_data.get("status") == "ready"
        checks.append("paper_tab_loads_local_ledger_and_ticket")

        window.cash.setValue(20000)
        window.fraction.setValue(50)
        window.rebalance.setValue(2)
        window.strategy.setCurrentIndex(window.strategy.findData("equal_weight"))
        window.buttons["run"].click()
        wait_idle(app, window, exceptions)
        assert not messages, messages
        changed = dict(window.current_run)
        assert float(changed["summary"]["initial_cash"]) == 20000
        assert changed["summary"]["strategy"] == "equal_weight"
        assert changed["summary"]["final_equity"] != demo["summary"]["final_equity"]
        manifest = json.loads((Path(changed["directory"]) / "run_manifest.json").read_text(encoding="utf-8"))
        assert float(manifest["config"]["strategy"]["invest_fraction"]) == .5
        assert manifest["config"]["strategy"]["rebalance_days"] == 2
        assert hashlib.sha256(config.read_bytes()).hexdigest() == config_before
        checks.append("run_controls_roundtrip_without_config_mutation")

        item = QtWidgets.QTreeWidgetItem(["saved demo", "10198.00"])
        item.setData(0, QtCore.Qt.ItemDataRole.UserRole, demo["directory"])
        window.load_history(item, 0)
        wait_idle(app, window, exceptions)
        assert not messages, messages
        assert window.current_run["run_id"] == demo["run_id"]
        assert window.table_map["fills"].rowCount() == 2
        assert "10,198.00" in window.summary.text()
        checks.append("load_history_restores_saved_tables_and_summary")

        window.task("load_run", {"directory": str(ROOT / "docs")})
        wait_idle(app, window, exceptions)
        assert len(messages) == 1, messages
        assert "RUN_DIRECTORY_OUTSIDE_PROJECT" in messages[0]["message"]
        assert "RUN_DIRECTORY_OUTSIDE_PROJECT" in window.log.toPlainText()
        assert window.process is None
        assert window.buttons["run"].isEnabled()
        assert window.buttons["report"].isEnabled()
        assert window.details.currentWidget() is window.log
        assert window.current_run["run_id"] == demo["run_id"]
        checks.append("invalid_history_error_logged_controls_reenabled")

        table = RecordTable()
        table.display([{"quantity": 100, "side": "BUY"}, {"fee": "1.00", "reason": "FILLED"}])
        assert table.rowCount() == 2 and table.columnCount() == 4
        headings = {table.horizontalHeaderItem(i).text() for i in range(table.columnCount())}
        assert {"数量", "方向", "费用", "原因"} == headings
        displayed = {table.item(r,c).text() for r in range(table.rowCount()) for c in range(table.columnCount())}
        assert {"100", "买入", "1.00", "全部成交"}.issubset(displayed)
        table.display([])
        assert table.rowCount() == 0 and table.columnCount() == 0
        table.deleteLater()
        checks.append("mixed_record_columns_preserved_and_empty_state")

        chart = Chart()
        for rows in [[], [{"trade_date": "2026-01-05", "equity": "100"}],
                     [{"trade_date": "2026-01-05", "equity": "100"}, {"trade_date": "2026-01-06", "equity": "100"}],
                     [{"trade_date": "2026-01-05", "equity": "100"}, {"trade_date": "2026-01-06", "equity": "95"}]]:
            chart.set_rows(rows)
            render_component(chart, app, exceptions)
        chart.deleteLater()
        candle = Chart(candle=True)
        candle.set_rows([{"trade_date":"2026-01-05", "open":"10", "high":"11", "low":"9", "close":"10.5", "volume":1000}])
        render_component(candle, app, exceptions)
        candle.deleteLater()
        checks.append("charts_empty_single_flat_series_and_candlestick_paint")

        # Offscreen show only: no Windows desktop surface is opened.
        window.resize(1050, 720)
        window.show()
        settle_layout(app)
        assert window.size() == QtCore.QSize(1050, 720)
        scroll = window.research_scroll
        for widget in (scroll, scroll.viewport(), scroll.widget()):
            assert widget.palette().color(QtGui.QPalette.ColorRole.Window).name() == "#181a20"
        for key in ("run", "fetch"):
            button = window.buttons[key]
            top_left = button.mapTo(window, QtCore.QPoint())
            assert window.rect().contains(QtCore.QRect(top_left, button.size())), (key, top_left, button.size())
            assert button.visibleRegion().boundingRect().contains(button.rect()), key
        scroll.ensureWidgetVisible(window.rebalance)
        settle_layout(app)
        rebalance_rect = QtCore.QRect(window.rebalance.mapTo(scroll.viewport(), QtCore.QPoint()), window.rebalance.size())
        assert scroll.viewport().rect().contains(rebalance_rect), rebalance_rect
        assert scroll.horizontalScrollBar().maximum() == 0
        assert scroll.widget().width() <= scroll.viewport().width()
        window.hide()
        checks.append("dark_scroll_theme_and_1050x720_actions_reachable")

        numeric = RecordTable()
        numeric.display([{"quantity":100,"cash":"2.00"}, {"quantity":2,"cash":"100.00"}, {"quantity":10,"cash":"10.00"}])
        headings = {numeric.horizontalHeaderItem(i).text():i for i in range(numeric.columnCount())}
        for label in ("数量", "现金"):
            col = headings[label]
            numeric.sortItems(col, QtCore.Qt.SortOrder.AscendingOrder)
            assert [float(numeric.item(i,col).text()) for i in range(3)] == [2,10,100]
        numeric.deleteLater()
        checks.append("ledger_quantity_and_money_sort_numerically")

        saved_result = {"run": copy.deepcopy(window.current_run),
                        "tables": {key: copy.deepcopy(table.rows) for key,table in window.table_map.items()},
                        "bars": copy.deepcopy(window.bars),
                        "config": json.loads((Path(window.current_run["directory"])/"run_manifest.json").read_text(encoding="utf-8"))["config"]}
        mocked_calls = []
        task = window.task
        try:
            window.task = lambda action, extra=None: mocked_calls.append((action,extra))
            window.select_snapshot()
            assert window._market_refresh_requested is True
            assert mocked_calls == [("status",None)]
        finally:
            window.task = task
        mocked_bars = [{"instrument_id":"XSHG.600000", "trade_date":"2026-01-12", "open":"88", "high":"90", "low":"87", "close":"89", "volume":1000}]
        window.apply_status({"snapshots":[{"id":"unselected_snapshot","alias":"unselected","row_count":2,"date_start":"2026-01-05","date_end":"2026-01-06","source":"synthetic","synthetic":True},
                                           {"id":"mocked_snapshot","alias":"mocked","aliases":["mocked"],"row_count":1,"date_start":"2026-01-12","date_end":"2026-01-12","source":"synthetic","synthetic":True}],
                             "selected_snapshot":"mocked_snapshot", "runs":[],"config":{},"health":{},"bars":mocked_bars})
        assert window._market_refresh_requested is False
        assert window.snapshot.currentData() == "mocked"
        assert window.bars == mocked_bars
        assert window.market_chart.rows == mocked_bars
        assert window.chart_tabs.currentIndex() == 1
        assert window.chart_tabs.tabText(1) == "当前快照 · 原价"
        window.apply_result(saved_result)
        assert window.chart_tabs.tabText(1) == "本次回测行情 · 原价"
        assert window.bars == saved_result["bars"]
        assert window.current_run["run_id"] == demo["run_id"]
        checks.append("selected_snapshot_market_refresh_and_run_context_labels")

        failure_window = MainWindow(ROOT, auto_load=False)
        failure_messages = []
        failure_window.show_message = lambda title,message: failure_messages.append(message)
        details = {"status":"failed", "errors":["MISSING_BAR:XSHG.600000:2026-01-12"], "diagnostic":"x"*6000+"DETAIL_TAIL_END"}
        failure_window.action = "validate"
        failure_window.stdout = bytearray(json.dumps({"ok":False,"error":"ValidationFailed","message":"数据校验未通过","payload":details},ensure_ascii=False).encode("utf-8"))
        failure_window.stderr = bytearray()
        failure_window.finished(1, QtCore.QProcess.ExitStatus.NormalExit)
        failure_log = failure_window.log.toPlainText()
        assert len(failure_messages) == 1
        assert "MISSING_BAR:XSHG.600000:2026-01-12" in failure_messages[0]
        assert "DETAIL_TAIL_END" in failure_log
        assert "DETAIL_TAIL_END" not in failure_messages[0]
        assert failure_window.details.currentWidget() is failure_window.log
        failure_window.deleteLater()
        assert not exceptions, exceptions
        checks.append("failed_validation_full_log_and_actionable_dialog_details")
        assert hashlib.sha256(config.read_bytes()).hexdigest() == config_before
        output = {"status": "passed", "checks": checks, "check_count": len(checks),
                  "demo_final_equity": demo["summary"]["final_equity"],
                  "changed_initial_cash": changed["summary"]["initial_cash"],
                  "changed_final_equity": changed["summary"]["final_equity"],
                  "config_sha256_unchanged": config_before, "qt_platform": "offscreen",
                  "desktop_automation": False, "screenshots_saved": False,
                  "elapsed_seconds": round(time.monotonic()-started, 2)}
        out = ROOT / "local" / "gui" / "component-test-results.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
        assert json.loads(out.read_text(encoding="utf-8"))["check_count"] == len(checks)
        print("GUI_TESTS_PASS checks=" + str(len(checks)) + " demo_equity=10198.00 config_unchanged=true errors_recovered=true")
        print(str(out))
        return 0
    finally:
        if window.process:
            window.process.kill()
            window.process.waitForFinished(3000)
        window.deleteLater()
        app.processEvents()
        sys.excepthook = old_hook


if __name__ == "__main__":
    raise SystemExit(main())

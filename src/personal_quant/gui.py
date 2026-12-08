"""Native Qt research terminal. Computation runs in the isolated backend venv.

The surface is deliberately a dark, dense trading-terminal layout: a market
header, watchlist, equity/candlestick charts, a research console and a bottom
ledger. It still uses the existing one-shot JSON bridge; no trading gateway or
network dependency is added to the GUI process.
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import sys
import uuid

from PySide6 import QtCore, QtGui, QtWidgets

from personal_quant.gui_theme import (
    BORDER_STRONG, BLUE, CARD, CARD_HOVER, GREEN, MUTED, PANEL, RED, STYLE, TEXT, YELLOW,
    Card, MetricCard, make_logo_pixmap, repolish, set_dark_palette,
)

Qt = QtCore.Qt
STRATEGIES = {'等权再平衡': 'equal_weight', '买入并持有': 'buy_hold', '五日手算验收': 'hand_calculated'}
SENTIMENT_SOURCES = {'eastmoney_guba': '东方财富股吧', 'manual_import': '手工导入'}
LABELS = {
    'trade_date': '交易日', 'instrument_id': '证券', 'order_id': '委托编号', 'fill_id': '成交编号',
    'side': '方向', 'quantity': '数量', 'price': '价格', 'fee': '费用', 'status': '状态',
    'reason': '原因', 'limit_price': '委托限价', 'filled_quantity': '已成交',
    'remaining_quantity': '未成交', 'signal_at': '信号时间', 'submit_at': '提交时间',
    'fill_at': '成交时间', 'equity': '总权益', 'cash': '现金', 'available_cash': '可用现金',
    'frozen_cash': '冻结资金', 'receivable': '应收分红', 'sellable': '可卖数量',
    'market_value': '市值', 'notional': '成交金额', 'stale': '估值陈旧',
    'pending_settlement': '待结算', 'withdrawable_cash': '可取现金', 'signal_id': '信号编号',
    'target_quantity': '目标数量', 'delta_quantity': '调整数量',
    'data_available_at': '数据可用时间', 'type': '事件', 'stale_valuation': '估值陈旧',
    'signal_date': '信号日', 'capacity_quantity': '模型容量',
    'capacity_source_end': '容量参考日', 'cash_frozen': '冻结资金', 'event_id': '事件编号',
    'open': '开盘', 'high': '最高', 'low': '最低', 'close': '收盘',
    'volume': '成交量', 'amount': '成交额', 'source': '来源', 'revision': '修订',
    'published_at': '时间', 'author': '作者', 'title': '标题', 'sentiment': '情绪',
    'reads': '阅读', 'comments': '评论', 'url': '链接',
}
VALUES = {
    'BUY': '买入', 'SELL': '卖出', 'FILLED': '全部成交', 'EXPIRED': '到期',
    'REJECTED': '拒绝', 'CREATED': '已创建', 'CANCELED': '已撤销', 'END_OF_DATA': '数据结束',
    'INSUFFICIENT_CASH': '资金不足', 'MISSING_PRICE_LIMITS': '缺限制价',
    'UPPER_LIMIT_NO_LIQUIDITY': '涨停方向无可证流动性',
    'LOWER_LIMIT_NO_LIQUIDITY': '跌停方向无可证流动性',
    'PARTIAL_DAY_EXPIRED': '部分成交，余量到期', 'NO_PAST_LIQUIDITY': '历史可见容量不足',
    'LIMIT_PRICE_OUT_OF_RANGE': '申报价格越界', 'LIMIT_NOT_MARKETABLE': '限价未满足',
    'SUSPENDED': '停牌', 'ACKED': '已确认', 'WORKING': '工作中',
    'PARTIALLY_FILLED': '部分成交', 'PENDING_CANCEL': '待撤单', 'UNKNOWN': '待对账',
    'SUBMITTING': '提交中', 'CANCELED': '已撤销',
}


class NumericItem(QtWidgets.QTableWidgetItem):
    """Keep ledger text exact while sorting values numerically."""

    def __init__(self, text):
        super().__init__(text)
        try:
            number = Decimal(text)
            self.number = number if number.is_finite() else None
        except InvalidOperation:
            self.number = None

    def __lt__(self, other):
        if isinstance(other, NumericItem):
            if self.number is None:
                return other.number is not None
            if other.number is None:
                return False
            return self.number < other.number
        return super().__lt__(other)


class RecordTable(QtWidgets.QTableWidget):
    def __init__(self):
        super().__init__()
        self.setAlternatingRowColors(True)
        self.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSortingEnabled(True)
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(28)
        self.setHorizontalScrollMode(QtWidgets.QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.horizontalHeader().setStretchLastSection(True)
        self.horizontalHeader().setHighlightSections(False)
        self.setCornerButtonEnabled(False)
        self.rows = []

    def display(self, rows, preferred=None):
        self.rows = rows
        keys = list(dict.fromkeys(k for row in rows for k in row))
        preferred = preferred or [
            'trade_date', 'instrument_id', 'side', 'quantity', 'price', 'limit_price',
            'filled_quantity', 'status', 'reason', 'fee', 'cash', 'equity', 'sellable',
            'market_value',
        ]
        keys = [k for k in preferred if k in keys] + [k for k in keys if k not in preferred]
        self.setSortingEnabled(False)
        self.clear()
        self.setColumnCount(len(keys))
        self.setRowCount(min(len(rows), 2000))
        self.setHorizontalHeaderLabels([LABELS.get(k, k) for k in keys])
        numeric_keys = {
            'quantity', 'price', 'limit_price', 'filled_quantity', 'remaining_quantity',
            'cash', 'equity', 'fee', 'sellable', 'notional', 'market_value',
            'available_cash', 'frozen_cash', 'receivable', 'pending_settlement',
            'withdrawable_cash', 'target_quantity', 'delta_quantity', 'capacity_quantity',
            'cash_frozen', 'reads', 'comments',
        }
        for y, row in enumerate(rows[:2000]):
            for x, key in enumerate(keys):
                value = row.get(key)
                raw = '—' if value is None else str(value)
                item = NumericItem(raw) if key in numeric_keys else QtWidgets.QTableWidgetItem(VALUES.get(raw, raw))
                item.setToolTip(raw)
                if key in numeric_keys:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                if key == 'side':
                    item.setForeground(QtGui.QColor(GREEN if raw == 'BUY' else RED))
                elif key == 'status':
                    color = {'FILLED': GREEN, 'REJECTED': RED, 'EXPIRED': MUTED}.get(raw, TEXT)
                    item.setForeground(QtGui.QColor(color))
                elif key == 'reason':
                    item.setForeground(QtGui.QColor(MUTED))
                elif key == 'sentiment':
                    color = GREEN if '偏多' in raw else RED if '偏空' in raw else MUTED
                    item.setForeground(QtGui.QColor(color))
                self.setItem(y, x, item)
        self.resizeColumnsToContents()
        for x in range(len(keys)):
            self.setColumnWidth(x, min(230, max(90, self.columnWidth(x))))
        self.setSortingEnabled(True)


class RangeBar(QtWidgets.QWidget):
    """Compact session low-high band with a marker at the latest price."""

    def __init__(self):
        super().__init__()
        self.low = self.high = self.value = None
        self.setMinimumHeight(18)
        self.setToolTip('会话区间')

    def set_range(self, low, high, value):
        self.low, self.high, self.value = float(low), float(high), float(value)
        self.setToolTip(
            f'会话区间 {self.low:,.3f} — {self.high:,.3f} · 最新 {self.value:,.3f}'
        )
        self.update()

    def clear(self):
        self.low = self.high = self.value = None
        self.setToolTip('会话区间')
        self.update()

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        p.setFont(QtGui.QFont('Microsoft YaHei UI', 8))
        if self.low is None:
            p.setPen(QtGui.QColor(MUTED))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, '会话区间 —')
            p.end()
            return
        label_w = 52
        left = label_w + 4
        right = max(self.width() - label_w - 4, left + 16)
        center_y = self.height() / 2
        p.setPen(QtGui.QColor(MUTED))
        p.drawText(
            QtCore.QRectF(0, 0, label_w, self.height()),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            f'低 {self.low:,.3f}',
        )
        p.drawText(
            QtCore.QRectF(self.width() - label_w, 0, label_w, self.height()),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            f'高 {self.high:,.3f}',
        )
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(QtGui.QColor(BORDER_STRONG))
        p.drawRoundedRect(QtCore.QRectF(left, center_y - 2, right - left, 4), 2, 2)
        span = max(self.high - self.low, 1e-9)
        ratio = min(max((self.value - self.low) / span, 0), 1)
        x = left + (right - left) * ratio
        p.setBrush(QtGui.QColor(252, 213, 53, 90))
        p.drawRoundedRect(
            QtCore.QRectF(left, center_y - 1.5, max(x - left, 0), 3), 1.5, 1.5
        )
        p.setBrush(QtGui.QColor(YELLOW))
        p.drawEllipse(QtCore.QPointF(x, center_y), 3, 3)
        p.end()


class Chart(QtWidgets.QWidget):
    """Painter chart with explicit daily bars / equity contract, no external assets."""

    def __init__(self, candle=False):
        super().__init__()
        self.candle = candle
        self.rows = []
        self.hover = -1
        self.setMinimumHeight(150)
        self.setMouseTracking(True)
        self.setAccessibleName('原价日线图' if candle else '总权益曲线')

    def set_rows(self, rows):
        self.rows = rows
        self.hover = -1
        self.update()

    def _geometry(self):
        """Plot area with a right-hand price axis, as used by trading terminals."""
        left = 14
        right = max(self.width() - 66, left + 40)
        top = 26
        bottom = max(self.height() - 28, top + 44)
        return left, right, top, bottom

    def _index_at(self, x):
        left, right, _, _ = self._geometry()
        ratio = (x - left) / max(right - left, 1)
        return max(0, min(len(self.rows) - 1, round(ratio * (len(self.rows) - 1))))

    def mouseMoveEvent(self, event):
        if not self.rows:
            return
        self.hover = self._index_at(event.position().x())
        row = self.rows[self.hover]
        if self.candle:
            value = (
                f"开 {row.get('open')}  高 {row.get('high')}  低 {row.get('low')}  "
                f"收 {row.get('close')}  量 {row.get('volume')}"
            )
        else:
            value = f"总权益 {float(row.get('equity', 0)):,.2f} 元"
        self.setToolTip(f"{row.get('trade_date', '')}  {value}")
        self.update()

    def leaveEvent(self, event):
        self.hover = -1
        self.update()

    def _draw_grid(self, p, left, right, top, bottom, lo, hi, label):
        p.setFont(QtGui.QFont('Microsoft YaHei UI', 8))
        for j in range(5):
            y = top + (bottom - top) * j / 4
            p.setPen(QtGui.QPen(QtGui.QColor(43, 49, 57, 160), 1))
            p.drawLine(QtCore.QPointF(left, y), QtCore.QPointF(right, y))
            p.setPen(QtGui.QColor(MUTED))
            p.drawText(
                QtCore.QRectF(right + 8, y - 9, 56, 18),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                f'{hi - (hi - lo) * j / 4:,.2f}',
            )
        p.setPen(QtGui.QColor(MUTED))
        p.drawText(
            QtCore.QRectF(left, 4, 280, 14),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            label,
        )

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QtGui.QColor(CARD))
        if not self.rows:
            p.setPen(QtGui.QColor(MUTED))
            p.setFont(QtGui.QFont('Microsoft YaHei UI', 10))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, '载入演示或运行回测后，在这里查看图表')
            return

        left, right, top, bottom = self._geometry()
        volume_h = int(max(46, (bottom - top) * 0.18)) if self.candle else 0
        price_bottom = bottom - volume_h - (10 if self.candle else 0)
        if self.candle:
            closes = [float(r['close']) for r in self.rows]
            lows = [float(r['low']) for r in self.rows]
            highs = [float(r['high']) for r in self.rows]
            values = closes
            lo, hi = min(lows), max(highs)
            self._draw_grid(p, left, right, top, price_bottom, lo, hi, '价格 / CNY · 原价')
        else:
            values = [float(r.get('equity', 0)) for r in self.rows]
            lo, hi = min(values), max(values)
            span = max(hi - lo, abs(hi) * 0.002, 0.01)
            lo -= span * 0.12
            hi += span * 0.12
            self._draw_grid(p, left, right, top, bottom, lo, hi, '总权益 / CNY')

        span = max(hi - lo, abs(hi) * 0.002, 0.01)
        if not self.candle:
            yy = lambda v: bottom - (v - lo) / span * max(bottom - top, 1)
        else:
            yy = lambda v: price_bottom - (v - lo) / span * max(price_bottom - top, 1)
        xx = lambda i: left + (right - left) * i / max(len(values) - 1, 1)

        if self.candle:
            body_w = min(16, max(2.5, (right - left) / max(len(self.rows), 1) * 0.58))
            max_volume = max(float(r.get('volume', 0) or 0) for r in self.rows) or 1
            vol_top = price_bottom + 10
            vol_bottom = bottom
            for i, row in enumerate(self.rows):
                o, c, h, l = map(float, [row['open'], row['close'], row['high'], row['low']])
                color = QtGui.QColor(GREEN if c >= o else RED)
                p.setPen(QtGui.QPen(color, 1.2))
                p.setBrush(color)
                x = xx(i)
                p.drawLine(QtCore.QPointF(x, yy(h)), QtCore.QPointF(x, yy(l)))
                p.drawRect(QtCore.QRectF(x - body_w / 2, min(yy(o), yy(c)), body_w, max(1.5, abs(yy(o) - yy(c)))))
                volume = float(row.get('volume', 0) or 0)
                bar_h = (volume / max_volume) * max(vol_bottom - vol_top - 2, 1)
                vcolor = QtGui.QColor(color)
                vcolor.setAlpha(120)
                p.setPen(QtCore.Qt.PenStyle.NoPen)
                p.setBrush(vcolor)
                p.drawRect(QtCore.QRectF(x - body_w / 2, vol_bottom - bar_h, body_w, bar_h))
            close_path = QtGui.QPainterPath()
            close_path.moveTo(xx(0), yy(closes[0]))
            for i, value in enumerate(closes[1:], 1):
                close_path.lineTo(xx(i), yy(value))
            p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
            p.setPen(QtGui.QPen(QtGui.QColor(234, 236, 239, 110), 1.0))
            p.drawPath(close_path)
            for window, color in ((5, YELLOW), (10, BLUE)):
                path = QtGui.QPainterPath()
                started = False
                for i in range(len(closes)):
                    if i < window - 1:
                        continue
                    value = sum(closes[i - window + 1:i + 1]) / window
                    point = QtCore.QPointF(xx(i), yy(value))
                    if not started:
                        path.moveTo(point)
                        started = True
                    else:
                        path.lineTo(point)
                if started:
                    p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
                    p.setPen(QtGui.QPen(QtGui.QColor(color), 1.2))
                    p.drawPath(path)
                    if path.elementCount() == 1:
                        p.setBrush(QtGui.QColor(color))
                        p.setPen(QtCore.Qt.PenStyle.NoPen)
                        point = path.elementAt(0)
                        p.drawEllipse(QtCore.QPointF(point.x, point.y), 2.5, 2.5)
            p.setFont(QtGui.QFont('Microsoft YaHei UI', 8))
            if len(closes) >= 5:
                p.setPen(QtGui.QColor(YELLOW))
                p.drawText(QtCore.QPointF(right - 108, 16), 'MA5')
            if len(closes) >= 10:
                p.setPen(QtGui.QColor(BLUE))
                p.drawText(QtCore.QPointF(right - 60, 16), 'MA10')
        else:
            path = QtGui.QPainterPath()
            path.moveTo(xx(0), yy(values[0]))
            for i, value in enumerate(values[1:], 1):
                path.lineTo(xx(i), yy(value))
            area = QtGui.QPainterPath(path)
            area.lineTo(xx(len(values) - 1), bottom)
            area.lineTo(xx(0), bottom)
            area.closeSubpath()
            gradient = QtGui.QLinearGradient(0, top, 0, bottom)
            gradient.setColorAt(0.0, QtGui.QColor(252, 213, 53, 62))
            gradient.setColorAt(1.0, QtGui.QColor(252, 213, 53, 0))
            p.fillPath(area, gradient)
            p.setPen(QtGui.QPen(QtGui.QColor(YELLOW), 2.2))
            p.drawPath(path)
            p.setBrush(QtGui.QColor(YELLOW))
            p.setPen(QtCore.Qt.PenStyle.NoPen)
            p.drawEllipse(QtCore.QPointF(xx(len(values) - 1), yy(values[-1])), 3.5, 3.5)

        p.setFont(QtGui.QFont('Microsoft YaHei UI', 8))
        p.setPen(QtGui.QColor(MUTED))
        first_date = str(self.rows[0].get('trade_date', ''))
        last_date = str(self.rows[-1].get('trade_date', ''))
        p.drawText(QtCore.QRectF(left, self.height() - 22, 140, 18), first_date)
        p.drawText(
            QtCore.QRectF(right - 140, self.height() - 22, 140, 18),
            Qt.AlignmentFlag.AlignRight,
            last_date,
        )

        last = values[-1]
        if self.candle:
            base = float(self.rows[-2]['close']) if len(self.rows) > 1 else float(self.rows[-1]['open'])
            tone = GREEN if last > base else RED if last < base else MUTED
            price_text = f'{last:,.3f}'
        else:
            tone = YELLOW
            price_text = f'{last:,.2f}'
        marker_y = yy(last)
        p.setPen(QtGui.QPen(QtGui.QColor(tone), 1, Qt.PenStyle.DashLine))
        p.drawLine(QtCore.QPointF(left, marker_y), QtCore.QPointF(right, marker_y))
        tag = QtCore.QRectF(right + 3, marker_y - 9, 60, 18)
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(QtGui.QColor(tone))
        p.drawRoundedRect(tag, 3, 3)
        p.setPen(QtGui.QColor('#0B0E11'))
        p.setFont(QtGui.QFont('Microsoft YaHei UI', 8, QtGui.QFont.Weight.Bold))
        p.drawText(tag, Qt.AlignmentFlag.AlignCenter, price_text)

        if self.hover >= 0:
            x = xx(self.hover)
            hy = yy(values[self.hover])
            p.setPen(QtGui.QPen(QtGui.QColor(BORDER_STRONG), 1, Qt.PenStyle.DashLine))
            p.drawLine(QtCore.QPointF(x, top), QtCore.QPointF(x, bottom))
            p.drawLine(QtCore.QPointF(left, hy), QtCore.QPointF(right, hy))
            hover_tag = QtCore.QRectF(right + 3, hy - 9, 60, 18)
            p.setPen(QtCore.Qt.PenStyle.NoPen)
            p.setBrush(QtGui.QColor(CARD_HOVER))
            p.drawRoundedRect(hover_tag, 3, 3)
            p.setPen(QtGui.QColor(TEXT))
            p.drawText(hover_tag, Qt.AlignmentFlag.AlignCenter, f'{values[self.hover]:,.2f}')
            date = str(self.rows[self.hover].get('trade_date', ''))
            date_tag = QtCore.QRectF(
                min(max(x - 42, left), max(right - 84, left)), bottom + 4, 84, 17
            )
            p.setPen(QtCore.Qt.PenStyle.NoPen)
            p.setBrush(QtGui.QColor(BORDER_STRONG))
            p.drawRoundedRect(date_tag, 3, 3)
            p.setPen(QtGui.QColor('#0B0E11'))
            p.drawText(date_tag, Qt.AlignmentFlag.AlignCenter, date)
        p.end()


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self, root=None, auto_load=True):
        super().__init__()
        # Offscreen Qt on Windows does not always enumerate the system font store.
        if not getattr(MainWindow, '_fonts_loaded', False):
            for font in ('C:/Windows/Fonts/msyh.ttc', 'C:/Windows/Fonts/msyhbd.ttc', 'C:/Windows/Fonts/segoeui.ttf'):
                if Path(font).exists():
                    QtGui.QFontDatabase.addApplicationFont(font)
            MainWindow._fonts_loaded = True
        app = QtWidgets.QApplication.instance()
        if app is not None:
            app.setFont(QtGui.QFont('Microsoft YaHei UI', 10))
            set_dark_palette(app)
        self.root = Path(root or Path(__file__).resolve().parents[2])
        self.process = None
        self.current_run = None
        self.sentiment_data = {}
        self.bars = []
        self.buttons = {}
        self.table_map = {}
        self.nav_buttons = {}
        self._market_refresh_requested = False
        self.setWindowTitle('BILLIONAIRE QUANT · 专业研究终端')
        self.setWindowIcon(QtGui.QIcon(make_logo_pixmap(32)))
        self.resize(1450, 900)
        self.setMinimumSize(1050, 720)
        self.setStyleSheet(STYLE)
        self._build()
        if auto_load:
            QtCore.QTimer.singleShot(100, lambda: self.task('status'))

    def button(self, name, text, callback, primary=False):
        button = QtWidgets.QPushButton(text)
        button.setAccessibleName(text)
        button.setObjectName('primary' if primary else name)
        button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(callback)
        self.buttons[name] = button
        return button

    def _build(self):
        self.menuBar().setVisible(False)
        self._build_header()
        central = QtWidgets.QWidget()
        root_layout = QtWidgets.QVBoxLayout(central)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)
        root_layout.addWidget(self._build_header_bar())
        body = QtWidgets.QSplitter(Qt.Orientation.Horizontal)
        body.setChildrenCollapsible(False)
        body.setHandleWidth(2)
        body.addWidget(self._build_left())
        body.addWidget(self._build_center())
        body.addWidget(self._build_right())
        body.setStretchFactor(0, 0)
        body.setStretchFactor(1, 1)
        body.setStretchFactor(2, 0)
        body.setSizes([286, 900, 286])
        root_layout.addWidget(body, 1)
        self.setCentralWidget(central)
        self._build_statusbar()

    def _build_header(self):
        self._header = QtWidgets.QFrame()
        self._header.setObjectName('topBar')
        self._header.setFixedHeight(60)

    def _build_header_bar(self):
        header = self._header
        layout = QtWidgets.QHBoxLayout(header)
        layout.setContentsMargins(16, 0, 16, 0)
        layout.setSpacing(16)

        mark = QtWidgets.QLabel()
        mark.setPixmap(make_logo_pixmap(30))
        mark.setFixedSize(30, 30)
        layout.addWidget(mark)
        brand = QtWidgets.QVBoxLayout()
        brand.setSpacing(0)
        self.brand_label = QtWidgets.QLabel('BILLIONAIRE QUANT')
        self.brand_label.setObjectName('brandName')
        brand_font = self.brand_label.font()
        brand_font.setLetterSpacing(QtGui.QFont.SpacingType.AbsoluteSpacing, 1.1)
        self.brand_label.setFont(brand_font)
        brand_sub = QtWidgets.QLabel('RESEARCH TERMINAL · 本地日线')
        brand_sub.setObjectName('brandSub')
        brand.addWidget(self.brand_label)
        brand.addWidget(brand_sub)
        layout.addLayout(brand)
        layout.addSpacing(12)
        divider = QtWidgets.QFrame()
        divider.setObjectName('brandDivider')
        divider.setFixedSize(1, 22)
        layout.addWidget(divider)
        layout.addSpacing(4)

        self.nav_group = QtWidgets.QButtonGroup(self)
        self.nav_group.setExclusive(True)
        for key, text in (('market', '行情'), ('backtest', '回测'), ('data', '数据'), ('runs', '运行记录')):
            button = QtWidgets.QPushButton(text)
            button.setObjectName('nav')
            button.setCheckable(True)
            button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _checked=False, k=key: self._nav_clicked(k))
            self.nav_group.addButton(button)
            self.nav_buttons[key] = button
            layout.addWidget(button)
        self.nav_buttons['market'].setChecked(True)
        layout.addStretch(1)

        self.mode_dot = QtWidgets.QLabel('●')
        self.mode_dot.setObjectName('statusDot')
        layout.addWidget(self.mode_dot)
        self.mode_badge = QtWidgets.QLabel('REPLAY · 离线')
        self.mode_badge.setObjectName('badge')
        layout.addWidget(self.mode_badge)
        self.gateway_badge = QtWidgets.QLabel('网关未加载')
        self.gateway_badge.setObjectName('badgeMuted')
        layout.addWidget(self.gateway_badge)

        layout.addWidget(self.button('report', '打开报告', self.open_report))
        self.buttons['report'].setEnabled(False)
        more = QtWidgets.QToolButton()
        more.setText('更多')
        more.setObjectName('more')
        more.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        menu = QtWidgets.QMenu(more)
        menu.addAction('打开项目目录', lambda: QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(self.root))))
        menu.addAction('打开舆情日报', self.open_sentiment_report)
        menu.addAction('同步云端舆情', lambda: self.task('sentiment_sync'))
        menu.addAction('使用说明', self.help_dialog)
        menu.addSeparator()
        menu.addAction('退出', self.close)
        more.setMenu(menu)
        more.setPopupMode(QtWidgets.QToolButton.ToolButtonPopupMode.InstantPopup)
        layout.addWidget(more)
        return header

    def _section_header(self, title, hint=''):
        row = QtWidgets.QWidget()
        layout = QtWidgets.QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        label = QtWidgets.QLabel(title)
        label.setObjectName('sectionTitle')
        layout.addWidget(label)
        if hint:
            hint_label = QtWidgets.QLabel(hint)
            hint_label.setObjectName('sectionHint')
            layout.addWidget(hint_label)
        layout.addStretch(1)
        return row

    def _build_left(self):
        panel = QtWidgets.QFrame()
        panel.setObjectName('sidePanel')
        panel.setMinimumWidth(270)
        panel.setMaximumWidth(320)
        outer = QtWidgets.QVBoxLayout(panel)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        content = QtWidgets.QWidget()
        content.setObjectName('researchContent')
        form = QtWidgets.QVBoxLayout(content)
        form.setContentsMargins(10, 10, 10, 8)
        form.setSpacing(7)
        form.addWidget(self._section_header('研究控制台', 'LOCAL'))
        self.notice = QtWidgets.QLabel('合成演示数据 · 仅供验收')
        self.notice.setWordWrap(True)
        self.notice.setObjectName('notice')
        form.addWidget(self.notice)

        data_card = Card()
        data_layout = QtWidgets.QVBoxLayout(data_card)
        data_layout.setContentsMargins(10, 10, 10, 10)
        data_layout.setSpacing(7)
        data_layout.addWidget(self._section_header('数据与快照'))
        data_layout.addWidget(QtWidgets.QLabel('配置文件'))
        self.config_file = self.root / 'configs/demo.toml'
        self.config_path = QtWidgets.QLineEdit()
        self.config_path.setObjectName('configPath')
        self.config_path.setReadOnly(True)
        self.config_path.setAccessibleName('配置文件')
        self._set_config_file(self.config_file)
        config_row = QtWidgets.QHBoxLayout()
        config_row.setSpacing(6)
        config_row.addWidget(self.config_path, 1)
        config_row.addWidget(self.button('config', '选择', self.select_config))
        data_layout.addLayout(config_row)
        data_layout.addWidget(QtWidgets.QLabel('已发布快照'))
        self.snapshot = QtWidgets.QComboBox()
        self.snapshot.setAccessibleName('数据快照')
        self.snapshot.activated.connect(self.select_snapshot)
        data_layout.addWidget(self.snapshot)
        self.range_label = QtWidgets.QLabel('尚未载入数据')
        self.range_label.setWordWrap(True)
        self.range_label.setObjectName('muted')
        data_layout.addWidget(self.range_label)
        quick = QtWidgets.QHBoxLayout()
        quick.setSpacing(3)
        for name, text, tip, callback in (
            ('demo', '演示', '载入五日合成演示', lambda: self.task('demo')),
            ('import', '导入', '导入规范行情 CSV', self.import_csv),
            ('validate', '校验', '校验当前暂存数据', lambda: self.task('validate')),
            ('refresh', '刷新', '刷新本地状态', lambda: self.task('status')),
        ):
            button = self.button(name, text, callback)
            button.setToolTip(tip)
            quick.addWidget(button, 1)
        data_layout.addLayout(quick)
        form.addWidget(data_card)

        strategy_card = Card()
        strategy_layout = QtWidgets.QVBoxLayout(strategy_card)
        strategy_layout.setContentsMargins(12, 12, 12, 12)
        strategy_layout.setSpacing(8)
        strategy_layout.addWidget(self._section_header('策略参数', 'BACKTEST'))
        form_layout = QtWidgets.QFormLayout()
        form_layout.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        form_layout.setFormAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        form_layout.setHorizontalSpacing(8)
        form_layout.setVerticalSpacing(7)
        self.strategy = QtWidgets.QComboBox()
        self.strategy.setAccessibleName('策略选择')
        for title, key in STRATEGIES.items():
            self.strategy.addItem(title, key)
        self.cash = QtWidgets.QDoubleSpinBox()
        self.cash.setRange(100, 1e9)
        self.cash.setValue(10000)
        self.cash.setDecimals(2)
        self.cash.setGroupSeparatorShown(True)
        self.cash.setSuffix(' 元')
        self.cash.setAccessibleName('初始资金')
        self.cash.setFixedWidth(150)
        self.fraction = QtWidgets.QSpinBox()
        self.fraction.setRange(1, 100)
        self.fraction.setValue(80)
        self.fraction.setSuffix(' %')
        self.fraction.setAccessibleName('投入比例')
        self.rebalance = QtWidgets.QSpinBox()
        self.rebalance.setRange(1, 250)
        self.rebalance.setValue(1)
        self.rebalance.setSuffix(' 会话')
        self.rebalance.setAccessibleName('再平衡间隔')
        form_layout.addRow('策略', self.strategy)
        form_layout.addRow('初始资金', self.cash)
        scale_row = QtWidgets.QWidget()
        scale_layout = QtWidgets.QHBoxLayout(scale_row)
        scale_layout.setContentsMargins(0, 0, 0, 0)
        scale_layout.setSpacing(2)
        self.fraction.setFixedWidth(96)
        self.rebalance.setFixedWidth(96)
        for label, widget in (('投入比例', self.fraction), ('再平衡间隔', self.rebalance)):
            field = QtWidgets.QVBoxLayout()
            field.setSpacing(3)
            caption = QtWidgets.QLabel(label)
            caption.setObjectName('faint')
            field.addWidget(caption)
            field.addWidget(widget)
            scale_layout.addLayout(field)
        scale_layout.addStretch(1)
        strategy_layout.addLayout(form_layout)
        strategy_layout.addWidget(scale_row)
        form.addWidget(strategy_card)
        form.addStretch(1)
        scroll = QtWidgets.QScrollArea()
        scroll.setObjectName('researchScroll')
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(content)
        self.research_scroll = scroll
        for widget in (scroll, scroll.viewport(), content):
            palette = widget.palette()
            palette.setColor(QtGui.QPalette.ColorRole.Window, QtGui.QColor(PANEL))
            widget.setPalette(palette)
            widget.setAutoFillBackground(True)
        outer.addWidget(scroll, 1)

        actions = QtWidgets.QWidget()
        actions.setObjectName('researchActions')
        action_layout = QtWidgets.QVBoxLayout(actions)
        action_layout.setContentsMargins(12, 8, 12, 12)
        action_layout.setSpacing(7)
        action_layout.addWidget(self.button('run', '运行回测', self.run_backtest, True))
        self.buttons['run'].setToolTip('根据当前选择的快照和参数运行现有回测引擎')
        action_layout.addWidget(self.button('fetch', '下载 BaoStock 数据', self.fetch_dialog))
        hint = QtWidgets.QLabel('参数仅用于本次运行，不覆盖原配置。')
        hint.setObjectName('muted')
        hint.setWordWrap(True)
        action_layout.addWidget(hint)
        outer.addWidget(actions)
        return panel

    def _build_center(self):
        panel = QtWidgets.QFrame()
        panel.setObjectName('centerPanel')
        layout = QtWidgets.QVBoxLayout(panel)
        layout.setContentsMargins(10, 10, 10, 8)
        layout.setSpacing(7)

        market = QtWidgets.QFrame()
        market.setObjectName('marketHeader')
        market_layout = QtWidgets.QHBoxLayout(market)
        market_layout.setContentsMargins(14, 10, 14, 10)
        market_layout.setSpacing(12)
        identity = QtWidgets.QVBoxLayout()
        identity.setSpacing(3)
        symbol_row = QtWidgets.QHBoxLayout()
        symbol_row.setSpacing(8)
        self.symbol = QtWidgets.QComboBox()
        self.symbol.setAccessibleName('行情证券')
        self.symbol.setMinimumWidth(130)
        self.symbol.setMaximumWidth(165)
        self.symbol.currentTextChanged.connect(self.update_market)
        self.symbol_meta = QtWidgets.QLabel('日线 · 原价')
        self.symbol_meta.setObjectName('muted')
        symbol_row.addWidget(self.symbol)
        symbol_row.addWidget(self.symbol_meta)
        symbol_row.addStretch(1)
        identity.addLayout(symbol_row)
        price_row = QtWidgets.QHBoxLayout()
        price_row.setSpacing(10)
        self.price_caption = QtWidgets.QLabel('最新价 · CNY')
        self.price_caption.setObjectName('priceCaption')
        self.price_label = QtWidgets.QLabel('—')
        self.price_label.setObjectName('price')
        self.change_label = QtWidgets.QLabel('—')
        self.change_label.setObjectName('change')
        price_row.addWidget(self.price_label)
        price_row.addWidget(self.change_label)
        price_row.addStretch(1)
        price_block = QtWidgets.QVBoxLayout()
        price_block.setContentsMargins(0, 0, 0, 0)
        price_block.setSpacing(0)
        price_block.addWidget(self.price_caption)
        price_block.addLayout(price_row)
        identity.addLayout(price_block)
        self.range_bar = RangeBar()
        identity.addWidget(self.range_bar)
        self.sentiment_badge = QtWidgets.QLabel('舆情 —')
        self.sentiment_badge.setObjectName('sentimentBadge')
        self.sentiment_badge.setToolTip('云端/本地最新股民舆情；在下方「舆情」页查看帖子明细')
        identity.addWidget(self.sentiment_badge)
        market_layout.addLayout(identity, 3)

        stats = QtWidgets.QGridLayout()
        stats.setHorizontalSpacing(8)
        stats.setVerticalSpacing(8)
        self.stat_cards = {}
        for index, (key, title) in enumerate((
            ('high', '区间最高'), ('low', '区间最低'), ('volume', '最新成交量'), ('amount', '最新成交额'),
        )):
            card = MetricCard(title)
            self.stat_cards[key] = card
            stats.addWidget(card, index // 2, index % 2)
        market_layout.addLayout(stats, 2)
        layout.addWidget(market)

        overview = QtWidgets.QWidget()
        overview_layout = QtWidgets.QHBoxLayout(overview)
        overview_layout.setContentsMargins(0, 0, 0, 0)
        overview_layout.setSpacing(10)
        self.result_title = QtWidgets.QLabel('市场概览')
        self.result_title.setObjectName('resultTitle')
        self.context_label = QtWidgets.QLabel('尚无选中结果。载入演示或双击右侧历史记录。')
        self.context_label.setObjectName('muted')
        self.context_label.setWordWrap(True)
        overview_layout.addWidget(self.result_title)
        overview_layout.addWidget(self.context_label, 1)
        layout.addWidget(overview)

        self.summary = QtWidgets.QLabel()
        self.summary.setObjectName('summary')
        self.summary.setTextFormat(Qt.TextFormat.RichText)
        self.summary.setWordWrap(True)
        self.summary.setText(self._summary_html({}))
        layout.addWidget(self.summary)

        splitter = QtWidgets.QSplitter(Qt.Orientation.Vertical)
        chart_card = Card(object_name='chartCard')
        chart_layout = QtWidgets.QVBoxLayout(chart_card)
        chart_layout.setContentsMargins(8, 6, 8, 8)
        chart_layout.setSpacing(3)
        chart_header = QtWidgets.QHBoxLayout()
        chart_header.setContentsMargins(0, 0, 0, 0)
        chart_title = QtWidgets.QLabel('行情图表')
        chart_title.setObjectName('sectionTitle')
        chart_header.addWidget(chart_title)
        chart_hint = QtWidgets.QLabel('日线 · 原价')
        chart_hint.setObjectName('badgeMuted')
        chart_header.addWidget(chart_hint)
        self.chart_legend = QtWidgets.QLabel('—')
        self.chart_legend.setObjectName('legend')
        self.chart_legend.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Preferred
        )
        chart_header.addWidget(self.chart_legend, 1)
        chart_header.addStretch(1)
        chart_layout.addLayout(chart_header)
        self.chart_tabs = QtWidgets.QTabWidget()
        self.chart_tabs.setDocumentMode(True)
        self.chart_tabs.setMinimumHeight(190)
        self.chart_tabs.currentChanged.connect(self._update_chart_legend)
        self.equity_chart = Chart()
        self.chart_tabs.addTab(self.equity_chart, '净值曲线')
        self.market_chart = Chart(True)
        self.chart_tabs.addTab(self.market_chart, '历史行情 · 原价')
        chart_layout.addWidget(self.chart_tabs, 1)
        splitter.addWidget(chart_card)

        details_card = Card()
        details_layout = QtWidgets.QVBoxLayout(details_card)
        details_layout.setContentsMargins(8, 6, 8, 8)
        details_layout.setSpacing(3)
        details_layout.addWidget(self._section_header('交易与账本', 'LEDGER'))
        self.details = QtWidgets.QTabWidget()
        self.details.setDocumentMode(True)
        self.details.setMinimumHeight(190)
        for key, title in (('orders', '委托'), ('fills', '成交'), ('positions', '持仓'),
                           ('equity', '资金'), ('signals', '信号'), ('events', '事件')):
            table = RecordTable()
            table.setAccessibleName(title + '明细')
            self.table_map[key] = table
            self.details.addTab(table, title)
        sentiment_page = QtWidgets.QWidget()
        sentiment_layout = QtWidgets.QVBoxLayout(sentiment_page)
        sentiment_layout.setContentsMargins(8, 4, 8, 4)
        sentiment_layout.setSpacing(4)
        sentiment_head = QtWidgets.QHBoxLayout()
        self.sentiment_summary = QtWidgets.QLabel('舆情尚未同步；运行 sentiment daily 后在此查看。')
        self.sentiment_summary.setObjectName('sentimentSummary')
        self.sentiment_summary.setWordWrap(True)
        sentiment_head.addWidget(self.sentiment_summary, 1)
        sentiment_open = QtWidgets.QPushButton('打开日报')
        sentiment_open.setObjectName('link')
        sentiment_open.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        sentiment_open.clicked.connect(self.open_sentiment_report)
        sentiment_head.addWidget(sentiment_open, 0, Qt.AlignmentFlag.AlignTop)
        sentiment_insights = QtWidgets.QPushButton('分析报告')
        sentiment_insights.setObjectName('link')
        sentiment_insights.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        sentiment_insights.clicked.connect(self.open_sentiment_insights_report)
        sentiment_head.addWidget(sentiment_insights, 0, Qt.AlignmentFlag.AlignTop)
        sentiment_sync = QtWidgets.QPushButton('同步云端')
        sentiment_sync.setObjectName('link')
        sentiment_sync.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        sentiment_sync.clicked.connect(lambda: self.task('sentiment_sync'))
        sentiment_head.addWidget(sentiment_sync, 0, Qt.AlignmentFlag.AlignTop)
        sentiment_layout.addLayout(sentiment_head)
        self.sentiment_table = RecordTable()
        self.sentiment_table.setAccessibleName('舆情明细')
        sentiment_layout.addWidget(self.sentiment_table, 1)
        self.details.addTab(sentiment_page, '舆情')
        analysis_page = QtWidgets.QWidget()
        analysis_layout = QtWidgets.QVBoxLayout(analysis_page)
        analysis_layout.setContentsMargins(8, 4, 8, 4)
        self.analysis_view = QtWidgets.QPlainTextEdit()
        self.analysis_view.setObjectName('analysis')
        self.analysis_view.setReadOnly(True)
        self.analysis_view.setPlaceholderText('运行回测后显示收益、风险、基准比较和交易质量的自动分析。')
        analysis_layout.addWidget(self.analysis_view)
        self.details.addTab(analysis_page, '分析')
        paper_page = QtWidgets.QWidget()
        paper_layout = QtWidgets.QVBoxLayout(paper_page)
        paper_layout.setContentsMargins(8, 4, 8, 4)
        paper_layout.setSpacing(4)
        paper_head = QtWidgets.QHBoxLayout()
        self.paper_summary = QtWidgets.QLabel('模拟盘尚未载入；切换到本页自动读取本地模拟账本。')
        self.paper_summary.setObjectName('sentimentSummary')
        self.paper_summary.setWordWrap(True)
        paper_head.addWidget(self.paper_summary, 1)
        self.paper_refresh = QtWidgets.QPushButton('刷新')
        self.paper_refresh.setObjectName('link')
        self.paper_refresh.clicked.connect(lambda: self.task('paper_status'))
        paper_head.addWidget(self.paper_refresh, 0, Qt.AlignmentFlag.AlignTop)
        self.paper_advance = QtWidgets.QPushButton('下一交易日')
        self.paper_advance.setObjectName('link')
        self.paper_advance.clicked.connect(lambda: self.task('paper_advance'))
        paper_head.addWidget(self.paper_advance, 0, Qt.AlignmentFlag.AlignTop)
        self.paper_report_button = QtWidgets.QPushButton('周/月分析')
        self.paper_report_button.setObjectName('link')
        self.paper_report_button.clicked.connect(lambda: self.task('paper_report'))
        paper_head.addWidget(self.paper_report_button, 0, Qt.AlignmentFlag.AlignTop)
        paper_layout.addLayout(paper_head)
        ticket = QtWidgets.QHBoxLayout()
        ticket.setSpacing(6)
        self.paper_symbol = QtWidgets.QComboBox()
        self.paper_symbol.setMinimumWidth(110)
        self.paper_symbol.currentTextChanged.connect(self._refresh_paper_price)
        self.paper_side = QtWidgets.QComboBox()
        self.paper_side.addItem('买入', 'BUY')
        self.paper_side.addItem('卖出', 'SELL')
        self.paper_quantity = QtWidgets.QSpinBox()
        self.paper_quantity.setRange(100, 10_000_000)
        self.paper_quantity.setSingleStep(100)
        self.paper_quantity.setValue(100)
        self.paper_quantity.setPrefix('数量 ')
        self.paper_price = QtWidgets.QDoubleSpinBox()
        self.paper_price.setRange(0.001, 1_000_000)
        self.paper_price.setDecimals(3)
        self.paper_price.setPrefix('限价 ')
        self.paper_submit_button = QtWidgets.QPushButton('提交模拟单')
        self.paper_submit_button.setObjectName('primary')
        self.paper_submit_button.clicked.connect(self.submit_paper_order)
        self.paper_cancel_button = QtWidgets.QPushButton('撤销选中')
        self.paper_cancel_button.setObjectName('link')
        self.paper_cancel_button.clicked.connect(self.cancel_paper_order)
        for widget in (self.paper_symbol, self.paper_side, self.paper_quantity,
                       self.paper_price, self.paper_submit_button, self.paper_cancel_button):
            ticket.addWidget(widget)
        ticket.addStretch(1)
        paper_layout.addLayout(ticket)
        self.paper_empty = QtWidgets.QLabel(
            '暂无委托。选择证券、数量和限价后提交模拟单；点“下一交易日”按次日开盘撮合并结算 T+1。'
        )
        self.paper_empty.setObjectName('muted')
        self.paper_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.paper_empty.setWordWrap(True)
        paper_layout.addWidget(self.paper_empty, 1)
        self.paper_table = RecordTable()
        self.paper_table.setAccessibleName('模拟盘委托')
        self.paper_table.setMinimumHeight(70)
        self.paper_table.setVisible(False)
        paper_layout.addWidget(self.paper_table, 1)
        self.paper_tab_index = self.details.addTab(paper_page, '模拟盘')
        self.details.currentChanged.connect(self._on_details_changed)
        self.log = QtWidgets.QPlainTextEdit()
        self.log.setObjectName('log')
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(600)
        self.details.addTab(self.log, '日志')
        details_layout.addWidget(self.details, 1)
        splitter.addWidget(details_card)
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([350, 225])
        layout.addWidget(splitter, 1)
        return panel

    def _build_right(self):
        panel = QtWidgets.QFrame()
        panel.setObjectName('rightPanel')
        panel.setMinimumWidth(260)
        panel.setMaximumWidth(320)
        layout = QtWidgets.QVBoxLayout(panel)
        layout.setContentsMargins(10, 10, 10, 8)
        layout.setSpacing(10)

        watch_card = Card()
        watch_layout = QtWidgets.QVBoxLayout(watch_card)
        watch_layout.setContentsMargins(10, 10, 10, 10)
        watch_layout.setSpacing(6)
        watch_header = QtWidgets.QHBoxLayout()
        watch_header.setContentsMargins(0, 0, 0, 0)
        watch_title = QtWidgets.QLabel('自选行情')
        watch_title.setObjectName('sectionTitle')
        watch_header.addWidget(watch_title)
        watch_header.addStretch(1)
        self.watchlist_count = QtWidgets.QLabel('0 个')
        self.watchlist_count.setObjectName('badgeMuted')
        watch_header.addWidget(self.watchlist_count)
        watch_layout.addLayout(watch_header)
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText('搜索交易对')
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.filter_watchlist)
        watch_layout.addWidget(self.search)
        self.watchlist = QtWidgets.QTreeWidget()
        self.watchlist.setObjectName('watchlist')
        self.watchlist.setHeaderLabels(['交易对', '最新价', '涨跌'])
        self.watchlist.setRootIsDecorated(False)
        self.watchlist.setIndentation(0)
        self.watchlist.setAlternatingRowColors(False)
        self.watchlist.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        for column in range(3):
            self.watchlist.header().setSectionResizeMode(column, QtWidgets.QHeaderView.ResizeMode.Fixed)
        self.watchlist.setColumnWidth(0, 76)
        self.watchlist.setColumnWidth(1, 58)
        self.watchlist.setColumnWidth(2, 68)
        self.watchlist.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.watchlist.itemClicked.connect(self._watch_clicked)
        watch_layout.addWidget(self.watchlist, 1)
        layout.addWidget(watch_card, 2)

        history_card = Card()
        history_layout = QtWidgets.QVBoxLayout(history_card)
        history_layout.setContentsMargins(10, 10, 10, 10)
        history_layout.setSpacing(6)
        history_layout.addWidget(self._section_header('运行记录', '双击查看'))
        self.history = QtWidgets.QTreeWidget()
        self.history.setObjectName('history')
        self.history.setHeaderLabels(['策略 / 运行', '期末权益'])
        self.history.setRootIsDecorated(False)
        self.history.setIndentation(0)
        self.history.setAlternatingRowColors(False)
        self.history.header().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.history.header().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.history.itemDoubleClicked.connect(self.load_history)
        history_layout.addWidget(self.history, 1)
        layout.addWidget(history_card, 3)

        health_card = Card()
        health_layout = QtWidgets.QVBoxLayout(health_card)
        health_layout.setContentsMargins(10, 10, 10, 10)
        health_layout.setSpacing(6)
        health_layout.addWidget(self._section_header('系统状态', 'LOCAL'))
        self.health = QtWidgets.QLabel('正在读取本地状态…')
        self.health.setWordWrap(True)
        self.health.setObjectName('health')
        self.health.setTextFormat(Qt.TextFormat.RichText)
        health_layout.addWidget(self.health)
        self.row_note = QtWidgets.QLabel('明细表最多显示 2,000 行。完整数据保存在运行目录。')
        self.row_note.setObjectName('faint')
        self.row_note.setWordWrap(True)
        health_layout.addWidget(self.row_note)
        layout.addWidget(health_card, 0)
        return panel

    def _build_statusbar(self):
        self.status = self.statusBar()
        self.status.showMessage('就绪。首次使用请点击「载入演示」。')
        self.progress = QtWidgets.QProgressBar()
        self.progress.setFixedWidth(150)
        self.progress.setRange(0, 0)
        self.progress.hide()
        self.status.addPermanentWidget(self.progress)
        self.status_mode = QtWidgets.QLabel('模式 REPLAY')
        self.status.addPermanentWidget(self.status_mode)
        self.status_source = QtWidgets.QLabel('数据源 —')
        self.status.addPermanentWidget(self.status_source)
        self.status_dot = QtWidgets.QLabel('●')
        self.status_dot.setObjectName('statusDot')
        self.status.addPermanentWidget(self.status_dot)

    def _nav_clicked(self, key):
        self.nav_buttons[key].setChecked(True)
        if key == 'market':
            self.chart_tabs.setCurrentIndex(1)
            self.symbol.setFocus()
        elif key == 'backtest':
            self.chart_tabs.setCurrentIndex(0)
            self.cash.setFocus()
        elif key == 'data':
            self.research_scroll.ensureWidgetVisible(self.snapshot)
            self.snapshot.setFocus()
        else:
            self.history.setFocus()

    def _set_config_file(self, path):
        self.config_file = Path(path)
        try:
            display = self.config_file.resolve().relative_to(self.root.resolve()).as_posix()
        except ValueError:
            display = str(self.config_file)
        self.config_path.setText(display)
        self.config_path.setToolTip(str(self.config_file))

    def append_log(self, text):
        self.log.appendPlainText(datetime.now().strftime('%H:%M:%S') + '  ' + text)

    def request(self):
        return {
            'root': str(self.root),
            'config': str(self.config_file),
            'snapshot': self.snapshot.currentData() or 'demo',
        }

    def select_snapshot(self):
        self._market_refresh_requested = True
        self.task('status')

    def set_busy(self, busy):
        for key, button in self.buttons.items():
            button.setEnabled(not busy and (key != 'report' or bool(self.current_run)))
        for widget in (self.strategy, self.snapshot, self.cash, self.fraction, self.rebalance,
                       self.history, self.symbol, self.search, self.watchlist):
            widget.setEnabled(not busy)
        for widget in (getattr(self, 'paper_refresh', None), getattr(self, 'paper_advance', None),
                       getattr(self, 'paper_report_button', None),
                       getattr(self, 'paper_symbol', None), getattr(self, 'paper_side', None),
                       getattr(self, 'paper_quantity', None), getattr(self, 'paper_price', None),
                       getattr(self, 'paper_submit_button', None), getattr(self, 'paper_cancel_button', None)):
            if widget is not None:
                widget.setEnabled(not busy)
        self.progress.setVisible(busy)

    def task(self, action, extra=None):
        if self.process is not None:
            return
        python = self.root / '.venv/Scripts/python.exe'
        if not python.exists():
            self.show_error('项目计算环境缺失，请检查 .venv/Scripts/python.exe。')
            return
        request = self.request()
        request.update(extra or {})
        directory = self.root / 'local/gui/requests'
        directory.mkdir(parents=True, exist_ok=True)
        self.request_file = directory / (uuid.uuid4().hex + '.json')
        self.request_file.write_text(json.dumps(request, ensure_ascii=False), encoding='utf-8')
        process = QtCore.QProcess(self)
        self.process = process
        self.action = action
        self.stdout = bytearray()
        self.stderr = bytearray()
        env = QtCore.QProcessEnvironment.systemEnvironment()
        env.insert('PYTHONUTF8', '1')
        env.insert('PYTHONPATH', str(self.root / 'src'))
        process.setProcessEnvironment(env)
        process.setWorkingDirectory(str(self.root))
        process.setProgram(str(python))
        process.setArguments(['-m', 'personal_quant.gui_bridge', action, '--request', str(self.request_file)])
        process.readyReadStandardOutput.connect(lambda: self.stdout.extend(bytes(process.readAllStandardOutput())))
        process.readyReadStandardError.connect(lambda: self.stderr.extend(bytes(process.readAllStandardError())))
        process.finished.connect(self.finished)
        process.errorOccurred.connect(self.process_error)
        self.timer = QtCore.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.timeout)
        self.timer.start(120000)
        self.set_busy(True)
        self.status.showMessage('正在执行：' + action + ' …')
        self.append_log('开始 ' + action)
        process.start()

    def process_error(self, error):
        if error == QtCore.QProcess.ProcessError.FailedToStart:
            message = self.process.errorString() if self.process else '启动失败'
            self.cleanup()
            self.show_error(message)

    def timeout(self):
        if self.process:
            self.append_log('操作超过 120 秒，终止当前工作进程。')
            self.process.kill()

    def cleanup(self):
        if hasattr(self, 'timer'):
            self.timer.stop()
            self.timer.deleteLater()
        process = self.process
        self.process = None
        if process:
            process.deleteLater()
        self.set_busy(False)

    def finished(self, code, status):
        action = self.action
        raw = bytes(self.stdout).decode('utf-8', errors='replace')
        err = bytes(self.stderr).decode('utf-8', errors='replace')
        self.cleanup()
        try:
            envelope = json.loads(raw)
            if code or not envelope.get('ok'):
                message = envelope.get('message', envelope.get('error', err or '操作失败'))
                if envelope.get('payload') is not None:
                    detail = json.dumps(envelope['payload'], ensure_ascii=False, indent=2)
                    self.append_log('质量明细：\n' + detail)
                    message += '\n\n质量明细：\n' + detail[:5000]
                raise ValueError(message)
            payload = envelope['payload']
            if action in {'status', 'import'}:
                if action == 'import':
                    self._market_refresh_requested = True
                self.apply_status(payload)
            elif action in {'demo', 'run', 'load_run'}:
                self.apply_result(payload)
            elif action == 'validate':
                self.append_log(json.dumps(payload, ensure_ascii=False))
                self.show_message('数据校验', '校验结果：' + str(payload.get('status', '完成')) + '\n' + json.dumps(payload, ensure_ascii=False, indent=2)[:5000])
            elif action == 'fetch':
                self.show_message('下载完成', '数据已归档，尚未自动发布。\n' + json.dumps(payload, ensure_ascii=False, indent=2)[:5000])
            elif action == 'sentiment_sync':
                self.append_log('云端舆情同步：' + json.dumps(payload, ensure_ascii=False))
                QtCore.QTimer.singleShot(50, lambda: self.task('status'))
            elif action.startswith('paper_'):
                self.append_log('模拟盘：' + action + ' ' + json.dumps(payload, ensure_ascii=False)[:600])
                if action in {'paper_submit', 'paper_cancel', 'paper_report'}:
                    if action == 'paper_report':
                        self._open_paper_report(payload.get('latest_report'))
                    self._paper_loaded = True
                    QtCore.QTimer.singleShot(50, lambda: self.task('paper_status'))
                else:
                    self._update_paper(payload)
            self.status.showMessage('已完成：' + action)
            self.append_log('完成 ' + action)
            if action in {'run', 'demo', 'import'}:
                QtCore.QTimer.singleShot(50, lambda: self.task('status'))
        except (ValueError, KeyError, TypeError) as exc:
            self.show_error(str(exc) + (('\n' + err[:1200]) if err else ''))

    def apply_status(self, payload):
        self.sentiment_data = payload.get('sentiment') or {}
        selected = payload.get('selected_snapshot') or self.snapshot.currentData()
        self.snapshot.clear()
        selected_index = -1
        for snap in payload.get('snapshots', []):
            identifier = snap.get('alias') or snap['id']
            self.snapshot.addItem(f"{identifier[:16]} · {snap.get('row_count', 0)} 条", identifier)
            if selected in [snap['id'], snap.get('alias'), *snap.get('aliases', [])]:
                selected_index = self.snapshot.count() - 1
        if selected_index >= 0:
            self.snapshot.setCurrentIndex(selected_index)
        if payload.get('snapshots'):
            snap = next(
                (s for s in payload['snapshots'] if self.snapshot.currentData() in (s['id'], s.get('alias'))),
                payload['snapshots'][0],
            )
            self.range_label.setText(
                f"{snap.get('date_start', '')} → {snap.get('date_end', '')}\n"
                f"{snap.get('source', '')} · {snap.get('row_count', 0)} 条行情"
            )
            self.notice.setText(
                '合成演示数据 · 仅供验收'
                if snap.get('synthetic')
                else '外部数据 · 以校验记录为准'
            )
        else:
            self.range_label.setText('尚无已发布快照')
            self.notice.setText('尚未载入数据。点击「载入演示」或导入规范 CSV。')
        cfg = payload.get('config', {})
        if getattr(self, '_applied_config', None) != str(self.config_file):
            self.cash.setValue(float(cfg.get('initial_cash', 10000)))
            self.fraction.setValue(round(float(cfg.get('invest_fraction', .8)) * 100))
            self.rebalance.setValue(int(cfg.get('rebalance_days', 1)))
            self._applied_config = str(self.config_file)
        self.history.clear()
        for run in payload.get('runs', []):
            strategy = next((k for k, v in STRATEGIES.items() if v == run.get('strategy')), run.get('strategy', '未知策略'))
            item = QtWidgets.QTreeWidgetItem([strategy + '\n' + run['id'][:12], str(run.get('final_equity', '—'))])
            item.setData(0, Qt.ItemDataRole.UserRole, run.get('directory'))
            item.setToolTip(0, run['id'])
            self.history.addTopLevelItem(item)
        if not self.current_run or getattr(self, '_market_refresh_requested', False):
            self.set_bars(payload.get('bars', []))
            self.chart_tabs.setTabText(1, '当前快照 · 原价')
            if getattr(self, '_market_refresh_requested', False):
                self.chart_tabs.setCurrentIndex(1)
            self._market_refresh_requested = False
        health = payload.get('health', {})
        state = {'ready': '就绪', 'degraded': '有待处理问题', 'empty': '尚无快照'}.get(health.get('status'), '待检查')
        dot = {'ready': GREEN, 'degraded': YELLOW, 'empty': MUTED}.get(health.get('status'), MUTED)
        mode = str(health.get('mode', 'replay')).upper()
        source = str(health.get('source', '—'))
        self.mode_badge.setText(f'{mode} · 离线')
        self.status_mode.setText('模式 ' + mode)
        self.status_source.setText('数据源 ' + source)
        self.gateway_badge.setText('网关未加载')
        self.health.setText(
            f'<span style="color:{dot}">●</span> 本地状态：{state}<br>'
            f'<span style="color:{MUTED}">快照</span> {health.get("snapshot_count", 0)} 份'
            f'&nbsp;&nbsp;&nbsp;<span style="color:{MUTED}">历史运行</span> {health.get("run_count", 0)} 次<br>'
            f'<span style="color:{MUTED}">数据源</span> {source}<br>'
            f'<span style="color:{MUTED}">生产交易通道</span> 未加载'
            + (
                f'<br><span style="color:{YELLOW}">新数据发布已阻断；旧快照仅供历史复算。</span>'
                if health.get('new_signals_blocked') else ''
            )
        )
        self.buttons['run'].setEnabled(self.snapshot.count() > 0)
        self._update_sentiment()

    def _update_sentiment(self):
        if not hasattr(self, 'sentiment_badge'):
            return
        data = self.sentiment_data or {}
        symbol = self.symbol.currentText()
        entry = (data.get('symbols') or {}).get(symbol) or {}
        if entry and entry.get('status') != 'no_data':
            score = float(entry.get('score') or 0)
            tone = 'up' if score >= .18 else 'down' if score <= -.18 else ''
            self.sentiment_badge.setText(
                f"舆情 {score:+.2f} · {entry.get('mentions', 0)} 帖 · {entry.get('label', '中性')}"
            )
        else:
            tone = ''
            if data.get('status') == 'error':
                self.sentiment_badge.setText('舆情 读取失败')
            elif entry:
                self.sentiment_badge.setText('舆情 暂无当日帖子')
            else:
                self.sentiment_badge.setText('舆情 —')
        self.sentiment_badge.setProperty('tone', tone)
        repolish(self.sentiment_badge)
        if not hasattr(self, 'sentiment_table'):
            return
        if entry:
            date = data.get('date', '')
            self.sentiment_summary.setText(
                f"{date} · 帖子 {entry.get('mentions', 0)} · 作者 {entry.get('unique_authors', 0)} · "
                f"热度 {entry.get('heat', 0)} · 置信度 {entry.get('confidence', '低')} · "
                f"看多 {entry.get('bullish', 0)} / 看空 {entry.get('bearish', 0)} · "
                f"清洗剔除 {entry.get('cleaning_removed', 0)} · "
                f"质量 {(data.get('insights') or {}).get('grade') or '-'}"
            )
            rows = []
            for post in entry.get('top_posts') or []:
                published = str(post.get('published_at', ''))
                rows.append({
                    'published_at': published[5:16].replace('T', ' ') if len(published) >= 16 else published,
                    'source': SENTIMENT_SOURCES.get(post.get('source'), post.get('source', '')),
                    'author': post.get('author', ''),
                    'title': post.get('title', ''),
                    'sentiment': f"{float(post.get('score') or 0):+.2f} {post.get('label', '')}",
                    'reads': post.get('reads', 0),
                    'comments': post.get('comments', 0),
                })
            self.sentiment_table.display(
                rows, preferred=['published_at', 'source', 'author', 'title', 'sentiment', 'reads', 'comments']
            )
            for column, width in ((0, 100), (1, 104), (2, 90), (3, 230), (4, 104), (5, 54), (6, 54)):
                if column < self.sentiment_table.columnCount():
                    self.sentiment_table.setColumnWidth(column, width)
        else:
            if data.get('status') == 'error':
                self.sentiment_summary.setText('舆情数据读取失败：' + str(data.get('message', '')))
            elif data.get('date'):
                self.sentiment_summary.setText(f"{data['date']} · 该证券当日没有可分析帖子")
            else:
                self.sentiment_summary.setText('舆情尚未同步；运行 sentiment daily --allow-network 后在此查看。')
            self.sentiment_table.display([])

    def _on_details_changed(self, index):
        if index == getattr(self, 'paper_tab_index', -1) and not getattr(self, '_paper_loaded', False):
            self._paper_loaded = True
            self.task('paper_status')

    def _refresh_paper_price(self, *_):
        if not hasattr(self, 'paper_symbol'):
            return
        symbol = self.paper_symbol.currentText()
        rows = self._selected_rows() if symbol == self.symbol.currentText() else sorted(
            [row for row in self.bars if row['instrument_id'] == symbol],
            key=lambda row: row['trade_date'],
        )
        if rows:
            self.paper_price.setValue(float(rows[-1]['close']))

    def submit_paper_order(self):
        if not self.paper_symbol.currentText():
            self.show_message('模拟盘', '当前快照没有可交易证券。')
            return
        self.task('paper_submit', {
            'side': self.paper_side.currentData(),
            'instrument': self.paper_symbol.currentText(),
            'quantity': int(self.paper_quantity.value()),
            'limit_price': f'{self.paper_price.value():.3f}',
        })

    def cancel_paper_order(self):
        row = self.paper_table.currentRow()
        if row < 0:
            self.show_message('模拟盘', '先在委托表中选择一笔可撤销委托。')
            return
        item = self.paper_table.item(row, 0)
        order_id = item.data(Qt.ItemDataRole.UserRole) if item else None
        if not order_id and row < len(self.paper_table.rows):
            order_id = self.paper_table.rows[row].get('order_id')
        if order_id:
            self.task('paper_cancel', {'order_id': order_id})

    def _update_paper(self, payload):
        self.paper_data = payload or {}
        data = self.paper_data
        if data.get('status') == 'end_of_data':
            self.paper_summary.setText(f"模拟盘 {data.get('date', '')} · {data.get('message', '已到快照末尾')}")
            self.paper_table.display([])
            self.paper_table.setVisible(False)
            self.paper_empty.setVisible(True)
            return
        equity = data.get('equity')
        cash = data.get('cash')
        positions = data.get('positions') or []
        periods = data.get('periods') or {}

        def _period(name):
            item = periods.get(name) or {}
            if not item:
                return '—'
            return f"{item.get('period', '')} {float(item.get('return') or 0) * 100:+.2f}%"

        self.paper_summary.setText(
            f"会话 {data.get('session', 'default')} · {data.get('date', '—')} · "
            f"权益 {float(equity):,.2f} · 现金 {float(cash):,.2f} · "
            f"持仓 {len(positions)} 只 · 委托 {len(data.get('orders') or [])} 笔 · "
            f"费用 {data.get('fees', '—')} · "
            f"周 {_period('last_week')} · 月 {_period('last_month')} · "
            f"下一交易日 {data.get('next_date') or '已到末尾'}"
        )
        rows = []
        for order in data.get('orders') or []:
            rows.append({
                'order_id': str(order.get('order_id', ''))[:18],
                'instrument_id': order.get('instrument_id'),
                'side': order.get('side'),
                'quantity': order.get('quantity'),
                'filled_quantity': order.get('filled_quantity'),
                'limit_price': order.get('limit_price'),
                'status': order.get('status'),
                'reason': order.get('reason') or '',
            })
        self.paper_table.display(
            rows, preferred=['order_id', 'instrument_id', 'side', 'quantity',
                             'filled_quantity', 'limit_price', 'status', 'reason'],
        )
        self.paper_table.setVisible(bool(rows))
        self.paper_empty.setVisible(not rows)
        for index, order in enumerate(data.get('orders') or []):
            if index < self.paper_table.rowCount():
                item = self.paper_table.item(index, 0)
                if item is not None:
                    item.setData(Qt.ItemDataRole.UserRole, order.get('order_id'))
        for column, width in ((0, 150), (1, 100), (2, 54), (3, 62),
                              (4, 62), (5, 72), (6, 84), (7, 150)):
            if column < self.paper_table.columnCount():
                self.paper_table.setColumnWidth(column, width)

    def set_bars(self, bars):
        self.bars = bars
        old = self.symbol.currentText()
        symbols = sorted({r['instrument_id'] for r in bars})
        self.symbol.blockSignals(True)
        self.symbol.clear()
        self.symbol.addItems(symbols)
        index = self.symbol.findText(old)
        if index >= 0:
            self.symbol.setCurrentIndex(index)
        elif symbols:
            self.symbol.setCurrentIndex(symbols.index(self._most_active_symbol(symbols)))
        self.symbol.blockSignals(False)
        if hasattr(self, 'paper_symbol'):
            paper_old = self.paper_symbol.currentText()
            self.paper_symbol.blockSignals(True)
            self.paper_symbol.clear()
            self.paper_symbol.addItems(symbols)
            paper_index = self.paper_symbol.findText(paper_old)
            self.paper_symbol.setCurrentIndex(paper_index if paper_index >= 0 else 0)
            self.paper_symbol.blockSignals(False)
            self._refresh_paper_price()
        self._refresh_watchlist()
        self.update_market()

    def _most_active_symbol(self, symbols):
        best = symbols[0]
        best_range = -1.0
        for symbol in symbols:
            rows = [row for row in self.bars if row['instrument_id'] == symbol]
            if not rows:
                continue
            span = max(float(row['high']) for row in rows) - min(float(row['low']) for row in rows)
            if span > best_range:
                best, best_range = symbol, span
        return best

    def _refresh_watchlist(self):
        self.watchlist.clear()
        grouped = {}
        for row in self.bars:
            grouped.setdefault(row['instrument_id'], []).append(row)
        for symbol in sorted(grouped):
            rows = sorted(grouped[symbol], key=lambda row: row['trade_date'])
            last = float(rows[-1]['close'])
            previous = float(rows[-2]['close']) if len(rows) > 1 else last
            change = (last / previous - 1) if previous else 0
            display = symbol.split('.')[-1]
            arrow = '▲' if change > 0 else '▼' if change < 0 else '·'
            tone = GREEN if change > 0 else RED if change < 0 else MUTED
            item = QtWidgets.QTreeWidgetItem([display, f'{last:,.3f}', f'{arrow} {change:+.2%}'])
            item.setData(0, Qt.ItemDataRole.UserRole, symbol)
            item.setToolTip(
                0,
                f"{symbol} · {rows[0]['trade_date']} → {rows[-1]['trade_date']} · {len(rows)} 个会话",
            )
            item.setTextAlignment(1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            item.setTextAlignment(2, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            item.setForeground(1, QtGui.QColor(TEXT))
            item.setForeground(2, QtGui.QColor(tone))
            bold = item.font(0)
            bold.setWeight(QtGui.QFont.Weight.DemiBold)
            item.setFont(0, bold)
            self.watchlist.addTopLevelItem(item)
        for index in range(self.watchlist.topLevelItemCount()):
            item = self.watchlist.topLevelItem(index)
            if item.data(0, Qt.ItemDataRole.UserRole) == self.symbol.currentText():
                self.watchlist.setCurrentItem(item)
                break
        self.watchlist_count.setText(f'{len(grouped)} 个')
        self.filter_watchlist()

    def filter_watchlist(self, *_):
        text = self.search.text().strip().upper()
        for index in range(self.watchlist.topLevelItemCount()):
            item = self.watchlist.topLevelItem(index)
            haystack = f"{item.text(0)} {item.data(0, Qt.ItemDataRole.UserRole)}".upper()
            item.setHidden(bool(text) and text not in haystack)

    def _watch_clicked(self, item, column):
        symbol = item.data(0, Qt.ItemDataRole.UserRole)
        if not symbol:
            return
        index = self.symbol.findText(symbol)
        if index >= 0 and index != self.symbol.currentIndex():
            self.symbol.setCurrentIndex(index)
        else:
            self.update_market()

    def _selected_rows(self):
        symbol = self.symbol.currentText()
        return sorted(
            [row for row in self.bars if row['instrument_id'] == symbol],
            key=lambda row: row['trade_date'],
        )

    def update_market(self):
        rows = self._selected_rows()
        self.market_chart.set_rows(rows)
        self._update_market_header(rows)
        self._update_chart_legend()
        self._update_sentiment()

    def _update_chart_legend(self, *_):
        if self.chart_tabs.currentIndex() == 1:
            rows = self._selected_rows()
            if not rows:
                self.chart_legend.setText('等待快照行情')
                return
            last = rows[-1]
            self.chart_legend.setText(
                f"开 {float(last['open']):,.3f}   高 {float(last['high']):,.3f}   "
                f"低 {float(last['low']):,.3f}   收 {float(last['close']):,.3f}   "
                f"量 {self._compact(last.get('volume', 0))}"
            )
        else:
            rows = self.equity_chart.rows
            if not rows:
                self.chart_legend.setText('载入演示后显示运行净值')
                return
            self.chart_legend.setText(
                f'{len(rows)} 个会话   ·   最新权益 '
                f"{float(rows[-1].get('equity', 0)):,.2f} 元"
            )

    @staticmethod
    def _compact(value):
        try:
            number = float(value)
        except (TypeError, ValueError):
            return '—'
        if abs(number) >= 1e8:
            return f'{number / 1e8:.2f} 亿'
        if abs(number) >= 1e4:
            return f'{number / 1e4:.2f} 万'
        return f'{number:,.0f}'

    def _update_market_header(self, rows):
        if not rows:
            self.price_label.setText('—')
            self.change_label.setText('—')
            self.change_label.setProperty('tone', '')
            self.price_label.setProperty('tone', '')
            self.symbol_meta.setText('日线 · 原价')
            self.range_bar.clear()
            for card in self.stat_cards.values():
                card.set_value('—')
            repolish(self.change_label)
            repolish(self.price_label)
            return
        last = float(rows[-1]['close'])
        previous = float(rows[-2]['close']) if len(rows) > 1 else last
        change = (last / previous - 1) if previous else 0
        difference = last - previous
        tone = 'up' if change > 0 else 'down' if change < 0 else ''
        arrow = '▲' if change > 0 else '▼' if change < 0 else '·'
        self.price_label.setText(f'{last:,.3f}')
        self.price_label.setProperty('tone', tone)
        self.change_label.setText(f'{arrow} {change:+.2%}   {difference:+.3f}')
        self.change_label.setProperty('tone', tone)
        self.symbol_meta.setText(f'日线 · 原价 · {len(rows)} 个会话')
        self.stat_cards['high'].set_value(
            f"{max(float(row['high']) for row in rows):,.3f}", f'{len(rows)} 个会话'
        )
        self.stat_cards['low'].set_value(
            f"{min(float(row['low']) for row in rows):,.3f}", f'{len(rows)} 个会话'
        )
        self.stat_cards['volume'].set_value(self._compact(rows[-1].get('volume', 0)), '最新交易日')
        self.stat_cards['amount'].set_value(self._compact(rows[-1].get('amount', 0)), 'CNY')
        self.range_bar.set_range(
            min(float(row['low']) for row in rows),
            max(float(row['high']) for row in rows),
            last,
        )
        repolish(self.change_label)
        repolish(self.price_label)

    def _summary_html(self, summary):
        money = lambda value: f'{float(value):,.2f}' if value is not None else '—'
        percent = lambda value: f'{float(value):.2%}' if value is not None else '—'
        number = lambda value: f'{float(value):.2f}' if value is not None else '—'
        change = summary.get('total_return')
        annual = summary.get('annualized_return')
        benchmark = summary.get('benchmark_return')
        alpha = summary.get('alpha')
        tone = GREEN if change is not None and float(change) >= 0 else RED if change is not None else MUTED
        drawdown = summary.get('max_drawdown')
        rows = (
            (
                ('总权益 / CNY', money(summary.get('final_equity')), TEXT, '14pt'),
                ('累计收益率', percent(change), tone, '11pt'),
                ('年化收益', percent(annual), tone if annual is not None else MUTED, '11pt'),
                ('最大回撤', percent(drawdown), RED if drawdown is not None else MUTED, '11pt'),
            ),
            (
                ('夏普比率', number(summary.get('sharpe')), TEXT, '11pt'),
                ('索提诺', number(summary.get('sortino')), TEXT, '11pt'),
                ('基准收益', percent(benchmark), GREEN if benchmark is not None and float(benchmark) >= 0 else RED if benchmark is not None else MUTED, '11pt'),
                ('Alpha', percent(alpha), GREEN if alpha is not None and float(alpha) >= 0 else RED if alpha is not None else MUTED, '11pt'),
            ),
        )
        body = ''.join(
            '<tr>' + ''.join(
                f'<td style="padding-right:26px">'
                f'<span style="color:{MUTED};font-size:8pt">{label}</span><br>'
                f'<span style="color:{color};font-size:{size};font-weight:700">{value}</span>'
                f'</td>'
                for label, value, color, size in cells
            ) + '</tr>'
            for cells in rows
        )
        return f'<table cellspacing="0" cellpadding="0">{body}</table>'

    def apply_result(self, payload):
        self.current_run = payload['run']
        summary = self.current_run['summary']
        tables = payload['tables']
        index = self.strategy.findData(summary.get('strategy'))
        if index >= 0:
            self.strategy.setCurrentIndex(index)
        config = payload.get('config', {})
        self.cash.setValue(float(summary.get('initial_cash', self.cash.value())))
        if config.get('strategy'):
            self.fraction.setValue(round(float(config['strategy'].get('invest_fraction', .8)) * 100))
            self.rebalance.setValue(int(config['strategy'].get('rebalance_days', 1)))
        for key, table in self.table_map.items():
            table.display(tables.get(key, []))
        self.equity_chart.set_rows(tables.get('equity', []))
        self.set_bars(payload.get('bars', []))
        self.chart_tabs.setTabText(1, '本次回测行情 · 原价')
        strategy_name = next((k for k, v in STRATEGIES.items() if v == summary.get('strategy')), summary.get('strategy', '回测结果'))
        self.result_title.setText(f'{strategy_name} · 回测概览')
        self.summary.setText(self._summary_html(summary))
        analysis = summary.get('analysis') or []
        self.analysis_view.setPlainText('\n'.join('· ' + str(item) for item in analysis))
        sharpe = summary.get('sharpe')
        context = (
            '运行 ' + self.current_run['run_id'] + '   |   '
            + str(summary.get('trading_days', '—')) + ' 个会话   |   '
            + str(summary.get('fill_count', len(tables.get('fills', [])))) + ' 笔成交   |   '
            + ('夏普 ' + format(float(sharpe), '.2f') if sharpe is not None else '夏普 —')
        )
        if summary.get('benchmark_return') is not None:
            context += '   |   基准 ' + format(float(summary['benchmark_return']), '.2%')
        self.context_label.setText(context)
        self.buttons['report'].setEnabled(True)
        self.chart_tabs.setCurrentIndex(0)
        self._update_chart_legend()
        self.nav_buttons['backtest'].setChecked(True)
        self._market_refresh_requested = False
        self.append_log('结果已载入：' + self.current_run['run_id'])
        self.status.showMessage('已载入回测结果。可调整左侧参数再次运行，或切换下方明细。')

    def run_backtest(self):
        self.task('run', {
            'strategy': self.strategy.currentData(),
            'initial_cash': str(self.cash.value()),
            'invest_fraction': str(self.fraction.value() / 100),
            'rebalance_days': self.rebalance.value(),
        })

    def import_csv(self):
        file, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, '选择规范行情 CSV', str(self.root / 'tests/fixtures'), 'CSV (*.csv)'
        )
        if file:
            self.task('import', {'file': file})

    def select_config(self):
        file, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, '选择研究配置', str(self.root / 'configs'), 'TOML (*.toml)'
        )
        if file:
            self._set_config_file(file)
            self.select_snapshot()

    def load_history(self, item, column):
        if item.data(0, Qt.ItemDataRole.UserRole):
            self.task('load_run', {'directory': item.data(0, Qt.ItemDataRole.UserRole)})

    def open_report(self):
        if self.current_run:
            path = Path(self.current_run['report'])
            if path.exists():
                QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(path)))
            else:
                self.show_error('报告文件已移动，请重新运行回测。')

    def _open_paper_report(self, relative):
        if not relative:
            self.show_message('周/月分析', '尚未生成模拟盘分析报告。')
            return
        path = Path(relative)
        if not path.is_absolute():
            path = self.root / path
        if path.exists():
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(path)))
        else:
            self.show_message('周/月分析', '分析报告文件不存在，请重新生成。')

    def open_sentiment_report(self):
        relative = (self.sentiment_data or {}).get('report')
        path = Path(relative) if relative else self.root / 'local' / 'sentiment' / 'reports' / 'latest.html'
        if not path.is_absolute():
            path = self.root / path
        if path.exists():
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(path)))
        else:
            self.show_message(
                '舆情日报',
                '尚未生成舆情日报。先运行 sentiment daily --allow-network，或 sentiment sync 同步云端结果。',
            )

    def open_sentiment_insights_report(self):
        relative = ((self.sentiment_data or {}).get('insights') or {}).get('report')
        path = Path(relative) if relative else self.root / 'local' / 'sentiment' / 'reports' / 'insights-latest.html'
        if not path.is_absolute():
            path = self.root / path
        if path.exists():
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(path)))
        else:
            self.show_message(
                '清洗与深度分析',
                '尚未生成分析报告。先运行 sentiment insights 或 sentiment daily，再刷新工作台。',
            )

    def show_error(self, message):
        self.status.showMessage('操作失败，请查看日志')
        self.append_log('错误：' + message)
        self.details.setCurrentWidget(self.log)
        self.show_message('操作未完成', message)

    def show_message(self, title, message):
        dialog = QtWidgets.QMessageBox(self)
        dialog.setWindowTitle(title)
        dialog.setText(message)
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.exec()

    def help_dialog(self):
        self.show_message(
            '使用说明',
            '1. 顶部导航：行情、回测、数据、运行记录；右侧自选行情可点击切换证券。\n'
            '2. 左侧「载入演示」导入五日合成样本；选择策略、资金和仓位后点击「运行回测」。\n'
            '3. 中间查看净值曲线或原价 K 线；下方切换委托、成交、持仓、资金、信号和日志。\n'
            '4. 右侧双击历史结果可重新查看；右上角打开完整 HTML 报告。\n\n'
            '当前为离线研究终端，不连接交易账户。CSV 应匹配所选配置的证券与日历；'
            'BaoStock 下载只归档，不自动发布为可交易数据。',
        )

    def fetch_dialog(self):
        dialog = QtWidgets.QDialog(self)
        dialog.setWindowTitle('下载历史数据 · BaoStock')
        dialog.setMinimumWidth(460)
        layout = QtWidgets.QFormLayout(dialog)
        kind = QtWidgets.QComboBox()
        for label, key in (('股票历史日线', 'stock-history'), ('股票日批量', 'stock-daily'),
                           ('ETF 日批量', 'etf-daily'), ('交易日历', 'calendar')):
            kind.addItem(label, key)
        code = QtWidgets.QLineEdit('sh.600000')
        start = QtWidgets.QDateEdit(QtCore.QDate(2026, 2, 2))
        end = QtWidgets.QDateEdit(QtCore.QDate(2026, 2, 6))
        for widget in (start, end):
            widget.setCalendarPopup(True)
            widget.setDisplayFormat('yyyy-MM-dd')
        for label, widget in (('数据类型', kind), ('证券代码', code), ('开始日期', start), ('结束日期', end)):
            layout.addRow(label, widget)
        note = QtWidgets.QLabel('此操作会联网。下载结果仅归档；核验限制价、公司行动和交易日历后，再导入发布。')
        note.setWordWrap(True)
        layout.addRow(note)
        box = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok | QtWidgets.QDialogButtonBox.StandardButton.Cancel
        )
        box.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).setText('开始下载')
        box.button(QtWidgets.QDialogButtonBox.StandardButton.Cancel).setText('取消')
        box.accepted.connect(dialog.accept)
        box.rejected.connect(dialog.reject)
        layout.addRow(box)
        if dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted:
            self.task('fetch', {
                'kind': kind.currentData(),
                'code': code.text().strip(),
                'start': start.date().toString('yyyy-MM-dd'),
                'end': end.date().toString('yyyy-MM-dd'),
                'allow_network': True,
            })

    def closeEvent(self, event):
        process = self.process
        if process:
            answer = QtWidgets.QMessageBox.question(
                self, '任务正在运行', '关闭窗口将终止当前研究任务，是否关闭？'
            )
            if answer != QtWidgets.QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            if self.process is process:
                process.kill()
                process.waitForFinished(2000)
        event.accept()


def main():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
    app.setApplicationName('BILLIONAIRE QUANT')
    app.setStyle('Fusion')
    app.setFont(QtGui.QFont('Microsoft YaHei UI', 10))
    set_dark_palette(app)
    window = MainWindow(auto_load='--self-check' not in sys.argv)
    if '--self-check' in sys.argv:
        print('GUI_READY controls=' + str(len(window.buttons)) + ' tables=' + str(len(window.table_map)))
        return 0
    window.show()
    return app.exec()


if __name__ == '__main__':
    raise SystemExit(main())

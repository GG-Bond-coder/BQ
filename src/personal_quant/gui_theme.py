"""Dark exchange-style theme and small reusable widgets for the Qt workbench.

The palette intentionally follows the familiar Binance trading terminal:
near-black canvas, charcoal cards, yellow primary accent, green/red market
movement, restrained borders and tabular numerics. No external assets or
network resources are used.
"""
from __future__ import annotations

from string import Template

from PySide6 import QtCore, QtGui, QtWidgets

BG = "#0B0E11"
PANEL = "#181A20"
CARD = "#1E2329"
CARD_HOVER = "#2B3139"
BORDER = "#2B3139"
BORDER_STRONG = "#474D57"
TEXT = "#EAECEF"
MUTED = "#848E9C"
SUBTLE = "#5E6673"
YELLOW = "#FCD535"
YELLOW_STRONG = "#F0B90B"
GREEN = "#0ECB81"
RED = "#F6465D"
BLUE = "#4B9DFF"
PURPLE = "#9B7BFF"


STYLE = Template("""
QMainWindow, QDialog {
    background: $BG;
    color: $TEXT;
}
QWidget {
    color: $TEXT;
    font-family: "Microsoft YaHei UI", "Segoe UI", "Microsoft YaHei";
    font-size: 10pt;
}
QMainWindow::separator {
    background: $BORDER;
    width: 1px;
    height: 1px;
}
QFrame#topBar {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #14171C, stop:0.55 #181A20, stop:1 #13161A);
    border-bottom: 1px solid $BORDER;
}
QFrame#brandDivider {
    background: $BORDER;
    border: none;
}
QFrame#sidePanel {
    background: $PANEL;
    border-right: 1px solid $BORDER;
}
QFrame#rightPanel {
    background: $PANEL;
    border-left: 1px solid $BORDER;
}
QFrame#centerPanel {
    background: $BG;
}
QFrame#marketHeader {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #1B1F25, stop:1 $PANEL);
    border: 1px solid $BORDER;
    border-radius: 8px;
}
QFrame#card, QFrame#chartCard, QFrame#metricCard {
    background: $CARD;
    border: 1px solid $BORDER;
    border-radius: 8px;
}
QFrame#metricCard {
    background: rgba(30, 35, 41, 0.82);
    border: 1px solid rgba(43, 49, 57, 0.9);
}
QFrame#card:hover {
    border-color: $BORDER_STRONG;
}
QWidget#researchContent, QScrollArea#researchScroll {
    background: $PANEL;
}
QWidget#researchActions {
    background: $PANEL;
    border-top: 1px solid $BORDER;
}
QLabel {
    background: transparent;
}
QLabel#brandName {
    color: $TEXT;
    font-size: 11pt;
    font-weight: 800;
}
QLabel#brandSub {
    color: $MUTED;
    font-size: 8pt;
}
QLabel#brandMark {
    background: $YELLOW;
    color: #121212;
    border-radius: 7px;
    font-size: 14pt;
    font-weight: 800;
}
QLabel#sectionTitle {
    color: $TEXT;
    font-size: 11pt;
    font-weight: 700;
}
QLabel#sectionHint {
    color: $MUTED;
    font-size: 8pt;
}
QLabel#muted {
    color: $MUTED;
}
QLabel#faint {
    color: $SUBTLE;
    font-size: 8pt;
}
QLabel#notice {
    background: $CARD;
    color: #B7BDC6;
    border-left: 3px solid $YELLOW;
    border-radius: 4px;
    padding: 10px 12px;
}
QLabel#summary {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #1E2329, stop:1 #191C22);
    border: 1px solid $BORDER;
    border-left: 2px solid $YELLOW;
    border-radius: 8px;
    padding: 9px 14px;
}
QLabel#price {
    color: $TEXT;
    font-size: 24pt;
    font-weight: 700;
}
QLabel#priceCaption {
    color: $MUTED;
    font-size: 8pt;
    font-weight: 600;
    padding-bottom: 4px;
}
QLabel#statusDot {
    color: $GREEN;
    font-size: 8pt;
}
QLabel#legend {
    color: $MUTED;
    font-size: 8pt;
}
QLabel#sentimentBadge {
    color: $MUTED;
    font-size: 8pt;
    font-weight: 600;
}
QLabel#sentimentBadge[tone="up"] {
    color: $GREEN;
}
QLabel#sentimentBadge[tone="down"] {
    color: $RED;
}
QLabel#sentimentSummary {
    color: $MUTED;
    font-size: 9pt;
    padding: 2px 2px 4px 2px;
}
QLabel#price[tone="up"] { color: $GREEN; }
QLabel#price[tone="down"] { color: $RED; }
QLabel#change {
    background: $CARD_HOVER;
    color: $MUTED;
    border-radius: 4px;
    padding: 4px 9px;
    font-size: 10pt;
    font-weight: 700;
}
QLabel#change[tone="up"] {
    background: rgba(14, 203, 129, 0.14);
    color: $GREEN;
}
QLabel#change[tone="down"] {
    background: rgba(246, 70, 93, 0.14);
    color: $RED;
}
QLabel#badge {
    background: rgba(252, 213, 53, 0.12);
    color: $YELLOW;
    border: 1px solid rgba(252, 213, 53, 0.28);
    border-radius: 9px;
    padding: 3px 9px;
    font-size: 8pt;
    font-weight: 700;
}
QLabel#badgeMuted {
    background: $CARD;
    color: $MUTED;
    border: 1px solid $BORDER;
    border-radius: 9px;
    padding: 3px 9px;
    font-size: 8pt;
}
QLabel#metricTitle {
    color: $MUTED;
    font-size: 8pt;
}
QLabel#metricValue {
    color: $TEXT;
    font-size: 11pt;
    font-weight: 700;
}
QLabel#metricValue[tone="up"] { color: $GREEN; }
QLabel#metricValue[tone="down"] { color: $RED; }
QLabel#metricSub {
    color: $SUBTLE;
    font-size: 8pt;
}
QLabel#health {
    color: $MUTED;
    font-size: 8pt;
}
QLabel#resultTitle {
    color: $TEXT;
    font-size: 12pt;
    font-weight: 700;
}
QPushButton {
    background: $CARD_HOVER;
    color: $TEXT;
    border: 1px solid $BORDER_STRONG;
    border-radius: 4px;
    padding: 7px 12px;
    min-height: 18px;
}
QPushButton:hover {
    background: #3A3F4B;
    border-color: #5E6673;
}
QPushButton:pressed {
    background: #262B36;
}
QPushButton:disabled {
    color: $SUBTLE;
    background: $CARD;
    border-color: $BORDER;
}
QPushButton#primary {
    background: $YELLOW;
    color: #121212;
    border: 1px solid $YELLOW;
    font-weight: 700;
}
QPushButton#primary:hover {
    background: $YELLOW_STRONG;
    border-color: $YELLOW_STRONG;
}
QPushButton#primary:disabled {
    background: #4A4325;
    color: $MUTED;
    border-color: #4A4325;
}
QPushButton#nav {
    background: transparent;
    color: $MUTED;
    border: none;
    border-bottom: 2px solid transparent;
    border-radius: 0;
    padding: 8px 10px;
    font-weight: 600;
}
QPushButton#nav:hover {
    color: $TEXT;
}
QPushButton#nav:checked {
    color: $TEXT;
    border-bottom: 2px solid $YELLOW;
}
QPushButton#link {
    background: transparent;
    color: $MUTED;
    border: none;
    padding: 2px;
    text-align: left;
}
QPushButton#link:hover {
    color: $YELLOW;
}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QDateEdit {
    background: $BG;
    color: $TEXT;
    border: 1px solid $BORDER;
    border-radius: 4px;
    padding: 6px 8px;
    min-height: 20px;
    selection-background-color: $YELLOW;
    selection-color: #121212;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QDateEdit:focus {
    border-color: $YELLOW;
}
QLineEdit#configPath {
    font-size: 8pt;
    color: $MUTED;
}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QDateEdit:disabled {
    color: $SUBTLE;
    background: $CARD;
}
QComboBox::drop-down {
    border: none;
    width: 22px;
}
QComboBox QAbstractItemView {
    background: $CARD;
    color: $TEXT;
    border: 1px solid $BORDER_STRONG;
    selection-background-color: $CARD_HOVER;
    selection-color: $TEXT;
    outline: 0;
    padding: 4px;
}
QSpinBox::up-button, QDoubleSpinBox::up-button,
QSpinBox::down-button, QDoubleSpinBox::down-button {
    background: $CARD_HOVER;
    border: none;
    width: 16px;
}
QTabWidget::pane {
    border: none;
    background: transparent;
}
QTabBar::tab {
    background: transparent;
    color: $MUTED;
    border: none;
    border-bottom: 2px solid transparent;
    padding: 8px 14px;
    font-weight: 600;
}
QTabBar::tab:hover {
    color: $TEXT;
}
QTabBar::tab:selected {
    color: $TEXT;
    border-bottom: 2px solid $YELLOW;
}
QTabWidget::tab-bar {
    alignment: left;
}
QTableView, QTreeWidget, QPlainTextEdit {
    background: $PANEL;
    alternate-background-color: $CARD;
    color: $TEXT;
    border: none;
    gridline-color: $BORDER;
    selection-background-color: $CARD_HOVER;
    selection-color: $TEXT;
    outline: 0;
}
QTableView::item, QTreeWidget::item {
    padding: 4px 6px;
    border-bottom: 1px solid rgba(43, 49, 57, 0.45);
}
QTableView::item:selected, QTreeWidget::item:selected {
    background: $CARD_HOVER;
    color: $TEXT;
}
QTableView::item:hover, QTreeWidget::item:hover {
    background: #242A33;
}
QHeaderView::section {
    background: $PANEL;
    color: $MUTED;
    border: none;
    border-bottom: 1px solid $BORDER;
    padding: 7px 6px;
    font-size: 8pt;
    font-weight: 600;
}
QTableCornerButton::section {
    background: $PANEL;
    border: none;
}
QPlainTextEdit#log {
    background: $BG;
    color: #B7BDC6;
    border: 1px solid $BORDER;
    border-radius: 4px;
    font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: 9pt;
}
QScrollArea {
    border: none;
    background: transparent;
}
QScrollBar:vertical {
    background: transparent;
    width: 9px;
    margin: 0;
}
QScrollBar::handle:vertical {
    background: $BORDER_STRONG;
    min-height: 24px;
    border-radius: 4px;
}
QScrollBar::handle:vertical:hover {
    background: $SUBTLE;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}
QScrollBar:horizontal {
    background: transparent;
    height: 9px;
    margin: 0;
}
QScrollBar::handle:horizontal {
    background: $BORDER_STRONG;
    min-width: 24px;
    border-radius: 4px;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0;
}
QSplitter::handle {
    background: $BORDER;
    width: 1px;
    height: 1px;
}
QSplitter::handle:hover {
    background: $YELLOW;
}
QStatusBar {
    background: $PANEL;
    color: $MUTED;
    border-top: 1px solid $BORDER;
    font-size: 8pt;
}
QStatusBar QLabel {
    color: $MUTED;
    padding: 0 6px;
}
QProgressBar {
    background: $CARD_HOVER;
    border: none;
    border-radius: 2px;
    height: 4px;
    text-align: center;
    color: transparent;
}
QProgressBar::chunk {
    background: $YELLOW;
    border-radius: 2px;
}
QMenu {
    background: $CARD;
    color: $TEXT;
    border: 1px solid $BORDER_STRONG;
    padding: 6px;
}
QMenu::item {
    padding: 7px 24px 7px 10px;
    border-radius: 3px;
}
QMenu::item:selected {
    background: $CARD_HOVER;
}
QToolTip {
    background: $CARD;
    color: $TEXT;
    border: 1px solid $BORDER_STRONG;
    padding: 6px 8px;
}
QToolButton {
    background: transparent;
    color: $MUTED;
    border: none;
    border-radius: 4px;
    padding: 6px 8px;
}
QToolButton:hover {
    background: $CARD_HOVER;
    color: $TEXT;
}
QMessageBox {
    background: $CARD;
}
QMessageBox QLabel {
    color: $TEXT;
}
QDialog QLabel {
    color: $TEXT;
}
QTreeWidget#watchlist, QTreeWidget#history {
    background: $PANEL;
}
QTreeWidget#watchlist::item, QTreeWidget#history::item {
    padding: 5px 4px;
}
QTreeWidget#watchlist::item:selected {
    background: $CARD_HOVER;
    color: $YELLOW;
}
QTreeWidget#watchlist QHeaderView::section,
QTreeWidget#history QHeaderView::section {
    background: $PANEL;
    border-bottom: 1px solid $BORDER;
}
""").substitute(
    BG=BG, PANEL=PANEL, CARD=CARD, CARD_HOVER=CARD_HOVER, BORDER=BORDER,
    BORDER_STRONG=BORDER_STRONG, TEXT=TEXT, MUTED=MUTED, SUBTLE=SUBTLE,
    YELLOW=YELLOW, YELLOW_STRONG=YELLOW_STRONG, GREEN=GREEN, RED=RED,
)


def repolish(widget: QtWidgets.QWidget) -> None:
    """Re-apply QSS after changing a dynamic property."""
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


def set_dark_palette(app: QtWidgets.QApplication) -> None:
    palette = app.palette()
    colors = {
        QtGui.QPalette.ColorRole.Window: BG,
        QtGui.QPalette.ColorRole.WindowText: TEXT,
        QtGui.QPalette.ColorRole.Base: PANEL,
        QtGui.QPalette.ColorRole.AlternateBase: CARD,
        QtGui.QPalette.ColorRole.Text: TEXT,
        QtGui.QPalette.ColorRole.Button: CARD,
        QtGui.QPalette.ColorRole.ButtonText: TEXT,
        QtGui.QPalette.ColorRole.Highlight: YELLOW,
        QtGui.QPalette.ColorRole.HighlightedText: "#121212",
        QtGui.QPalette.ColorRole.ToolTipBase: CARD,
        QtGui.QPalette.ColorRole.ToolTipText: TEXT,
        QtGui.QPalette.ColorRole.PlaceholderText: MUTED,
    }
    for role, color in colors.items():
        palette.setColor(role, QtGui.QColor(color))
    app.setPalette(palette)


def make_logo_pixmap(size: int = 32) -> QtGui.QPixmap:
    pixmap = QtGui.QPixmap(size, size)
    pixmap.fill(QtCore.Qt.GlobalColor.transparent)
    painter = QtGui.QPainter(pixmap)
    painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
    painter.setPen(QtCore.Qt.PenStyle.NoPen)
    painter.setBrush(QtGui.QColor(YELLOW))
    painter.drawRoundedRect(0, 0, size, size, size * 0.22, size * 0.22)
    painter.setPen(QtGui.QColor("#121212"))
    font = QtGui.QFont("Segoe UI", max(8, int(size * 0.40)))
    font.setWeight(QtGui.QFont.Weight.Bold)
    painter.setFont(font)
    painter.drawText(QtCore.QRect(0, 0, size, size), QtCore.Qt.AlignmentFlag.AlignCenter, "BQ")
    painter.end()
    return pixmap


class Card(QtWidgets.QFrame):
    """Rounded charcoal panel used throughout the terminal."""

    def __init__(self, parent: QtWidgets.QWidget | None = None, object_name: str = "card") -> None:
        super().__init__(parent)
        self.setObjectName(object_name)
        self.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)


class MetricCard(QtWidgets.QFrame):
    """Compact label/value card used for market statistics."""

    def __init__(self, title: str, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("metricCard")
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(1)
        self.title = QtWidgets.QLabel(title)
        self.title.setObjectName("metricTitle")
        self.value = QtWidgets.QLabel("—")
        self.value.setObjectName("metricValue")
        self.sub = QtWidgets.QLabel("")
        self.sub.setObjectName("metricSub")
        layout.addWidget(self.title)
        layout.addWidget(self.value)
        layout.addWidget(self.sub)

    def set_value(self, value: str, sub: str = "", tone: str = "") -> None:
        self.value.setText(value)
        self.sub.setText(sub)
        self.sub.setVisible(bool(sub))
        self.value.setProperty("tone", tone)
        repolish(self.value)

"""Оформление CatNesting в стиле Котоорганайзера / iOS: тёмные скруглённые карточки,
боковая панель, салатовый акцент, тёмная/светлая тема по системе."""
from __future__ import annotations

import os
import sys
import tempfile

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPalette, QPen, QPixmap

DARK = {
    "bg": "#14141a", "side": "#0d0d11", "card": "#1f2028", "card2": "#292a34",
    "border": "rgba(255,255,255,26)",
    "text": "#f2f2f5", "sub": "#a0a1ad", "hover": "rgba(255,255,255,24)", "press": "rgba(255,255,255,40)",
    "sel": "#33422a", "accent": "#8be04a", "accent2": "#a6ee6c", "onacc": "#10140a",
    "canvas": (22, 22, 27), "tip": "#242428", "ok": "#7bd88f", "bad": "#ff6b61",
}
LIGHT = {
    "bg": "#f2f2f7", "side": "#e4e4ea", "card": "#ffffff", "card2": "#ebebf1",
    "border": "rgba(0,0,0,30)",
    "text": "#141416", "sub": "#5e5e68", "hover": "rgba(0,0,0,16)", "press": "rgba(0,0,0,28)",
    "sel": "#dcf0c8", "accent": "#7ccf3d", "accent2": "#92dc58", "onacc": "#0f1a06",
    "canvas": (226, 228, 235), "tip": "#fafafc", "ok": "#1e8e56", "bad": "#d63e33",
}

QSS = """
* { font-family: "Segoe UI", "Noto Sans", sans-serif; font-size: 13px; }
QMainWindow, QDialog { background: @bg; }
QWidget { color: @text; }
QSplitter::handle { background: transparent; }
QLabel { background: transparent; }

QToolBar#SideBar { background: @side; border: none; padding: 12px 10px; spacing: 6px; }
QToolBar#SideBar::separator { background: transparent; height: 8px; }
QToolBar#SideBar QLabel#Brand { font-size: 17px; font-weight: 700; padding-left: 6px; }
QToolBar#SideBar QLabel#Head { color: @sub; font-size: 11px; font-weight: 700; padding: 12px 0 2px 8px; }
QToolBar#SideBar QToolButton { background: @card; border: none; border-radius: 12px; padding: 9px 12px;
    text-align: left; font-weight: 600; color: @text; }
QToolBar#SideBar QToolButton:hover { background: @card2; }
QToolBar#SideBar QToolButton:pressed { background: @press; }
QToolBar#SideBar QToolButton:checked { background: @accent; color: @onacc; }
QToolBar#SideBar QToolButton:disabled { background: transparent; color: @sub; }
QToolBar#SideBar QToolButton#PrimaryTool { background: @accent; color: @onacc; }
QToolBar#SideBar QToolButton#PrimaryTool:hover { background: @accent2; }
QToolBar#SideBar QToolButton#PrimaryTool:disabled { background: @card; color: @sub; }

#Panel, #RightScroll { background: @card; border: 1px solid @border; border-radius: 18px; }
#Center { background: transparent; }
QScrollArea#RightScroll > QWidget > QWidget { background: transparent; }

QGroupBox { background: @card2; border: none; border-radius: 14px; margin-top: 18px;
            padding: 16px 12px 12px 12px; font-weight: 600; }
QGroupBox::title { subcontrol-origin: margin; left: 14px; padding: 0 6px; color: @sub; background: transparent; }

QPushButton { background: @card2; border: none; border-radius: 12px; padding: 9px 14px; font-weight: 600; }
QPushButton:hover { background: @hover; }
QPushButton:pressed { background: @press; }
QPushButton:disabled { color: @sub; }
QPushButton#RunButton { border: none; color: @onacc; font-size: 16px; font-weight: 800; border-radius: 16px;
    background: @accent; }
QPushButton#RunButton:hover { background: @accent2; }
QPushButton#RunButton:disabled { background: @card2; color: @sub; }

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox { background: @card; border: 1px solid @border; border-radius: 10px;
    padding: 5px 10px; selection-background-color: @accent; selection-color: @onacc; min-height: 22px; }
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus { border: 1px solid @accent; }
QComboBox QAbstractItemView { background: @card; border: 1px solid @border; selection-background-color: @sel;
    selection-color: @text; outline: none; padding: 4px; }

QCheckBox { spacing: 10px; background: transparent; }
QCheckBox::indicator, QTableView::indicator, QListView::indicator { width: 20px; height: 20px; border-radius: 6px;
    border: 2px solid @sub; background: transparent; }
QCheckBox::indicator:hover { border: 2px solid @accent; }
QCheckBox::indicator:checked, QTableView::indicator:checked, QListView::indicator:checked {
    background: @accent; border: 2px solid @accent; image: url(@checkicon); }

QTableWidget, QListWidget, QTextEdit { background: @card; border: 1px solid @border; border-radius: 14px; padding: 4px;
    outline: none; }
QTableWidget { gridline-color: transparent; }
QTableWidget::item { padding: 3px 6px; border: none; border-bottom: 1px solid @border; }
QTableWidget::item:selected, QTableWidget::item:selected:active, QTableWidget::item:selected:!active,
QListWidget::item:selected, QListWidget::item:selected:active, QListWidget::item:selected:!active {
    background: @sel; color: @text; }
QListWidget::item { padding: 8px 8px; border-radius: 8px; }
QListWidget::item:hover { background: @hover; }
QHeaderView::section { background: transparent; color: @sub; border: none; padding: 8px 4px; font-weight: 600; }
QTableCornerButton::section { background: transparent; border: none; }

QScrollBar:vertical { background: transparent; width: 12px; margin: 2px; }
QScrollBar::handle:vertical { background: @press; border-radius: 4px; min-height: 30px; }
QScrollBar::handle:vertical:hover { background: @sub; }
QScrollBar:horizontal { background: transparent; height: 12px; margin: 2px; }
QScrollBar::handle:horizontal { background: @press; border-radius: 4px; min-width: 30px; }
QScrollBar::handle:horizontal:hover { background: @sub; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }

Canvas { border: 1px solid @border; border-radius: 18px; }
#StatsCard { background: @card; border: 1px solid @border; border-radius: 16px; padding: 12px 16px; }
QProgressBar { background: @card2; border: none; border-radius: 6px; text-align: center; min-height: 14px; }
QProgressBar::chunk { background: @accent; border-radius: 6px; }
QStatusBar { background: transparent; color: @sub; }
QToolTip { background: @tip; color: @text; border: 1px solid @border; padding: 6px 8px; }
QMessageBox { background: @bg; }
"""


def system_is_light() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                             r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
        return int(winreg.QueryValueEx(key, "AppsUseLightTheme")[0]) == 1
    except OSError:
        return False


def _check_icon(color: str, tag: str) -> str:
    """Рисует белую/тёмную галочку для включённых флажков и возвращает путь к PNG."""
    path = os.path.join(tempfile.gettempdir(), f"CatNesting_check_{tag}.png").replace("\\", "/")
    pm = QPixmap(40, 40)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    pen = QPen(QColor(color), 5.5)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.drawLine(10, 21, 17, 28)
    p.drawLine(17, 28, 30, 12)
    p.end()
    pm.save(path, "PNG")
    return path


def apply_theme(app, mode: str = "auto") -> dict:
    """mode: auto (как в системе) / dark / light. Возвращает палитру цветов темы."""
    light = system_is_light() if mode == "auto" else mode == "light"
    t = LIGHT if light else DARK
    app.setStyle("Fusion")
    app.setFont(QFont("Segoe UI", 10))

    pal = QPalette()
    c = QColor
    pal.setColor(QPalette.Window, c(t["bg"]))
    pal.setColor(QPalette.WindowText, c(t["text"]))
    pal.setColor(QPalette.Base, c(t["card"]))
    pal.setColor(QPalette.AlternateBase, c(t["card2"]))
    pal.setColor(QPalette.Text, c(t["text"]))
    pal.setColor(QPalette.Button, c(t["card2"]))
    pal.setColor(QPalette.ButtonText, c(t["text"]))
    pal.setColor(QPalette.Highlight, c(t["sel"]))
    pal.setColor(QPalette.HighlightedText, c(t["text"]))
    pal.setColor(QPalette.ToolTipBase, c(t["tip"]))
    pal.setColor(QPalette.ToolTipText, c(t["text"]))
    pal.setColor(QPalette.PlaceholderText, c(t["sub"]))
    app.setPalette(pal)

    qss = QSS.replace("@checkicon", _check_icon(t["onacc"], "light" if light else "dark"))
    for k in sorted(t, key=len, reverse=True):      # сначала длинные имена: @card2 раньше @card
        if isinstance(t[k], str):
            qss = qss.replace("@" + k, t[k])
    app.setStyleSheet(qss)
    out = dict(t)
    out["light"] = light
    return out

"""Shared widgets and visual tokens."""

import json
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import Qt, QSize, QRectF, QPoint
from PySide6.QtGui import QIcon, QPixmap, QPainter, QFont, QColor, QPalette, QGuiApplication
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QToolButton

ROOT = Path(__file__).resolve().parent
ICONS = json.loads((ROOT / "icons/lucide.json").read_text("utf8"))
INK = "#364251"
ORANGE = "#d44927"
BRAND = "我叫PDF"
LOGO_SIZES = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)


@lru_cache(maxsize=450)
def icon(name, color=INK):
    data = (
        ICONS[name].replace("currentColor", color).encode()
        if name != "Logo"
        else (ROOT / "icons/logo.svg").read_bytes()
    )
    renderer = QSvgRenderer(data)
    out = QIcon()
    for n in LOGO_SIZES if name == "Logo" else (20, 24, 32, 40, 48):
        pixmap = QPixmap(n, n)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        renderer.render(painter, QRectF(0, 0, n, n))
        painter.end()
        out.addPixmap(pixmap)
    return out


def tool(symbol, label, callback=None, *, color=INK, size=36, check=False, glyph=19):
    b = QToolButton()
    b.setObjectName(symbol)
    b.setAccessibleName(label)
    b.setToolTip(label)
    b.setIcon(icon(symbol, color))
    b.setIconSize(QSize(glyph, glyph))
    b.setFixedSize(size, size)
    b.setCheckable(check)
    b.setFocusPolicy(Qt.NoFocus)
    if callback:
        b.clicked.connect(lambda _=False: callback())
    return b


def action(menu, title, callback, symbol=None, shortcut=None, checked=None):
    a = menu.addAction(icon(symbol), title) if symbol else menu.addAction(title)
    if shortcut:
        a.setShortcut(shortcut)
    if checked is not None:
        a.setCheckable(True)
        a.setChecked(checked)
    a.triggered.connect(lambda _=False: callback())
    return a


def popup(button, menu, *, align_right=False):
    """Place menus next to the control that opened them, on its own monitor."""
    origin = button.mapToGlobal(QPoint())
    screen = QGuiApplication.screenAt(button.mapToGlobal(button.rect().center())) or button.screen()
    bounds = screen.availableGeometry()
    size = menu.sizeHint()
    x = origin.x() + (button.width() - size.width() if align_right else 0)
    below = origin.y() + button.height() + 3
    above = origin.y() - size.height() - 3
    y = above if below + size.height() > bounds.bottom() + 1 and above >= bounds.top() else below
    x = max(bounds.left(), min(x, bounds.right() + 1 - size.width()))
    y = max(bounds.top(), min(y, bounds.bottom() + 1 - size.height()))
    menu.exec(QPoint(x, y))


def install_style(app):
    app.setStyle("Fusion")
    app.styleHints().setColorScheme(Qt.ColorScheme.Light)
    app.setFont(QFont("Microsoft YaHei UI", 10))
    app.setWindowIcon(icon("Logo"))
    pal = app.palette()
    for key, color in [
        (QPalette.Window, "#f7f8fa"),
        (QPalette.Base, "#ffffff"),
        (QPalette.AlternateBase, "#f6f7f9"),
        (QPalette.Button, "#ffffff"),
        (QPalette.Highlight, "#ffe2d8"),
        (QPalette.HighlightedText, "#832d16"),
        (QPalette.Text, "#232c38"),
        (QPalette.ButtonText, "#232c38"),
        (QPalette.WindowText, "#232c38"),
        (QPalette.PlaceholderText, "#788393"),
    ]:
        pal.setColor(key, QColor(color))
    app.setPalette(pal)
    app.setStyleSheet("""
    QToolTip { color: white; background: #283341; padding: 5px; border: 0; }
    QToolButton {border: none; border-radius:7px; padding: 0; background: transparent;}
    QToolButton:hover {background:#eef1f5}
    QToolButton:checked {background:#ffe6db; color:#af3516;}
    QToolButton:pressed {background:#fbd5c4}
    QToolButton::menu-indicator {image:none;}
    QFrame#surface, QWidget#surface {background:white;}
    QDialog { background: #f8f9fb; }
    QMenu {padding:6px; border:1px solid #dfe3ea; border-radius:8px; background:#fff;}
    QMenu::item { padding:7px 25px 7px 11px; border-radius:5px; }
    QMenu::item:selected {background:#f1f3f7;color:#192231;}
    QMenu::item:disabled { color:#979eac; }
    QMenu::separator {background:#e4e8ec; height:1px; margin:4px 8px;}
    QPushButton, QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox, QTextEdit, QPlainTextEdit {
        padding:6px 9px; background:white; border:1px solid #dce1e7; border-radius:6px; min-height:18px; }
    QLineEdit:focus,QTextEdit:focus,QPlainTextEdit:focus,QSpinBox:focus,QDoubleSpinBox:focus {border-color:#ee7853;}
    QPushButton {padding:7px 14px;}
    QPushButton:hover,QComboBox:hover {border-color:#adb7c2;background:#f7f8fa;}
    QPushButton:pressed,QPushButton:checked {background:#ffe7dc; color:#ac3719;}
    QPushButton:disabled { color:#9ba3b0; background:#f2f4f6; }
    QPushButton[primary="true"],QPushButton:default {font-weight:600; background:#db512f; border:1px solid #db512f; color:white;}
    QPushButton[primary="true"]:hover,QPushButton:default:hover {background:#c34625;}
    QListWidget,QTreeWidget,QListView#results,QTreeView#results {outline:0;border:none;background:white;}
    QListWidget::item,QTreeWidget::item { padding:6px 3px; border-radius:5px;}
    QListWidget::item:hover,QTreeWidget::item:hover {background:#f1f3f6;}
    QListWidget::item:selected,QTreeWidget::item:selected {background:#fee7de;color:#8a321a;}
    QScrollBar:vertical {width:12px; background:transparent; margin:0px;}
    QScrollBar:horizontal {height:12px; background:transparent; margin:0px;}
    QScrollBar::handle {background:#b8c0c9; border-radius:4px; margin:2px; min-width:30px; min-height:30px;}
    QScrollBar::handle:hover {background:#909aa8;}
    QScrollBar::sub-line,QScrollBar::add-line {width:0; height:0; background:none;}
    QScrollBar::add-page,QScrollBar::sub-page {background:none;}
    QSplitter::handle {background:#e4e7eb;}
    QGroupBox {border:1px solid #dee3eb;border-radius:7px;margin-top:12px;padding:12px 6px 6px;}
    QGroupBox::title {subcontrol-origin:margin; left:12px; padding:0 4px;}
    QSlider::groove:horizontal {background:#e4e8ee;height:4px;border-radius:2px;}
    QSlider::sub-page:horizontal {background:#e96640;border-radius:2px;}
    QSlider::handle:horizontal {background:#d94b27; width:14px;margin:-5px 0;border-radius:7px;}
    """)

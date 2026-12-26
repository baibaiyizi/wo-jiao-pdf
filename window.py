"""PDF desktop shell."""

import os
import sys
from pathlib import Path
from functools import partial
import pymupdf as fitz
from PySide6.QtCore import Qt, QSettings, QTimer, QUrl, QSize, QPoint, Signal, QProcess
from PySide6.QtGui import QImage, QKeySequence, QDesktopServices, QShortcut, QGuiApplication, QIntValidator
from PySide6.QtWidgets import (
    QMainWindow,
    QLayout,
    QFrame,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QStackedWidget,
    QTabBar,
    QSplitter,
    QPushButton,
    QMenu,
    QToolButton,
    QFileDialog,
    QMessageBox,
    QInputDialog,
    QLineEdit,
    QPlainTextEdit,
    QSizePolicy,
)
from document import Document, ExternalChangeError, PasswordRequired
from diagnostics import VERSION, record_error, show_diagnostics
from style import icon, tool, action, popup, BRAND, ORANGE, INK
from file_home import Home
from recovery import Recovery
from panels import (
    Library,
    PENS,
    HINTS,
    LIBRARY,
    setting,
    pen_values,
    pen_settings,
    properties,
    file_info,
    line,
)
from reader import PdfView
from reading_tools import ReferencePane, SelectionBar
from navigation import Navigator, bookmark
from dial import Wheel


class Window(QMainWindow):
    firstPage = Signal()

    def __init__(self):
        super().__init__()
        self.setWindowTitle(BRAND)
        self.setAcceptDrops(True)
        self.resize(1210, 820)
        self.setMinimumSize(820, 560)
        self._switching = False
        self._fullscreen = False
        self.inline = None
        self.closed_tabs = []
        self.recovery = Recovery(enabled=setting("drafts", True))
        self._untitled = 0
        self.setObjectName("window")
        host = QWidget()
        self.setCentralWidget(host)
        frame = QHBoxLayout(host)
        frame.setContentsMargins(0, 0, 0, 0)
        frame.setSpacing(0)
        self.rail = QFrame()
        self.rail.setObjectName("rail")
        self.rail.setStyleSheet("""
            #rail {background:#202b39;}
            #rail QToolButton {background:transparent; border-radius:9px;}
            #rail QToolButton:hover {background:#334254;}
            #rail QToolButton:checked {background:#455365;}
        """)
        self.rail.setFixedWidth(58)
        frame.addWidget(self.rail)
        rail = QVBoxLayout(self.rail)
        rail.setContentsMargins(7, 7, 7, 10)
        rail.setSpacing(7)

        def nav(name, label, callback, check=False):
            btn = tool(name, label, callback, color="#e4ebf2", size=44, glyph=22, check=check)
            rail.addWidget(btn)
            return btn

        logo = nav("Logo", "文件菜单", self.file_menu)
        logo.setIconSize(QSize(34, 34))
        self.file_button = logo
        self.home_button = nav("LibraryBig", "文件管理  Ctrl+H", self.show_home, True)
        nav("FolderOpen", "打开文件  Ctrl+O", self.open_dialog)
        nav("LayoutGrid", "全部工具  Ctrl+K", lambda: self.run("tools"))
        rail.addSpacing(12)
        self.navbuttons = {}
        for key, sym, txt in [
            ("thumb", "Layers", "页面缩略图"),
            ("outline", "Bookmark", "书签与目录"),
            ("notes", "MessageSquareText", "批注笔记"),
            ("search", "Search", "文档查找  Ctrl+F"),
        ]:
            self.navbuttons[key] = nav(sym, txt, partial(self.toggle_nav, key), True)
        rail.addStretch(1)
        self.settings_button = nav("Settings", "偏好设置与帮助", self.preferences)

        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        frame.addLayout(column, 1)
        self.top = QFrame()
        self.top.setFixedHeight(48)
        self.top.setObjectName("tabrow")
        self.top.setStyleSheet("#tabrow {background:#e9edf2;}")
        row = QHBoxLayout(self.top)
        row.setContentsMargins(10, 0, 10, 0)
        row.setSpacing(4)
        self.tabs = QTabBar()
        self.tabs.setExpanding(False)
        self.tabs.setDocumentMode(True)
        self.tabs.setDrawBase(False)
        self.tabs.setElideMode(Qt.ElideMiddle)
        self.tabs.setUsesScrollButtons(True)
        self.tabs.setStyleSheet("""
            QTabBar::tab{background:transparent;color:#536172;height:38px; margin:6px 2px 0 0;
                min-width:78px;max-width:208px; padding:0 12px; border-top-left-radius:8px;border-top-right-radius:8px;}
            QTabBar::tab:hover{background:#f3f6f9;}
            QTabBar::tab:selected{background:white;color:#1c2838;}
        """)
        self.tabs.addTab(icon("LibraryBig", ORANGE), "文件管理")
        self.tabs.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tabs.customContextMenuRequested.connect(self.tab_menu)
        row.addWidget(self.tabs)
        self.new_button = tool("Plus", "新建或打开", self.new_menu)
        row.addWidget(self.new_button)
        row.addStretch()
        self.edit_button = tool(
            "FilePenLine", "编辑原文  Ctrl+E", self.toggle_text_edit, size=34, check=True, color=ORANGE
        )
        self.edit_button.setFixedWidth(110)
        self.edit_button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.edit_button.setStyleSheet("""
          QToolButton {background:white;color:#983a1d;border:1px solid #dae0e7;border-radius:7px;font-weight:600;}
          QToolButton:hover {background:#fff5ef;border-color:#f5ab95;}
          QToolButton:checked {background:#d44927;color:white;border-color:#d44927;}
        """)
        row.addWidget(self.edit_button)
        self.top_actions = []
        for sym, txt, k in [
            ("Save", "保存  Ctrl+S", "save"),
            ("Printer", "打印  Ctrl+P", "print"),
            ("FileOutput", "导出与转换", "export"),
            ("Ellipsis", "更多选项", "file"),
        ]:
            b = tool(sym, txt, partial(self.run, k))
            row.addWidget(b)
            self.top_actions.append(b)
        column.addWidget(self.top)
        self.split = QSplitter()
        self.split.setChildrenCollapsible(False)
        self.split.setHandleWidth(1)
        column.addWidget(self.split, 1)
        self.panel = Navigator(self)
        self.split.addWidget(self.panel)
        self.panel.closeRequested.connect(self.close_nav)
        container = QWidget()
        self.split.addWidget(container)
        self.split.setStretchFactor(1, 1)
        self.split.setSizes([260, 950])
        editor = QVBoxLayout(container)
        editor.setContentsMargins(0, 0, 0, 0)
        editor.setSpacing(0)
        self.toolbar = QFrame()
        self.toolbar.setObjectName("surface")
        self.toolbar.setFixedHeight(55)
        editor.addWidget(self.toolbar)
        self.reading_split = QSplitter()
        self.reading_split.setChildrenCollapsible(False)
        self.reading_split.setHandleWidth(7)
        self.reading_split.setStyleSheet("QSplitter::handle:hover {background:#9ab7d9;}")
        editor.addWidget(self.reading_split, 1)
        self.stack = QStackedWidget()
        self.stack.setMinimumSize(200, 140)
        self.reading_split.addWidget(self.stack)
        self.reference = ReferencePane(self)
        self.reading_split.addWidget(self.reference)
        self.home = Home(self, QSettings())
        self.stack.addWidget(self.home)
        self.foot = QFrame()
        self.foot.setObjectName("surface")
        self.foot.setFixedHeight(44)
        editor.addWidget(self.foot)
        self._toolbar()
        self._footer()
        self.tabs.currentChanged.connect(self.switch)
        self._shortcuts()
        self.switch(0)
        self.toast = QLabel(host)
        self.toast.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.toast.setStyleSheet("background:#233142; color:white; padding:9px 16px; border-radius:9px;")
        self.toast.setTextFormat(Qt.PlainText)
        self.toast.hide()
        self.toast_timer = QTimer(self, interval=2900, singleShot=True)
        self.toast_timer.timeout.connect(self.toast.hide)
        self._prev_bounds = None
        self.draft_timer = QTimer(self, interval=30000)
        self.draft_timer.timeout.connect(self.sync_drafts)
        self.draft_timer.start()

    @property
    def view(self):
        return self.stack.currentWidget() if self.stack.currentIndex() > 0 else None

    def _toolbar(self):
        bar = QHBoxLayout(self.toolbar)
        bar.setSizeConstraint(QLayout.SetNoConstraint)
        self.toolbar.setMinimumWidth(384)
        bar.setContentsMargins(10, 4, 10, 4)
        bar.setSpacing(3)
        self.undo_button = tool("Undo2", "撤销  Ctrl+Z", lambda: self.history(False))
        self.redo_button = tool("Redo2", "重做  Ctrl+Y", lambda: self.history(True))
        bar.addWidget(self.undo_button)
        bar.addWidget(self.redo_button)
        bar.addWidget(line())
        self.buttons = {}
        self.optional = []
        for k in (
            "select",
            "pan",
            "ink",
            "marker",
            "eraser",
            "lasso",
            "highlight",
            "underline",
            "rect",
            "text",
            "note",
        ):
            sym, label, *_ = PENS[k]
            name = {"highlight": "文本标记", "rect": "形状"}.get(k, label)
            btn = tool(sym, name, partial(self.tool_click, k), size=41, glyph=21, check=True)
            self.buttons[k] = btn
            bar.addWidget(btn)
            if k in ("underline", "note", "text", "rect", "highlight", "lasso"):
                self.optional.append(btn)
        self.morepens = tool("ChevronDown", "全部批注工具", self.pen_menu, size=40)
        bar.addWidget(self.morepens)
        bar.addWidget(line())
        self.color_dot = tool("SlidersHorizontal", "颜色与粗细", self.adjust_pen, size=40)
        bar.addWidget(self.color_dot)
        bar.addStretch()
        self.touch_btn = tool("Pointer", "开启手指书写", self.touch_toggle, size=40, check=True)
        bar.addWidget(self.touch_btn)
        self.tools_btn = QPushButton(icon("LayoutGrid", ORANGE), "  工具")
        self.tools_btn.setStyleSheet(
            "QPushButton{background:#fff2ed; color:#a3391b; border:0; font-weight:600;} QPushButton:hover{background:#ffe4d7;}"
        )
        self.tools_btn.clicked.connect(lambda: self.run("tools"))
        bar.addWidget(self.tools_btn)
        self.toolbar.installEventFilter(self)

    def eventFilter(self, obj, e):
        if obj is getattr(self, "foot", None) and e.type() == e.Type.Resize:
            width = e.size().width()
            self.prev_view.setVisible(width >= 600)
            self.next_view.setVisible(width >= 600)
            self.zoom_out.setVisible(width >= 540)
            self.zoom_in.setVisible(width >= 540)
            self.page_fit.setVisible(width >= 490)
            self.layout_button.setVisible(width >= 455)
            self.tool_label.setVisible(width >= 660)
        if obj is getattr(self, "toolbar", None) and e.type() == e.Type.Resize:
            w = e.size().width()
            self.buttons["pan"].setVisible(w >= 414)
            self.redo_button.setVisible(w >= 454)
            tools_width = 508 + self.tools_btn.sizeHint().width()
            all_pens = tools_width + 44 * len(self.optional)
            for button, wide, threshold in (
                (self.color_dot, 92, 506),
                (self.touch_btn, 104, all_pens + 64),
            ):
                button.setFixedWidth(wide if w >= threshold else 40)
                button.setToolButtonStyle(
                    Qt.ToolButtonTextBesideIcon if w >= threshold else Qt.ToolButtonIconOnly
                )
            self.tools_btn.setVisible(w >= tools_width)
            for b, priority in zip(self.optional, [1, 2, 6, 3, 4, 5]):
                b.setVisible(w >= tools_width + priority * 44)
        return super().eventFilter(obj, e)

    def _footer(self):
        bar = QHBoxLayout(self.foot)
        bar.setSizeConstraint(QLayout.SetNoConstraint)
        bar.setContentsMargins(10, 2, 10, 2)
        bar.setSpacing(3)
        self.prev_view = tool("ArrowLeft", "返回上个位置  Alt+←", lambda: self.view.retrace(), size=32)
        self.next_view = tool(
            "ArrowRight", "前进到下个位置  Alt+→", lambda: self.view.retrace(True), size=32
        )
        bar.addWidget(self.prev_view)
        bar.addWidget(self.next_view)
        self.tool_label = QLabel()
        self.tool_label.setStyleSheet("color:#687485;font-size:12px;")
        self.tool_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        bar.addWidget(self.tool_label, 2)
        bar.addWidget(tool("ChevronLeft", "上一页", lambda: self.step(-1), size=31))
        self.page_box = QLineEdit()
        self.page_box.setValidator(QIntValidator(1, 9999999, self))
        self.page_box.setAlignment(Qt.AlignCenter)
        self.page_box.setFixedSize(51, 28)
        self.page_box.setAccessibleName("跳转页码")
        self.page_box.returnPressed.connect(self.jump_to)
        self.page_box.editingFinished.connect(self.sync_status)
        bar.addWidget(self.page_box)
        self.total = QLabel()
        bar.addWidget(self.total)
        bar.addWidget(tool("ChevronRight", "下一页", lambda: self.step(1), size=31))
        bar.addStretch(1)
        self.zoom_out = tool("Minus", "缩小  Ctrl+-", lambda: self.zoom(1 / 1.18), size=30)
        bar.addWidget(self.zoom_out)
        self.percent = QToolButton()
        self.percent.setFixedSize(61, 29)
        self.percent.clicked.connect(self.zoom_menu)
        bar.addWidget(self.percent)
        self.zoom_in = tool("Plus", "放大  Ctrl++", lambda: self.zoom(1.18), size=30)
        bar.addWidget(self.zoom_in)
        self.fit_button = tool(
            "UnfoldHorizontal", "适合宽度", lambda: self.fit("width"), size=32, check=True
        )
        bar.addWidget(self.fit_button)
        self.page_fit = tool("RectangleVertical", "适合整页", lambda: self.fit("page"), size=32, check=True)
        bar.addWidget(self.page_fit)
        self.layout_button = tool("BookOpen", "双页阅读", lambda: self.run("spread"), size=32, check=True)
        bar.addWidget(self.layout_button)
        self.pin_button = tool(
            "SquareSplitHorizontal",
            "分屏对照 · 固定当前页  Ctrl+\\",
            self.toggle_reference,
            size=34,
            check=True,
        )
        bar.addWidget(self.pin_button)
        bar.addWidget(tool("Maximize", "专注阅读  F11", self.fullscreen, size=32))
        self.foot.installEventFilter(self)

    def toggle_reference(self):
        if self.reference.view:
            self.reference.release()
        elif self.view:
            self.reference.pin(self.view)

    def _shortcuts(self):
        self.keys = []

        def key(combo, callback):
            s = QShortcut(QKeySequence(combo), self)
            s.activated.connect(callback)
            self.keys.append(s)

        for seq, k in [
            ("Ctrl+O", "open"),
            ("Ctrl+N", "new"),
            ("Ctrl+S", "save"),
            ("Ctrl+Shift+S", "as"),
            ("Ctrl+P", "print"),
            ("Ctrl+K", "tools"),
            ("Ctrl+F", "search"),
            ("Ctrl+B", "bookmark"),
            ("Ctrl+Shift+O", "manage"),
            ("Ctrl+I", "metadata"),
            ("Ctrl+Shift+F", "search_files"),
            ("Ctrl+H", "files"),
        ]:
            key(seq, partial(self.run, k))
        key("Ctrl+W", lambda: self.close_tab(self.tabs.currentIndex()))
        key("Ctrl+E", self.toggle_text_edit)
        key("Alt+Left", lambda: self.view and self.view.retrace())
        key("Alt+Right", lambda: self.view and self.view.retrace(True))
        key("Ctrl+\\", self.toggle_reference)
        key("Ctrl+Shift+T", self.reopen_closed)
        key("Ctrl+Shift+W", self.close_all)
        key("Ctrl+Alt+S", self.save_all)
        key("F5", lambda: self.home.refresh() if not self.view else None)
        key("Ctrl+Tab", self.next_tab)
        key("Ctrl+Shift+Tab", lambda: self.next_tab(-1))
        key("F11", self.fullscreen)
        key("Esc", self.escape)
        key("Ctrl+Z", lambda: self.history(False))
        key("Ctrl+Y", lambda: self.history(True))
        key("Ctrl+Shift+Z", lambda: self.history(True))
        key("Ctrl+=", lambda: self.zoom(1.18))
        key("Ctrl++", lambda: self.zoom(1.18))
        key("Ctrl+-", lambda: self.zoom(1 / 1.18))
        key("Ctrl+0", lambda: self.fit("page"))
        key("Ctrl+1", lambda: self.fit(96 / 72))
        key("Ctrl+2", lambda: self.fit("width"))
        key("Ctrl+G", lambda: self.focus_page())
        key("F3", self.panel.next_result)
        key("Shift+F3", lambda: self.panel.next_result(-1))
        key("F4", lambda: self.toggle_nav("thumb"))
        key("Ctrl+L", self.fullscreen)

    def keyPressEvent(self, e):
        v = self.view
        if not v and self.home.isVisible() and not isinstance(self.focusWidget(), QLineEdit):
            if e.matches(QKeySequence.Paste):
                self.home.paste()
                return
        if v and not isinstance(self.focusWidget(), (QLineEdit, QPlainTextEdit)):
            if e.matches(QKeySequence.Copy):
                v.copy_selection()
                return
            if e.matches(QKeySequence.Paste):
                v.paste_selection()
                return
            if e.modifiers() == Qt.NoModifier:
                k = e.key()
                if k == Qt.Key_Delete:
                    v.delete_selection()
                    return
                if k in (Qt.Key_Left, Qt.Key_Right):
                    self.step(-1 if k == Qt.Key_Left else 1)
                    return
                if k in (Qt.Key_Home, Qt.Key_End):
                    v.jump(0 if k == Qt.Key_Home else len(v.dims) - 1)
                    return
                keys = {
                    Qt.Key_P: "ink",
                    Qt.Key_H: "pan",
                    Qt.Key_V: "select",
                    Qt.Key_E: "eraser",
                    Qt.Key_M: "marker",
                    Qt.Key_T: "text",
                    Qt.Key_N: "note",
                    Qt.Key_R: "rect",
                    Qt.Key_L: "lasso",
                }
                if k in keys:
                    self.pick(keys[k])
                    return
        super().keyPressEvent(e)

    def next_tab(self, step=1):
        count = self.tabs.count() - 1
        if count:
            current = self.tabs.currentIndex() or (0 if step > 0 else 1)
            self.tabs.setCurrentIndex(1 + (current - 1 + step) % count)

    def escape(self):
        if self.inline:
            self.inline.discard()
        elif self.view and self.view.wheel.quick:
            self.view.wheel.quick.close()
        elif self.view and self.view.wheel.opened:
            self.view.wheel.toggle()
        elif self.view and self.view.tool_name == "edit_text":
            self.pick("select", False)
        elif self._fullscreen:
            self.fullscreen()
        elif self.panel.isVisible():
            self.close_nav()
        elif self.view:
            self.view.cancel_selection()
            self.pick("select")

    def fullscreen(self):
        if not self.view and not self._fullscreen:
            return
        self._fullscreen = not self._fullscreen
        if self._fullscreen:
            self._prev_bounds = (self.isMaximized(), self.geometry())
            self.close_nav()
            self.showFullScreen()
        else:
            if self._prev_bounds[0]:
                self.showMaximized()
            else:
                self.showNormal()
                self.setGeometry(self._prev_bounds[1])
        self.rail.setVisible(not self._fullscreen)
        self.top.setVisible(not self._fullscreen)
        self.toolbar.setVisible(not self._fullscreen and bool(self.view))

    def jump_to(self):
        if self.view:
            self.view.jump(int(self.page_box.text() or "1") - 1)
            self.view.setFocus()
            self.sync_status()

    def focus_page(self):
        if self.view:
            self.page_box.setFocus()
            self.page_box.selectAll()

    def step(self, k):
        if self.view:
            self.view.jump(self.view.current + k * (2 if self.view.spread else 1))

    def zoom(self, mul):
        if self.view:
            self.view.set_zoom(self.view.zoom * mul)

    def fit(self, mode):
        if self.view:
            self.view.set_zoom(mode)

    def zoom_menu(self):
        menu = QMenu(self)
        for n in (25, 50, 75, 100, 125, 150, 200, 300, 400, 600, 800):
            action(menu, f"{n}%", partial(self.fit, n / 75))
        menu.exec(self.percent.mapToGlobal(QPoint(0, -menu.sizeHint().height())))
        menu.deleteLater()

    def sync_status(self):
        v = self.view
        if not v:
            return
        if not self.page_box.hasFocus():
            self.page_box.setText(str(v.current + 1))
        self.total.setText(f" / {len(v.dims)}")
        self.percent.setText(f"{v.zoom * 75:.0f}%")
        self.fit_button.setChecked(v.fit == "width")
        self.page_fit.setChecked(v.fit == "page")
        self.layout_button.setChecked(v.spread)
        self.prev_view.setEnabled(bool(v.back))
        self.next_view.setEnabled(bool(v.forward))
        self.panel.sync()

    def toast_message(self, text):
        self.toast.setText(str(text))
        self.toast.setMaximumWidth(max(250, self.width() - 120))
        self.toast.setWordWrap(True)
        self.toast.adjustSize()
        self.toast.move((self.width() - self.toast.width()) // 2, self.height() - self.toast.height() - 60)
        self.toast.raise_()
        self.toast.show()
        self.toast_timer.start()

    def switch(self, index):
        if self._switching or index < 0:
            return
        if not self.apply_inline():
            self._switching = True
            self.tabs.setCurrentIndex(self.stack.currentIndex())
            self._switching = False
            return
        prev = self.view
        if prev:
            if prev.wheel.quick:
                prev.wheel.quick.close()
            prev.stop_motion()
            prev.clear_cache()
        if self.panel.view:
            self.close_nav()
        self.stack.setCurrentIndex(index)
        self.reference.switched()
        self.home_button.setChecked(index == 0)
        if not index and self._fullscreen:
            self.fullscreen()
        self.foot.setVisible(bool(index))
        self.edit_button.setVisible(bool(index))
        self.toolbar.setVisible(bool(index) and not self._fullscreen)
        for btn in self.navbuttons.values():
            btn.setVisible(bool(index))
        for btn in self.top_actions[:-1]:
            btn.setVisible(bool(index))
        if index:
            self.view.setFocus()
            self.sync_pen()
            self.sync_status()
            self.state_changed(self.view)
        else:
            if self.isVisible():
                self.home.refresh()
            else:
                QTimer.singleShot(0, self.home, lambda: self.home.refresh() if not self.view else None)
            self.setWindowTitle(BRAND)

    def state_changed(self, view, page=None, refresh_panel=True):
        i = self.stack.indexOf(view)
        if i <= 0:
            return
        if not view.doc.dirty:
            self.discard_draft(view)
        name = Path(view.doc.path).name if view.doc.path else view.title
        self.tabs.setTabText(i, ("●  " if view.doc.dirty else "") + name.replace("&", "&&"))
        self.tabs.setTabToolTip(i, view.doc.path or name)
        if view is self.view:
            self.setWindowTitle(name + "   —   " + BRAND)
            self.undo_button.setEnabled(view.doc.can_undo)
            self.redo_button.setEnabled(view.doc.can_redo)
            if refresh_panel and self.panel.view is view:
                if page is None:
                    self.panel.restart()
                elif self.panel.mode == "thumb":
                    model = self.panel.thumbmodel
                    model.cache.pop(page, None)
                    model.dataChanged.emit(model.index(page), model.index(page), [Qt.DecorationRole])
                elif self.panel.mode == "notes":
                    self.panel.delay.start()
            self.sync_status()

    def history(self, redo):
        if self.inline:
            self.inline.redo() if redo else self.inline.undo()
            return
        v = self.view
        if not v:
            return
        if v.doc.redo() if redo else v.doc.undo():
            self.refresh_doc(v, v.current, True)

    def refresh_doc(self, v, index, keep_position=False):
        y, x = v.vbar.value(), v.hbar.value()
        self.reference.refresh(v, reload=True)
        v.reload(index, keep_trail=keep_position and len(v.doc.pdf) == len(v.dims))
        if keep_position:
            v.vbar.setValue(y)
            v.hbar.setValue(x)
        self.state_changed(v)

    def toggle_nav(self, name):
        if self.panel.isVisible() and self.panel.mode == name:
            self.close_nav()
        else:
            self.open_nav(name)

    def open_nav(self, name):
        if not self.view:
            return
        self.panel.open(self.view, name)
        if self.split.sizes()[0] < 215:
            self.split.setSizes([260, self.width() - 320])
        for k, b in self.navbuttons.items():
            b.setChecked(k == name)

    def close_nav(self):
        self.panel.detach()
        for b in self.navbuttons.values():
            b.setChecked(False)
        if self.view:
            self.view.setFocus()

    def touch_toggle(self):
        self.view.finger_ink = self.touch_btn.isChecked()
        self.sync_pen()
        self.toast_message(
            "手指书写已开启 · 双指移动或缩放" if self.view.finger_ink else "手指滑动翻页，触控笔书写"
        )

    def set_dial_visible(self, visible):
        QSettings().setValue("wheel/show", visible)
        for index in range(1, self.stack.count()):
            wheel = self.stack.widget(index).wheel
            wheel.opened = False
            wheel.refresh()
            wheel.setVisible(visible)

    def sync_pen(self):
        v = self.view
        name = v.tool_name
        active = name == "edit_text"
        label = "结束编辑" if active else "编辑原文"
        self.edit_button.setChecked(active)
        self.edit_button.setText(" " + label)
        self.edit_button.setAccessibleName(label)
        self.edit_button.setToolTip("结束编辑  Esc" if active else "编辑 PDF 原文或所选文字  Ctrl+E")
        self.edit_button.setIcon(icon("Check" if active else "FilePenLine", "white" if active else ORANGE))
        for k, b in self.buttons.items():
            selected = (
                k == name
                or (k == "rect" and name in ("ellipse", "polygon", "line", "arrow"))
                or (k == "highlight" and name == "strikeout")
            )
            b.setChecked(selected)
            actual = name if selected else k
            b.setIcon(icon(PENS[actual][0], ORANGE if selected else INK))
        self.touch_btn.setChecked(v.finger_ink)
        self.touch_btn.setText("手指书写" if v.finger_ink else "手指翻页")
        self.touch_btn.setToolTip("关闭手指书写" if v.finger_ink else "开启手指书写")
        self.touch_btn.setAccessibleName(self.touch_btn.toolTip())
        self.tool_label.setText("  " + PENS[name][1] + ("  ·  手指书写" if v.finger_ink else ""))
        self.tool_label.setToolTip(PENS[name][1])
        enabled = name in (
            "ink",
            "marker",
            "eraser",
            "text",
            "stamp",
            "note",
            "highlight",
            "underline",
            "strikeout",
            "rect",
            "ellipse",
            "line",
            "polygon",
            "arrow",
        )
        quick = name in ("ink", "marker", "eraser")
        self.color_dot.setVisible(enabled)
        self.color_dot.setText(f" {v.pen_width:g} pt" if quick else " 设置")
        self.color_dot.setStyleSheet(
            f"QToolButton{{border-bottom:3px solid {v.color};border-radius:3px;background:#f1f4f8;}}"
            "QToolButton:hover{background:#e5ebf3;}"
        )
        hint = f"{PENS[name][1]}设置"
        if name != "eraser":
            hint += f" · {v.color}"
        if quick:
            hint += f" · {v.pen_width:g} pt"
        self.color_dot.setToolTip(hint)
        self.color_dot.setAccessibleName(hint)
        v.pressure = setting("pressure", True)
        v.partial_erase = setting("partial_erase", True)
        v.wheel.refresh()
        self.reference.sync_pen()

    def apply_inline(self):
        return self.inline is None or self.inline.commit()

    def toggle_text_edit(self):
        if self.view and self.view.tool_name == "edit_text":
            self.pick("select", False)
        else:
            self.run("edit_text")

    def can_edit_text(self):
        if self.view.doc.allowed(fitz.PDF_PERM_MODIFY):
            return True
        self.sync_pen()
        QMessageBox.information(self, "无法编辑原文", "此 PDF 限制了正文修改。请使用有编辑权限的副本。")
        return False

    def pick(self, name, show_hint=True):
        if not self.view:
            return
        if not self.apply_inline():
            self.sync_pen()
            return
        if name == "edit_text":
            if not self.can_edit_text():
                return
            selected = self.view.selection
            self.view.set_tool(name, *pen_values(name))
            self.view.setFocus()
            self.sync_pen()
            if selected:
                self.request(name, selected[0], selected[1])
            elif show_hint:
                self.toast_message(HINTS[name])
            return
        if self.view.selection and name in ("highlight", "underline", "strikeout"):
            color, _, opacity = pen_values(name)
            self.view.apply_markup(name, color, opacity)
        else:
            self.view.set_tool(name, *pen_values(name))
            self.view.setFocus()
            if name in HINTS and show_hint:
                self.toast_message(HINTS[name])
        self.sync_pen()

    def edit_pen(self):
        if self.view and pen_settings(self, self.view):
            self.pick(self.view.tool_name, False)

    def adjust_pen(self):
        if self.view.tool_name in ("ink", "marker", "eraser"):
            self.view.wheel.config(self.color_dot)
        else:
            self.edit_pen()

    def tool_click(self, key):
        if key in ("rect", "highlight"):
            self.pen_menu(key)
            self.sync_pen()
        elif self.view.tool_name == key and key not in ("select", "pan", "lasso"):
            self.adjust_pen()
            self.sync_pen()
        else:
            self.pick(key)

    def pen_menu(self, group=None):
        menu = QMenu(self)
        groups = {
            "rect": ["rect", "ellipse", "line", "arrow", "polygon"],
            "highlight": ["highlight", "underline", "strikeout"],
        }
        entries = groups.get(
            group,
            [
                "ink",
                "marker",
                "eraser",
                "lasso",
                *groups["highlight"],
                *groups["rect"],
                "text",
                "note",
                "stamp",
                "measure",
                "snapshot",
            ],
        )
        if not group and self.buttons["pan"].isHidden():
            entries.insert(0, "pan")
        for k in entries:
            sym, label, *_ = PENS[k]
            action(menu, label, partial(self.pick, k), sym, checked=self.view.tool_name == k)
        if not group and self.redo_button.isHidden():
            menu.addSeparator()
            action(menu, "重做", lambda: self.history(True), "Redo2").setEnabled(
                self.redo_button.isEnabled()
            )
        popup(self.buttons.get(group, self.morepens), menu)
        menu.deleteLater()

    def show_home(self):
        self.tabs.setCurrentIndex(0)
        self.home_button.setChecked(not self.view)
        if not self.view:
            self.home.files.setFocus()

    def open_hit(self, path, index, term):
        view = self.open_file(path)
        if view:
            self.open_nav("search")
            self.panel.query.setText(term)
            self.panel.restart()
            self.panel.target_page = index
            view.jump(index)

    def tab_menu(self, pos):
        i = self.tabs.tabAt(pos)
        menu = QMenu(self)
        if i > 0:
            self.tabs.setCurrentIndex(i)
            if self.tabs.currentIndex() != i:
                menu.deleteLater()
                return
            v = self.view
            action(menu, "固定到参考窗", lambda: self.reference.pin(v), "Pin")
            action(menu, "保存", self.save, "Save")
            action(menu, "另存为", lambda: self.save(True), "SaveAll")
            if v.doc.path:
                path = Path(v.doc.path)
                starred = path in self.home.favorites()
                action(
                    menu,
                    "取消收藏" if starred else "加入收藏",
                    lambda: self.home.toggle_star([path]),
                    "Star",
                )
                action(menu, "复制文件路径", lambda: QGuiApplication.clipboard().setText(str(path)), "Link")
                action(menu, "在文件管理中定位", lambda: self.locate_tab(path), "Folder")
                action(menu, "在新窗口打开", lambda: self.new_window(v), "PanelsTopLeft")
            menu.addSeparator()
            action(menu, "关闭当前文档", lambda: self.close_tab(i), "X")
            action(menu, "关闭其他文档", lambda: self.close_all(v), "Files")
        action(menu, "关闭全部文档", self.close_all, "X")
        if self.closed_tabs:
            action(menu, "重新打开关闭的文档", self.reopen_closed, "FileClock")
        action(menu, "新建窗口", self.new_window, "PanelsTopLeft")
        menu.exec(self.tabs.mapToGlobal(pos))
        menu.deleteLater()

    def locate_tab(self, path):
        self.home.browse(path.parent)
        self.home.select_paths([path])

    def new_window(self, view=None):
        args = [] if getattr(sys, "frozen", False) else [str(Path(__file__).with_name("main.py"))]
        if view:
            if view.doc.dirty and (
                QMessageBox.question(
                    self,
                    "在新窗口打开",
                    "先保存本页修改，再在新窗口打开？",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                != QMessageBox.Yes
                or not self.save()
            ):
                return
            args.append(view.doc.path)
        else:
            args.append("--new-window")
        ok, _ = QProcess.startDetached(sys.executable, args)
        if not ok:
            self.toast_message("新窗口启动失败")

    def save_all(self):
        if not self.apply_inline():
            return
        previous = self.tabs.currentIndex()
        for i in range(1, self.stack.count()):
            if self.stack.widget(i).doc.dirty:
                self.tabs.setCurrentIndex(i)
                if not self.save():
                    return
        self.tabs.setCurrentIndex(previous)
        self.toast_message("所有修改已保存")

    def close_all(self, keep=None):
        for i in range(self.stack.count() - 1, 0, -1):
            if self.stack.widget(i) is not keep and not self.close_tab(i):
                return

    def reopen_closed(self):
        while self.closed_tabs:
            path = self.closed_tabs.pop(0)
            if Path(path).is_file():
                self.open_file(path)
                return
        self.toast_message("没有可重新打开的文档")

    def restore_session(self):
        files = QSettings().value("last_session", [], type=list) or []
        found = [p for p in files if Path(p).is_file()]
        if not found:
            self.toast_message("没有可恢复的上次会话")
        for path in found:
            self.open_file(path)

    def sync_drafts(self):
        if not self.recovery.enabled or not self.isVisible():
            return
        for v in self.home.views():
            if v.drag or not v.doc.dirty:
                continue
            try:
                self.recovery.sync(v.doc, v.title)
            except Exception as exc:
                record_error("写入草稿", exc)
                self.toast_message(f"恢复草稿写入失败，请及时手动保存 · {exc}")

    def discard_draft(self, v):
        try:
            self.recovery.discard(v.doc)
        except OSError as exc:
            self.toast_message(f"旧草稿未能清理 · {exc}")

    def toggle_drafts(self):
        self.recovery.enabled = not self.recovery.enabled
        QSettings().setValue("drafts", self.recovery.enabled)
        if self.recovery.enabled:
            self.check_recovery()
            self.sync_drafts()
        else:
            for v in self.home.views():
                self.discard_draft(v)

    def check_recovery(self):
        if not self.apply_inline():
            return
        try:
            drafts = self.recovery.pending()
        except OSError as exc:
            record_error("查找草稿", exc)
            self.toast_message("暂时无法读取草稿，请稍后从偏好设置重新检查")
            return
        for draft in drafts:
            dialog = QMessageBox(
                QMessageBox.Question,
                "找回上次修改",
                f"发现未保存的草稿「{draft.title}」\n{draft.modified:%Y-%m-%d %H:%M}\n恢复后会打开独立副本，原文件不会更改。",
                parent=self,
            )
            dialog.setTextFormat(Qt.PlainText)
            restore = dialog.addButton("恢复副本", QMessageBox.AcceptRole)
            discard = dialog.addButton("删除草稿", QMessageBox.DestructiveRole)
            dialog.addButton("下次再说", QMessageBox.RejectRole)
            dialog.setDefaultButton(restore)
            dialog.exec()
            try:
                if dialog.clickedButton() == restore:
                    self.add_doc(self.recovery.restore(draft), "恢复 - " + Path(draft.title).stem)
                elif dialog.clickedButton() == discard:
                    self.recovery.discard(draft)
            except Exception as exc:
                record_error("处理草稿", exc)
                QMessageBox.warning(self, "草稿处理失败", str(exc))
            finally:
                self.recovery.release(draft)
                dialog.deleteLater()

    def startup(self):
        if len(sys.argv) == 1 and setting("auto_session", False):
            self.restore_session()
        self.check_recovery()

    def recent(self):
        return QSettings().value("recent", [], type=list) or []

    def remember(self, path):
        values = [p for p in self.recent() if os.path.normcase(p) != os.path.normcase(path)]
        QSettings().setValue("recent", [path, *values[:49]])

    def forget(self, path):
        s = QSettings()
        s.setValue("recent", [p for p in self.recent() if p != path])
        locations = s.value("locations", {}) or {}
        locations.pop(path, None)
        s.setValue("locations", locations)
        self.home.refresh()

    def open_dialog(self, *_):
        if not self.apply_inline():
            return False
        paths, _ = QFileDialog.getOpenFileNames(self, "打开 PDF", "", "PDF 文件 (*.pdf)")
        opened = False
        for p in paths:
            if self.open_file(p) is not None:
                opened = True
        return opened

    def open_file(self, path):
        if not self.apply_inline():
            return
        path = str(Path(path).resolve())
        for idx in range(1, self.stack.count()):
            other = self.stack.widget(idx).doc.path
            if other and os.path.normcase(other) == os.path.normcase(path):
                self.tabs.setCurrentIndex(idx)
                self.remember(path)
                return self.view
        password = ""
        while True:
            try:
                doc = Document(path, password)
                break
            except PasswordRequired:
                password, ok = QInputDialog.getText(
                    self,
                    "打开加密 PDF",
                    ("密码不正确，请重新输入。" if password else "") + Path(path).name,
                    QLineEdit.Password,
                )
                if not ok:
                    return
            except Exception as exc:
                QMessageBox.warning(self, "打开失败", f"{Path(path).name}\n{exc}")
                return
        self.add_doc(doc, Path(path).name)
        self.remember(path)
        return self.view

    def new_file(self):
        if not self.apply_inline():
            return
        self._untitled += 1
        self.add_doc(Document(), f"未命名 {self._untitled}")

    def example(self):
        from guide import example_document

        if not self.apply_inline():
            return
        self.add_doc(example_document(), "入门示例")
        self.pick("ink", False)

    def add_doc(self, doc, title):
        v = PdfView(doc)
        v.wheel = Wheel(self, v)
        v.selection_bar = SelectionBar(v, self)
        v.title = title
        v.save_folder = self.home.folder if self.home.mode == "local" else None
        v.location.connect(self.sync_status)
        v.moved.connect(lambda: self.reference.follow(v))
        v.changed.connect(lambda: self.reference.refresh(v))
        v.annotated.connect(lambda page: self.reference.refresh(v, page))
        v.changed.connect(lambda: self.state_changed(v))
        v.annotated.connect(lambda page: self.state_changed(v, page))
        v.command.connect(self.run)
        v.request.connect(self.request)
        v.message.connect(self.toast_message)
        v.rendered.connect(self.firstPage)
        self.stack.addWidget(v)
        i = self.tabs.addTab(icon("FileText", ORANGE), title)
        close = tool(
            "X", "关闭文档  Ctrl+W", lambda: self.close_tab(self.stack.indexOf(v)), size=24, glyph=15
        )
        self.tabs.setTabButton(i, QTabBar.RightSide, close)
        self.tabs.setCurrentIndex(i)
        v.set_tool("ink", *pen_values("ink"))
        self.sync_pen()
        v.set_zoom(setting("fit", "width"))
        if doc.path and setting("resume", True):
            record = QSettings().value("locations", {}) or {}
            if doc.path in record:
                v.jump(int(record[doc.path]), remember=False)

    def save(self, copy=False):
        v = self.view
        if not v or not self.apply_inline():
            return False
        doc = v.doc
        path = doc.path
        signed = doc.pdf.get_sigflags() > 0
        if signed:
            if (
                QMessageBox.question(
                    self,
                    "保存签名文档",
                    "文档含签名字段。重写 PDF 可能使数字签名失效，是否将修改另存为副本？",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                != QMessageBox.Yes
            ):
                return False
            copy = True
        if copy or not path:
            suggestion = (
                str(Path(path).with_name(Path(path).stem + " - 副本.pdf")) if path else v.title + ".pdf"
            )
            if not path and v.save_folder:
                suggestion = str(v.save_folder / suggestion)
            path, _ = QFileDialog.getSaveFileName(self, "另存为 PDF", suggestion, "PDF 文件 (*.pdf)")
            if not path:
                return False
            if not path.lower().endswith(".pdf"):
                path += ".pdf"
                if (
                    Path(path).exists()
                    and QMessageBox.question(
                        self,
                        "替换文件",
                        "目标已存在，确定替换？",
                        QMessageBox.Yes | QMessageBox.No,
                        QMessageBox.No,
                    )
                    != QMessageBox.Yes
                ):
                    return False
        if signed and doc.path and Path(path).resolve() == Path(doc.path).resolve():
            QMessageBox.warning(self, "未保存", "请选择其他文件名，保留原始签名文档。")
            return False
        for idx in range(1, self.stack.count()):
            other = self.stack.widget(idx)
            if (
                other is not v
                and other.doc.path
                and os.path.normcase(other.doc.path) == os.path.normcase(str(Path(path).resolve()))
            ):
                QMessageBox.warning(self, "未保存", "目标文件已在另一标签打开，请选择其他文件名。")
                return False
        try:
            doc.save(path)
        except Exception as exc:
            record_error("保存", exc)
            self.sync_drafts()
            if doc.path and not copy and isinstance(exc, (ExternalChangeError, PermissionError)):
                reason = (
                    "原文件已被改动或移除" if isinstance(exc, ExternalChangeError) else "当前无法写入原文件"
                )
                prompt = QMessageBox(
                    QMessageBox.Warning, "未保存", reason + "，本页修改仍在。", parent=self
                )
                save_copy = prompt.addButton("另存为副本", QMessageBox.AcceptRole)
                prompt.addButton("取消", QMessageBox.RejectRole)
                prompt.setDefaultButton(save_copy)
                prompt.exec()
                retry = prompt.clickedButton() == save_copy
                prompt.deleteLater()
                return retry and self.save(copy=True)
            QMessageBox.warning(self, "未保存", str(exc))
            return False
        self.remember(doc.path)
        self.state_changed(v, refresh_panel=False)
        self.toast_message("已保存 · " + Path(doc.path).name)
        return True

    def confirm_close(self, i):
        v = self.stack.widget(i)
        if not v.doc.dirty:
            return True
        self.tabs.setCurrentIndex(i)
        name = Path(v.doc.path).name if v.doc.path else v.title
        prompt = QMessageBox(QMessageBox.Question, "保存更改", f"是否保存对「{name}」的更改？", parent=self)
        save = prompt.addButton("保存", QMessageBox.AcceptRole)
        discard = prompt.addButton("不保存", QMessageBox.DestructiveRole)
        prompt.addButton("取消", QMessageBox.RejectRole)
        prompt.setDefaultButton(save)
        prompt.exec()
        return prompt.clickedButton() == discard or (prompt.clickedButton() == save and self.save())

    def keep_position(self, v):
        if v.doc.path and setting("resume", True):
            s = QSettings()
            locations = s.value("locations", {}) or {}
            locations[v.doc.path] = v.current
            s.setValue("locations", {p: locations[p] for p in self.recent() if p in locations})

    def close_tab(self, i):
        if i <= 0 or not self.apply_inline() or not self.confirm_close(i):
            return False
        v = self.stack.widget(i)
        if self.reference.owner is v:
            self.reference.release()
        if v.doc.path:
            self.closed_tabs = [v.doc.path, *self.closed_tabs[:19]]
        self.discard_draft(v)
        self.keep_position(v)
        if self.panel.view is v:
            self.close_nav()
        self._switching = True
        self.tabs.removeTab(i)
        self.stack.removeWidget(v)
        self._switching = False
        v.cleanup()
        v.deleteLater()
        self.switch(self.tabs.currentIndex())
        return True

    def closeEvent(self, e):
        if not self.apply_inline():
            e.ignore()
            return
        for i in range(self.stack.count() - 1, 0, -1):
            if not self.confirm_close(i):
                e.ignore()
                return
        self.draft_timer.stop()
        self.reference.release()
        self.panel.detach()
        self.home.stop_watching()
        paths = [v.doc.path for v in self.home.views() if v.doc.path]
        if paths:
            QSettings().setValue("last_session", paths)
        for i in range(1, self.stack.count()):
            v = self.stack.widget(i)
            self.discard_draft(v)
            self.keep_position(v)
            v.cleanup()
        e.accept()

    def dragEnterEvent(self, e):
        if any(
            u.isLocalFile() and (u.toLocalFile().lower().endswith(".pdf") or Path(u.toLocalFile()).is_dir())
            for u in e.mimeData().urls()
        ):
            e.acceptProposedAction()

    def dropEvent(self, e):
        for url in e.mimeData().urls():
            if url.isLocalFile() and Path(url.toLocalFile()).is_dir():
                self.home.browse(Path(url.toLocalFile()))
                continue
            if url.isLocalFile() and url.toLocalFile().lower().endswith(".pdf"):
                self.open_file(url.toLocalFile())
        e.acceptProposedAction()

    def new_menu(self):
        menu = QMenu(self)
        for name, sym, label in [
            ("open", "FolderOpen", "打开 PDF"),
            ("new", "FilePlus", "新建空白文档"),
            ("notebook", "NotebookPen", "新建笔记本"),
            ("folder", "Folder", "打开文件夹"),
            ("create_images", "Images", "图片转 PDF"),
            ("create_merge", "Combine", "合并为新 PDF"),
            ("create_office", "FileText", "Office 转 PDF"),
        ]:
            action(menu, label, partial(self.run, name), sym)
        popup(self.new_button, menu)
        menu.deleteLater()

    def file_menu(self, button=None):
        menu = QMenu(self)
        for k, sym, label in [
            ("open", "FolderOpen", "打开 PDF     Ctrl+O"),
            ("files", "LibraryBig", "文件管理     Ctrl+H"),
            ("folder", "Folder", "打开文件夹"),
            ("search_files", "FileSearch", "跨文件查正文     Ctrl+Shift+F"),
            ("notebook", "NotebookPen", "新建笔记本"),
            ("new", "FilePlus2", "新建空白页     Ctrl+N"),
            ("create_merge", "Combine", "合并为新 PDF"),
            ("create_images", "Image", "图片转 PDF"),
            ("create_office", "FileInput", "Office 转 PDF"),
        ]:
            action(menu, label, partial(self.run, k), sym)
        action(menu, "新建窗口", self.new_window, "PanelsTopLeft")
        if self.closed_tabs:
            action(menu, "重新打开刚关闭的文档", self.reopen_closed, "FileClock")
        if self.view:
            menu.addSeparator()
            for k, sym, label in [
                ("edit_text", "FilePenLine", "编辑原文     Ctrl+E"),
                ("save", "Save", "保存     Ctrl+S"),
                ("save_all", "SaveAll", "全部保存     Ctrl+Alt+S"),
                ("as", "SaveAll", "另存为     Ctrl+Shift+S"),
                ("print", "Printer", "打印     Ctrl+P"),
                ("metadata", "Info", "文档属性"),
                ("tools", "LayoutGrid", "全部工具     Ctrl+K"),
                ("fullscreen", "Maximize", "专注阅读     F11"),
            ]:
                action(menu, label, partial(self.run, k), sym)
            menu.addSeparator()
            action(menu, "关闭当前文档", lambda: self.close_tab(self.tabs.currentIndex()), "X")
        popup(button if button is not None else self.file_button, menu, align_right=button is not None)
        menu.deleteLater()

    def preferences(self):
        s = QSettings()
        menu = QMenu(self)

        def toggle_setting(k):
            s.setValue(k, not setting(k, True))

        action(
            menu,
            "启动时恢复上次标签",
            lambda: s.setValue("auto_session", not setting("auto_session", False)),
            checked=setting("auto_session", False),
        )
        action(menu, "每 30 秒保存本地恢复草稿", self.toggle_drafts, checked=self.recovery.enabled)
        action(menu, "检查未恢复的草稿", self.check_recovery, "FileClock")
        action(
            menu, "返回上次阅读的页面", partial(toggle_setting, "resume"), checked=setting("resume", True)
        )
        action(
            menu,
            "显示快捷笔盘",
            lambda: self.set_dial_visible(not setting("wheel/show", True)),
            checked=setting("wheel/show", True),
        )
        m = menu.addMenu("打开文档时")
        for key, label in [("width", "适合宽度"), ("page", "适合整页")]:
            action(m, label, lambda k=key: s.setValue("fit", k), checked=setting("fit", "width") == key)
        menu.addSeparator()
        action(menu, "打开入门示例", self.example, "BookOpen")
        action(
            menu,
            "键盘快捷键",
            lambda: QMessageBox.information(
                self,
                "常用快捷键",
                "Ctrl+H  文件管理     Ctrl+Shift+F  跨文件查正文\nF2  文件重命名     Ctrl+D  创建副本\n"
                "Ctrl+O  打开     Ctrl+N  新建     Ctrl+W  关闭\nCtrl+Shift+T  重新打开     Ctrl+Shift+W  全部关闭\n"
                "Ctrl+Tab  下一个文档     Ctrl+Shift+Tab  上一个文档\n"
                "Ctrl+S  保存     Ctrl+Shift+S  另存为     Ctrl+Alt+S  全部保存\nCtrl+P  打印     Ctrl+K  全部工具\n"
                "Ctrl+F  查找     Ctrl+G  跳页     Ctrl+B  书签\nCtrl+E  编辑原文     Ctrl+Z  撤销     Ctrl+Y  重做\n"
                "Ctrl + 滚轮  缩放     F11  专注阅读\n\nP  钢笔     M  荧光笔     E  橡皮擦\n"
                "Alt + ← / →  返回或前进     Ctrl+\\  分屏对照\n"
                "L  套索     Ctrl+C  复制     Ctrl+V  粘贴笔迹\nV  选择     H  手形     T  文字批注\n"
                "N  便签     R  矩形     Delete  删除批注\nEsc  收起侧栏或切回选择工具",
            ),
            "Keyboard",
        )
        action(menu, "本机诊断", lambda: show_diagnostics(self), "Info")
        action(
            menu,
            f"关于{BRAND}",
            lambda: QMessageBox.about(
                self,
                f"关于{BRAND}",
                f"{BRAND}  {VERSION}\n\n分屏阅读、原文编辑、手写批注和笔记整理\nPyMuPDF  ·  PySide6  ·  Lucide  ·  Tesseract\n第三方组件许可见随附说明。",
            ),
            "Info",
        )
        menu.exec(self.settings_button.mapToGlobal(QPoint(48, -menu.sizeHint().height() + 44)))
        menu.deleteLater()

    def run(self, k):
        if not self.apply_inline():
            return
        if k == "files":
            return self.show_home()
        if k == "folder":
            return self.home.choose_folder()
        if k == "search_files":
            return self.home.search()
        if k == "search" and not self.view:
            self.home.query.setFocus()
            self.home.query.selectAll()
            return
        if k == "save_all":
            return self.save_all()
        if k in ("save", "as") and not self.view:
            self.toast_message("请先切换到要保存的文档" if self.tabs.count() > 1 else "还没有打开的文档")
            return
        if k == "notebook":
            from paper import new_notebook

            doc = new_notebook(self)
            if doc:
                self._untitled += 1
                self.add_doc(doc, f"笔记本 {self._untitled}")
            return
        if k == "open":
            return self.open_dialog()
        if k == "new":
            return self.new_file()
        if k == "file":
            return self.file_menu(self.top_actions[-1])
        if k == "tools":
            dialog = Library(self)
            if dialog.exec():
                self.run(dialog.choice)
            dialog.deleteLater()
            return
        if k.startswith("create_"):
            from page_tools import create_pdf

            path = create_pdf(self, k[7:])
            if path:
                self.open_file(path)
            return
        if not self.view and not self.open_dialog():
            return
        v = self.view
        if k in PENS:
            self.pick(k)
        elif k == "adjust":
            if v.tool_name not in ("ink", "marker", "eraser"):
                self.pick("ink", False)
            if not v.wheel.quick:
                self.adjust_pen()
        elif k == "finger":
            self.touch_btn.click()
        elif k in self.navbuttons:
            self.open_nav(k)
        elif k == "bookmark":
            bookmark(self, v, v.current)
        elif k in ("save", "as"):
            self.save(k == "as")
        elif k == "metadata":
            file_info(self, v)
        elif k == "fullscreen":
            self.fullscreen()
        elif k == "night":
            v.night = not v.night
            v.invalidate()
            self.reference.sync_pen()
        elif k == "reference":
            self.toggle_reference()
        elif k == "spread":
            v.set_spread(not v.spread)
        elif k == "compare":
            from compare import compare

            compare(self, v.doc, v.current)
        elif k == "paper":
            from paper import insert_paper

            index = insert_paper(self, v.doc, v.current)
            if index is not None:
                self.refresh_doc(v, index)
        elif k == "ocr":
            from editing import ocr

            if ocr(self, v.doc, v.current):
                self.refresh_doc(v, v.current, True)
                self.toast_message("识别完成，可搜索或选择文字")
        elif k == "export":
            menu = QMenu(self)
            for name, sym, label in LIBRARY[2][1]:
                action(menu, label, partial(self.run, name), sym)
            popup(self.top_actions[2], menu, align_right=True)
            menu.deleteLater()
        else:
            from page_tools import organize, print_pdf, export_pdf

            if k == "print":
                print_pdf(self, v.doc, v.current)
            elif k in ("docx", "xlsx", "pptx", "images", "textout", "compress", "encrypt", "flatten"):
                export_pdf(self, v.doc, v.current, "text" if k == "textout" else k)
            else:
                idx = organize(
                    self,
                    v.doc,
                    v.current,
                    "right" if k == "rotate" else k,
                    on_change=lambda i: self.refresh_doc(v, i),
                )
                if idx is not None:
                    self.refresh_doc(v, idx)

    def edit_original(self, i, region):
        import editing

        v = self.view
        if not self.apply_inline() or not self.can_edit_text():
            return
        page = v.doc.pdf[i]
        regions = region if isinstance(region, list) else [region]
        box = regions[0]
        point = not isinstance(region, list) and box.width < 4 and box.height < 4
        scan = False
        if len(regions) == 1:

            def hits(rect):
                return (box.tl + box.br) * 0.5 in rect if point else rect.intersects(box)

            if not any(hits(b + (-1, -1, 1, 1)) for b in v.edit_boxes(i)):
                scan = any(hits(fitz.Rect(info["bbox"])) for info in page.get_image_info())
        try:
            if not scan:
                try:
                    selection = editing._find_text(page, region)
                    if selection is None:
                        return
                    from inline_text import InlineText

                    v.cancel_selection()
                    self.toast.hide()
                    self.inline = InlineText(
                        self, v, i, selection, (box.tl + box.br) * 0.5 if point else None
                    )
                    return
                except editing.ScanTextError:
                    scan = True
            if scan:
                if point or len(regions) != 1:
                    QMessageBox.information(
                        self,
                        "扫描件文字",
                        "这里的文字属于图片。请用鼠标或触控笔框出要替换的区域，核对预览后再确认。",
                    )
                    return
                from scan_edit import edit_scan

                changed = edit_scan(self, v.doc, i, box)
        except (ValueError, PermissionError) as exc:
            QMessageBox.warning(self, "无法修改这段文字", str(exc))
            return
        if changed:
            v.cancel_selection()
            v.invalidate(i)
            v.changed.emit()
            self.toast_message("原文已更新  ·  Ctrl+S 保存，Ctrl+Z 撤销")
        v.setFocus()

    def request(self, k, i, payload):
        v = self.view
        if k == "edit_text":
            self.edit_original(i, payload)
        elif k == "measure":
            from measure import measure

            if measure(self, v.doc, i, payload):
                v.changed_page(i)
        elif k == "properties":
            properties(self, v, i, payload)
        elif k == "bookmark":
            bookmark(self, v, i)
        elif k == "uri":
            url = QUrl(payload)
            if (
                url.scheme().lower() in ("https", "http", "mailto")
                and QMessageBox.question(
                    self,
                    "外部链接",
                    f"使用系统应用打开以下链接？\n{url.toDisplayString()}",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                == QMessageBox.Yes
            ):
                QDesktopServices.openUrl(url)
        elif k == "snapshot":
            if not v.doc.allowed(fitz.PDF_PERM_COPY):
                raise PermissionError("当前文档禁止复制")
            if payload.is_empty:
                return
            page = v.doc.pdf[i]
            r = payload * page.rotation_matrix
            scale = min(3, 4500 / max(r.width, r.height))
            pix = page.get_pixmap(clip=r, matrix=fitz.Matrix(scale, scale))
            img = QImage(pix.samples_mv, pix.width, pix.height, pix.stride, QImage.Format_RGB888).copy()
            QGuiApplication.clipboard().setImage(img)
            self.toast_message("已复制截图")
        else:
            import editing

            if getattr(editing, k)(self, v.doc, i, payload):
                v.invalidate(None if k == "edit_image" else i)
                v.changed.emit()
                if k != "edit_form":
                    self.pick("select", False)

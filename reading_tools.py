"""Contextual text actions and an independent, pinned view into an open document."""

from dataclasses import replace
from pathlib import Path

import pymupdf as fitz
from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QIntValidator
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QLineEdit, QMenu, QSizePolicy, QVBoxLayout

from reader import PdfView, GAP
from style import action, icon, tool
from gestures import TOUCH, TABLET
from PySide6.QtCore import QEvent


class SelectionBar(QFrame):
    def __init__(self, view, window):
        super().__init__(view.viewport())
        self.view = view
        self.setAttribute(Qt.WA_AcceptTouchEvents)
        self.installEventFilter(self)
        self.setObjectName("selectionBar")
        self.setStyleSheet("""
            QFrame#selectionBar {background:#233142; border-radius:10px;}
            QToolButton:hover {background:#40546e;}
            QToolButton:pressed {background:#526882;}
        """)
        row = QHBoxLayout(self)
        row.setContentsMargins(4, 3, 4, 3)
        row.setSpacing(1)
        self.buttons = {}
        for key, symbol, title, color in [
            ("copy", "Copy", "复制文字  Ctrl+C", "white"),
            ("highlight", "Highlighter", "高亮所选文字", "#ffde60"),
            ("underline", "Underline", "加下划线", "#ffac94"),
            ("strikeout", "Strikethrough", "加删除线", "white"),
            ("edit_text", "FilePenLine", "编辑所选原文  Ctrl+E", "white"),
            ("pin", "Pin", "固定这段文字到参考窗", "#95d6ff"),
        ]:
            b = tool(symbol, title, color=color, size=36)
            b.setAttribute(Qt.WA_AcceptTouchEvents)
            b.installEventFilter(self)
            self.buttons[key] = b
            b.clicked.connect(lambda _, k=key: self.activate(window, k))
            row.addWidget(b)
        self.hide()

    def eventFilter(self, obj, e):
        kind = e.type()
        if kind not in TOUCH and kind not in TABLET:
            return super().eventFilter(obj, e)
        e.accept()
        if obj is self:
            return True
        if kind in TOUCH and (kind == QEvent.TouchCancel or len(e.points()) != 1):
            obj.setDown(False)
            return True
        pos = e.points()[0].position() if kind in TOUCH else e.position()
        if kind in (QEvent.TabletPress, QEvent.TouchBegin):
            obj.setDown(True)
        elif kind in (QEvent.TabletRelease, QEvent.TouchEnd):
            click = obj.isDown() and obj.rect().contains(pos.toPoint())
            obj.setDown(False)
            if click:
                obj.click()
        return True

    def activate(self, window, key):
        self.hide()
        if not self.view.selection:
            return
        if key == "copy":
            self.view.copy_selection()
        elif key == "pin":
            window.reference.pin_selection()
        else:
            window.pick(key)

    def present(self):
        doc = self.view.doc
        for k, b in self.buttons.items():
            permission = {"copy": fitz.PDF_PERM_COPY, "edit_text": fitz.PDF_PERM_MODIFY}.get(
                k, fitz.PDF_PERM_ANNOTATE
            )
            b.setVisible(k == "pin" or doc.allowed(permission))
        self.show()
        self.raise_()
        self.reposition()

    def reposition(self):
        v = self.view
        if not v.selection:
            self.hide()
            return
        i, boxes, _ = v.selection
        vp = QRectF(v.viewport().rect())
        area = QRectF()
        for box in boxes:
            area |= v.from_rect(i, box).intersected(vp)
        if area.isEmpty():
            self.hide()
            return
        visible = [b for b in self.buttons.values() if not b.isHidden()]
        size = max(24, min(36, int((vp.width() - 16) / len(visible)) - 1))
        for b in visible:
            b.setFixedSize(size, size)
        self.adjustSize()
        x = max(3, min(vp.width() - self.width() - 3, area.center().x() - self.width() / 2))
        y = area.bottom() + 9
        if y + self.height() > vp.bottom() - 4:
            y = area.top() - self.height() - 9
        self.move(round(x), max(3, round(y)))


class ReferenceView(PdfView):
    """Only direct drawing tools may alter a shared page. A foreign tab stays read-only."""

    def _begin(self, pos, tool, pressure=None):
        if self.tool_name == "pan":
            tool = "pan"
        super()._begin(pos, tool, pressure)

    def context(self, pos):
        m = QMenu(self)
        action(m, "返回上个位置", self.retrace, "ArrowLeft").setEnabled(bool(self.back))
        action(m, "适合宽度", lambda: self.set_zoom("width"), "UnfoldHorizontal")
        action(m, "适合整页", lambda: self.set_zoom("page"), "RectangleVertical")
        m.exec(self.viewport().mapToGlobal(pos.toPoint()))
        m.deleteLater()


class ReferencePane(QFrame):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.owner = self.view = None
        self._following = False
        self.offset = 0
        self.setObjectName("surface")
        self.setMinimumSize(204, 134)
        self.layout_box = QVBoxLayout(self)
        self.layout_box.setContentsMargins(0, 0, 0, 0)
        self.layout_box.setSpacing(0)
        bar = QHBoxLayout()
        bar.setContentsMargins(5, 2, 5, 2)
        bar.setSpacing(2)
        self.layout_box.addLayout(bar)
        self.label = QLabel()
        self.label.setTextFormat(Qt.PlainText)
        self.label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.label.setStyleSheet("font-weight:600; color:#375d89; font-size:12px")
        bar.addWidget(self.label, 1)

        def button(symbol, label, call, check=False):
            b = tool(symbol, label, call, size=33, glyph=17, check=check)
            bar.addWidget(b)
            return b

        self.prev = button("ChevronLeft", "参考窗上一页", lambda: self.step(-1))
        self.page = QLineEdit()
        self.page.setValidator(QIntValidator(1, 9999999, self))
        self.page.setAccessibleName("参考窗页码")
        self.page.setFixedSize(48, 28)
        self.page.setStyleSheet("padding:2px;")
        self.page.setAlignment(Qt.AlignCenter)
        self.page.returnPressed.connect(self.go)
        self.page.editingFinished.connect(self.status)
        bar.addWidget(self.page)
        self.next = button("ChevronRight", "参考窗下一页", lambda: self.step(1))
        self.minus = button("Minus", "缩小参考页", lambda: self.view.set_zoom(self.view.zoom / 1.18))
        self.fit = button("UnfoldHorizontal", "参考页适合宽度", lambda: self.view.set_zoom("width"))
        self.plus = button("Plus", "放大参考页", lambda: self.view.set_zoom(self.view.zoom * 1.18))
        self.draw_enabled = True
        self.draw = button("PenLine", "在同一文档的两侧同步使用画笔、荧光笔和橡皮", self.toggle_pen, True)
        self.link = button("Link2", "联动滚动与缩放，保留两边的页码差", self.link_views, True)
        self.swap_button = button("ArrowLeftRight", "交换主窗与参考窗", self.swap)
        self.turn_button = button("Rows2", "切换上下或左右分屏", self.turn)
        self.dismiss = button("X", "关闭参考窗  Ctrl+\\", self.release)
        self.hide()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        w = self.width()
        for b, limit in (
            (self.minus, 493),
            (self.plus, 493),
            (self.fit, 264),
            (self.label, 405),
            (self.prev, 361),
            (self.next, 361),
            (self.draw, 294),
        ):
            b.setVisible(w >= limit)
        self.status()

    def pin_selection(self):
        v = self.window.view
        index, boxes, _ = v.selection
        rect = fitz.Rect(boxes[0])
        for b in boxes[1:]:
            rect |= b
        v.cancel_selection()
        self.pin(v)
        ref = self.view
        r = rect * v.doc.pdf[index].rotation_matrix
        ref.search_marks[index] = boxes
        z = min(
            2.0,
            (ref.viewport().width() - 48) / max(1, r.width),
            (ref.viewport().height() - 54) / max(1, r.height),
        )
        ref.set_zoom(max(0.1, z))
        ref.jump(index, rect, remember=False)
        target = ref.from_rect(index, rect)
        ref.hbar.setValue(round(ref.hbar.value() + target.center().x() - ref.viewport().width() / 2))

    def _remove_view(self):
        if self.view:
            old = self.view
            self.owner = self.view = None
            self.layout_box.removeWidget(old)
            old.hide()
            old.cleanup(close_document=False)
            old.deleteLater()

    def release(self):
        self.link.setChecked(False)
        self.hide()
        self._remove_view()
        self.window.pin_button.setChecked(False)
        if self.window.view:
            self.window.view.setFocus()

    def pin(self, owner, place=None):
        fresh = self.view is None
        self._remove_view()
        self.owner = owner
        self.link.setChecked(False)
        self.view = ref = ReferenceView(owner.doc)
        self.layout_box.addWidget(ref)
        ref.location.connect(self.status)
        ref.message.connect(self.window.toast_message)
        ref.request.connect(self.window.request)
        ref.annotated.connect(self.ink_changed)
        ref.moved.connect(self.from_reference)
        split = self.window.reading_split
        if fresh:
            split.setOrientation(
                Qt.Vertical if split.width() < 850 or split.height() > split.width() else Qt.Horizontal
            )
        self.show()
        self.window.pin_button.setChecked(True)
        self.orientation_icon()
        if fresh:
            split.setSizes([550, 450] if split.orientation() == Qt.Horizontal else [580, 420])
        ref.show()
        self.layout_box.activate()
        self.sync_pen()
        ref.restore_position(place or owner.position())
        self.status()

    def orientation_icon(self):
        horizontal = self.window.reading_split.orientation() == Qt.Horizontal
        self.turn_button.setIcon(icon("Rows2" if horizontal else "Columns2"))
        self.swap_button.setIcon(icon("ArrowLeftRight" if horizontal else "ArrowUpDown"))

    def turn(self):
        split = self.window.reading_split
        split.setOrientation(Qt.Vertical if split.orientation() == Qt.Horizontal else Qt.Horizontal)
        split.setSizes([500, 500])
        self.orientation_icon()

    def status(self):
        if not self.view:
            return
        ref = self.view
        page = ref.current + 1
        title = Path(self.owner.doc.path).name if self.owner.doc.path else self.owner.title
        text = f"参考 · {title}"
        self.label.setText(
            self.label.fontMetrics().elidedText(text, Qt.ElideMiddle, max(1, self.label.width() - 3))
        )
        info = f"{title}   {page} / {len(ref.dims)}   ·   {ref.zoom * 75:.0f}%"
        self.label.setToolTip(info)
        self.page.setToolTip(info)
        if not self.page.hasFocus():
            self.page.setText(str(page))
        self.prev.setEnabled(page > 1)
        self.next.setEnabled(page < len(ref.dims))

    def step(self, delta):
        self.view.jump(self.view.current + delta)

    def go(self):
        self.view.jump(int(self.page.text() or "1") - 1)
        self.view.setFocus()
        self.status()

    def switched(self):
        self.setVisible(bool(self.view and self.window.view))
        if self.view:
            self.view.stop_motion()
            self.view.cancel_selection()
            self.link.setChecked(False)
            self.sync_pen()
            self.status()

    def toggle_pen(self):
        self.draw_enabled = self.draw.isChecked()
        self.sync_pen()

    def sync_pen(self):
        if not self.view:
            return
        ref, main = self.view, self.window.view
        shared = main is self.owner
        enabled = shared and main.tool_name in ("ink", "marker", "eraser")
        self.draw.setEnabled(enabled)
        self.draw.setChecked(enabled and self.draw_enabled)
        self.draw.setIcon(icon("PenLine" if shared else "LockKeyhole"))
        self.draw.setToolTip(
            "参考另一份文档时仅可阅读，点交换后可编辑"
            if not shared
            else "在同一文档两侧同步使用钢笔、荧光笔或橡皮"
        )
        if enabled and self.draw.isChecked():
            ref.set_tool(main.tool_name, main.color, main.pen_width, main.opacity)
            ref.pressure = main.pressure
            ref.partial_erase = main.partial_erase
            ref.finger_ink = main.finger_ink
        else:
            ref.set_tool("pan")
            ref.finger_ink = False
        if ref.night != self.owner.night:
            ref.night = self.owner.night
            ref.invalidate()

    def ink_changed(self, page):
        self.owner.changed_page(page)

    def refresh(self, owner, page=None, *, reload=False):
        if owner is not self.owner or not self.view:
            return
        ref = self.view
        if reload or len(ref.dims) != len(owner.doc.pdf):
            place = ref.position()
            self.link.setChecked(False)
            ref.reload(place.page)
            ref.restore_position(place)
        else:
            ref.invalidate(page)
        self.status()

    def swap(self):
        main = self.window.view
        a, b = main.position(), self.view.position()
        self.link.setChecked(False)
        if main is not self.owner:
            self.window.tabs.setCurrentIndex(self.window.stack.indexOf(self.owner))
            self.pin(main, a)
        else:
            self.view.restore_position(a)
        primary = self.window.view
        primary.back.append(primary.position())
        primary.forward.clear()
        primary.cancel_selection()
        primary.restore_position(b)
        primary.setFocus()

    def link_views(self):
        if self.link.isChecked():
            self.offset = self.view.current - self.window.view.current
            self.follow(self.window.view)

    def from_reference(self):
        self.follow(self.view)

    def follow(self, source):
        if self._following or not self.link.isChecked() or self.isHidden():
            return
        main = self.window.view
        if source is not main and source is not self.view:
            return
        dest = self.view if source is main else main
        pos = source.position()
        page = pos.page + (self.offset if source is main else -self.offset)
        if not 0 <= page < len(dest.dims):
            return
        sw, sh = source.dims[pos.page]
        dw, dh = dest.dims[page] if page < dest._measured else dest._page_size(page)
        zoom = (
            pos.zoom
            * sw
            / dw
            * max(1, dest.viewport().width() - 2 * GAP)
            / max(1, source.viewport().width() - 2 * GAP)
        )
        self._following = True
        try:
            dest.restore_position(
                replace(
                    pos, page=page, x=pos.x * dw / sw, y=pos.y * dh / sh, zoom=max(0.08, min(12.0, zoom))
                )
            )
        finally:
            self._following = False

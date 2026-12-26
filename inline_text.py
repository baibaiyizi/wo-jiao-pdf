"""Edit an existing PDF text run directly on its page."""

import pymupdf as fitz
from PySide6.QtCore import QEvent, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QGuiApplication, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QWidget,
    QColorDialog,
)

import editing
from style import tool


class InlineText(QPlainTextEdit):
    def __init__(self, shell, view, index, selection, click):
        super().__init__(view.viewport())
        self.shell, self.view, self.index = shell, view, index
        self.selection = selection
        self._ready = False
        self._show_wheel = view.wheel.isVisible()
        view.wheel.hide()
        self.color = QColor.fromRgb(selection.color)
        self.setAccessibleName("直接编辑 PDF 原文")
        self.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.setFrameShape(QFrame.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setTabChangesFocus(True)
        self.document().setDocumentMargin(0)
        self.viewport().setAttribute(Qt.WA_AcceptTouchEvents)
        self.setPlainText(selection.text)
        self._make_tools()
        self.textChanged.connect(self.update_text)
        self.family.currentIndexChanged.connect(self.update_text)
        self.points.valueChanged.connect(self.update_text)
        self.view.location.connect(self.place)
        self.view.moved.connect(self.place)
        self.invalid = False
        self.update_style()
        self.update_text()
        self.show()
        self.raise_()
        self.setFocus(Qt.MouseFocusReason)
        if click is None:
            self.selectAll()
        else:
            # PDF glyphs can have very different widths from a system preview font.
            # Use the actual clicked character for the initial caret.
            n = sum((b.x0 + b.x1) / 2 <= click.x for b in selection.char_boxes)
            cur = self.textCursor()
            cur.setPosition(len(selection.text[:n].encode("utf-16-le")) // 2)
            self.setTextCursor(cur)
        self.ensureCursorVisible()
        self._ready = True
        QApplication.instance().installEventFilter(self)

    def _make_tools(self):
        self.tools = QFrame(self.view.viewport())
        self.tools.setObjectName("textFormat")
        self.tools.setStyleSheet("""
           QFrame#textFormat { background:#fff; border:1px solid #a5bddf; border-radius:9px; }
           QComboBox,QDoubleSpinBox {padding:3px 5px;font-size:13px;}
           QPushButton {padding:4px 8px;font-size:13px;}
        """)
        row = QHBoxLayout(self.tools)
        row.setContentsMargins(6, 5, 6, 5)
        row.setSpacing(4)
        self.family = QComboBox()
        self.family.setAccessibleName("正文字体")
        if self.selection.font in fitz.Base14_fontnames:
            self.family.addItem(self.selection.font, self.selection.font)
        for name, key in (("无衬线", "helv"), ("粗体", "hebo"), ("衬线", "tiro"), ("等宽", "cour")):
            self.family.addItem(name, key)
        self.family.setCurrentIndex(self.family.findData(self.selection.font))
        self.family.setFixedSize(105, 32)
        self.family.setToolTip("原文字体 · " + self.selection.source_font)
        self.points = QDoubleSpinBox()
        self.points.setAccessibleName("正文字号")
        self.points.setRange(1, 512)
        self.points.setDecimals(2)
        self.points.setValue(self.selection.size)
        self.points.setSuffix(" pt")
        self.points.setFixedSize(100, 32)
        self.swatch = QPushButton()
        self.swatch.setFixedSize(32, 32)
        self.swatch.setAccessibleName("文字颜色")
        self.swatch.clicked.connect(self.choose_color)
        self.submit = QPushButton("应用")
        self.submit.setProperty("primary", True)
        self.submit.setToolTip("应用修改  Enter")
        self.submit.setFixedSize(56, 32)
        self.submit.clicked.connect(self.commit)
        self.cancel = tool("X", "取消修改  Esc", self.discard, size=32)
        for w in (self.family, self.points, self.swatch, self.submit, self.cancel):
            row.addWidget(w)
        self.hint = QLabel(self.view.viewport())
        self.hint.setWordWrap(True)
        self.hint.setTextFormat(Qt.PlainText)
        self.hint.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.hint.setStyleSheet(
            "background:#273649;color:white;border-radius:5px;padding:5px 9px;font-size:12px"
        )

    def choose_color(self):
        color = QColorDialog.getColor(self.color, self, "文字颜色")
        if color.isValid():
            self.color = color
            self.update_style()
            self.update_text()
        self.setFocus()

    def update_style(self):
        self.swatch.setStyleSheet(
            "background:" + self.color.name() + ";border:3px solid #dfe6ef;border-radius:7px;"
        )
        self.swatch.setToolTip("文字颜色  " + self.color.name())
        self.setStyleSheet(
            "QPlainTextEdit{padding:0; margin:0;min-height:0; border-radius:2px;"
            f"background:{'#273649' if self.color.lightnessF() > 0.74 else 'white'};color:{self.color.name()};"
            f"border:1px solid {'#cf4324' if self.invalid else '#2875c6'};"
            "selection-color:white; selection-background-color:#226ec4;}"
        )

    def update_text(self):
        name = self.family.currentData()
        content = self.toPlainText()
        size = self.points.value()
        self.actual = size
        self.note = ""
        was_invalid = self.invalid
        self.invalid = False
        try:
            self.actual = editing._check_fit(self.selection, fitz.Font(name), content, size)
            if not content.strip():
                self.note = "应用后将删除所选文字"
            elif self.actual < size - 0.01:
                self.note = f"为保留右侧文字，将缩小到 {self.actual:.2f} pt"
        except ValueError as exc:
            self.note = str(exc)
            self.invalid = True
        self.submit.setEnabled(not self.invalid)
        if was_invalid != self.invalid:
            self.update_style()
        self.place()

    def place(self):
        s, v = self.selection, self.view
        surface = v.viewport()
        width, height = surface.width(), surface.height()
        region = QRectF()
        for box in s.boxes:
            region |= v.from_rect(self.index, box)
        visible = region.intersects(QRectF(surface.rect()))
        self.setVisible(visible)
        self.tools.setVisible(visible)
        self.hint.setVisible(visible and bool(self.note))
        if not visible:
            return
        face = self.family.currentData()
        family = (
            "Times New Roman"
            if face == "tiro" or face.startswith("Times")
            else "Courier New"
            if face == "cour" or face.startswith("Courier")
            else "Arial"
        )
        font = QFont([family, "Microsoft YaHei UI"])
        font.setPixelSize(max(10, round(self.actual * v.zoom)))
        font.setBold(face == "hebo" or "Bold" in face)
        font.setItalic("Italic" in face or "Oblique" in face)
        if self.font() != font:
            self.setFont(font)
        metrics = QFontMetricsF(font)
        anchor = v.from_pdf(self.index, s.origin)
        # Measure the actual shaped line, including the system's Chinese glyphs.
        layout = self.document().firstBlock().layout()
        line = layout.lineAt(0) if layout.lineCount() else None
        ascent = line.ascent() if line else metrics.ascent()
        x, y = round(anchor.x()) - 2, round(anchor.y() - ascent) - 2
        if v.doc.pdf[self.index].rotation:
            x, y = round(region.left()), round(region.top())
        lines = self.toPlainText().split("\n")
        text_width = max(metrics.horizontalAdvance(line) for line in lines)
        w = round(max(36, region.right() - x + 5, text_width + 10))
        spacing = max(metrics.lineSpacing(), line.height() if line else metrics.height())
        h = round(max(18, spacing * len(lines) + 5, region.bottom() - y + 2))
        self.setGeometry(max(1, x), max(1, y), max(24, min(w, width - max(1, x) - 1)), min(h, height))
        self.family.setVisible(width >= 365)
        self.swatch.setVisible(width >= 267)
        self.points.setVisible(width >= 216)
        self.tools.adjustSize()
        tw, th = self.tools.width(), self.tools.height()
        tx = max(2, min(width - tw - 2, x))
        above = y > th + 10
        ty = y - th - 6 if above else y + self.height() + 6
        self.tools.move(tx, max(1, min(height - th - 1, ty)))
        self.tools.raise_()
        if self.note:
            self.hint.setMaximumWidth(max(120, min(395, width - 12)))
            self.hint.setText(self.note)
            self.hint.adjustSize()
            hy = y + self.height() + 5 if above else ty + th + 4
            if hy + self.hint.height() > height:
                hy = ty - self.hint.height() - 4
            self.hint.move(max(2, min(tx, width - self.hint.width() - 3)), max(1, hy))
            self.hint.raise_()

    def viewportEvent(self, e):
        k = e.type()
        if k in (
            QEvent.TouchBegin,
            QEvent.TouchUpdate,
            QEvent.TouchEnd,
            QEvent.TouchCancel,
            QEvent.TabletPress,
            QEvent.TabletMove,
            QEvent.TabletRelease,
        ):
            e.accept()
            if k == QEvent.TouchCancel:
                return True
            pt = (
                e.points()[0]
                if k in (QEvent.TouchBegin, QEvent.TouchUpdate, QEvent.TouchEnd) and e.points()
                else e
            )
            if not hasattr(pt, "position"):
                return True
            cursor = self.cursorForPosition(pt.position().toPoint())
            if k in (QEvent.TouchBegin, QEvent.TabletPress):
                self.setFocus()
                self.setTextCursor(cursor)
                QGuiApplication.inputMethod().show()
            else:
                c = self.textCursor()
                c.setPosition(cursor.position(), QTextCursor.KeepAnchor)
                self.setTextCursor(c)
            return True
        return super().viewportEvent(e)

    def eventFilter(self, obj, e):
        if not getattr(self, "_ready", False):
            return super().eventFilter(obj, e)
        k = e.type()
        if k == QEvent.ShortcutOverride and obj is self:
            if e.key() in (Qt.Key_Escape, Qt.Key_Return, Qt.Key_Enter) or (
                e.modifiers() & Qt.ControlModifier and e.key() in (Qt.Key_S, Qt.Key_E)
            ):
                e.accept()
                return True
        if k in (QEvent.MouseButtonPress, QEvent.TabletPress, QEvent.TouchBegin) and isinstance(
            obj, QWidget
        ):
            if obj.window() is self.shell and not (
                obj in (self, self.tools) or self.isAncestorOf(obj) or self.tools.isAncestorOf(obj)
            ):
                if not self.commit():
                    e.accept()
                    return True
        return super().eventFilter(obj, e)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.discard()
        elif e.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.commit()
        elif e.modifiers() & Qt.ControlModifier and e.key() == Qt.Key_S:
            if self.commit():
                self.shell.save(bool(e.modifiers() & Qt.ShiftModifier))
        elif e.modifiers() & Qt.ControlModifier and e.key() == Qt.Key_E:
            if self.commit():
                self.shell.pick("select", False)
        else:
            super().keyPressEvent(e)

    def discard(self):
        self._ready = False
        QApplication.instance().removeEventFilter(self)
        self.view.location.disconnect(self.place)
        self.view.moved.disconnect(self.place)
        self.shell.inline = None
        self.view.wheel.setVisible(self._show_wheel)
        for w in (self.tools, self.hint, self):
            w.hide()
            w.deleteLater()
        self.view.setFocus()
        self.view.viewport().update()

    def commit(self):
        if not self._ready:
            return True
        QGuiApplication.inputMethod().commit()
        v = self.view
        try:
            changed = editing.replace_text(
                v.doc,
                self.index,
                self.selection,
                self.toPlainText(),
                self.family.currentData(),
                self.points.value(),
                self.color.rgb() & 0xFFFFFF,
            )
        except (ValueError, PermissionError, RuntimeError) as exc:
            self.note = str(exc)
            if not self.isVisible():
                v.jump(self.index, self.selection.boxes[0], remember=False)
            self.place()
            self.setFocus()
            return False
        self.discard()
        if changed:
            v.invalidate(self.index)
            v.changed.emit()
        return True

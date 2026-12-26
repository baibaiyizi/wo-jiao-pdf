"""Printable notebook templates. Preview and saved pages use the same PDF artwork."""

from dataclasses import dataclass

import pymupdf as fitz
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from document import Document


_SIZES = ("A4", "A5", "Letter")
_MM = 72 / 25.4


@dataclass(frozen=True)
class _Paper:
    width: int
    height: int
    pattern: str
    spacing: int

    def draw(self, page):
        if self.pattern == "空白":
            return
        step = self.spacing * _MM
        cols = int((self.width - 24 * _MM) / step)
        rows = int((self.height - 24 * _MM) / step)
        left = (self.width - cols * step) / 2
        top = (self.height - rows * step) / 2
        dots = self.pattern == "点阵"
        shape = page.new_shape()
        for n in range(rows + 1):
            y = top + n * step
            shape.draw_line((left, y), (self.width - left + (0.1 if dots else 0), y))
        if self.pattern == "方格":
            for n in range(cols + 1):
                x = left + n * step
                shape.draw_line((x, top), (x, self.height - top))
        if dots:
            # Round dash caps create an entire row of dots as one vector path.
            shape.finish(
                color=(0.40, 0.51, 0.64),
                width=1.8,
                lineCap=1,
                closePath=False,
                dashes=f"[0.01 {step - 0.01:.6f}] 0",
            )
        else:
            shape.finish(color=(0.61, 0.72, 0.83), width=0.6, closePath=False)
        shape.commit()

    def insert(self, pdf, first, count):
        with fitz.open() as master:
            self.draw(master.new_page(width=self.width, height=self.height))
            for i in range(first, first + count):
                page = pdf.new_page(pno=i, width=self.width, height=self.height)
                if self.pattern != "空白":
                    # Each page can be edited independently while the background
                    # PDF form is embedded only once for the whole notebook.
                    page.show_pdf_page(page.rect, master, 0)


class _PaperDialog(QDialog):
    def __init__(self, parent, index=None, rect=None):
        super().__init__(parent)
        self.setWindowTitle("新建笔记本" if index is None else "插入笔记纸")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 20, 20, 16)
        outer.setSpacing(16)
        body = QHBoxLayout()
        body.setSpacing(20)
        outer.addLayout(body)
        settings = QVBoxLayout()
        settings.setSpacing(12)
        body.addLayout(settings)
        title = QLabel("纸张样式")
        title.setStyleSheet("font-weight:600; font-size:15px;")
        settings.addWidget(title)
        choices = QHBoxLayout()
        choices.setSpacing(6)
        settings.addLayout(choices)
        self.patterns = QButtonGroup(self)
        for i, name in enumerate(("空白", "横线", "方格", "点阵")):
            button = QPushButton(name)
            button.setCheckable(True)
            button.setAutoDefault(False)
            button.setMinimumSize(64, 40)
            self.patterns.addButton(button, i)
            choices.addWidget(button)
        self.patterns.button(1).setChecked(True)
        form = QFormLayout()
        form.setVerticalSpacing(11)
        form.setHorizontalSpacing(16)
        settings.addLayout(form)
        self.size_box = QComboBox()
        self.size_box.addItems(_SIZES)
        self.orientation = QComboBox()
        self.orientation.addItems(["纵向", "横向"])
        if rect is not None:
            self.orientation.setCurrentIndex(int(rect.width > rect.height))
            short, long = sorted((rect.width, rect.height))
            for name in _SIZES:
                w, h = fitz.paper_size(name)
                if abs(short - w) <= 1 and abs(long - h) <= 1:
                    self.size_box.setCurrentText(name)
                    break
        self.spacing = QSpinBox()
        self.spacing.setRange(3, 20)
        self.spacing.setValue(8)
        self.spacing.setSuffix(" mm")
        self.count = QSpinBox()
        self.count.setRange(1, 500)
        self.count.setSuffix(" 页")
        form.addRow("纸张大小", self.size_box)
        form.addRow("方向", self.orientation)
        form.addRow("间距", self.spacing)
        form.addRow("页数", self.count)
        settings.addStretch()
        hint = QLabel("模板随 PDF 保存和打印。" if index is None else f"插入到第 {index + 1} 页之后。")
        hint.setStyleSheet("color:#617081;")
        settings.addWidget(hint)

        panel = QFrame()
        panel.setStyleSheet("QFrame {background:#e9edf2; border-radius:8px; color:#4c5d70;}")
        body.addWidget(panel)
        side = QVBoxLayout(panel)
        side.setContentsMargins(12, 12, 12, 12)
        self.preview = QLabel()
        self.preview.setFixedSize(240, 246)
        self.preview.setAlignment(Qt.AlignCenter)
        side.addWidget(self.preview)
        self.summary = QLabel()
        self.summary.setAlignment(Qt.AlignCenter)
        side.addWidget(self.summary)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("新建" if index is None else "插入")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)
        self.patterns.idToggled.connect(self._change_pattern)
        self.orientation.currentIndexChanged.connect(self._refresh)
        self.size_box.currentIndexChanged.connect(self._refresh)
        self.spacing.valueChanged.connect(self._refresh)
        self.count.valueChanged.connect(self._summary)
        self._refresh()

    def _change_pattern(self, kind, checked):
        if not checked:
            return
        self.spacing.setEnabled(kind != 0)
        self.spacing.blockSignals(True)
        self.spacing.setValue(8 if kind == 1 else 5)
        self.spacing.blockSignals(False)
        self._refresh()

    def _summary(self):
        p = self.paper
        self.summary.setText(f"{p.width / _MM:.0f} × {p.height / _MM:.0f} mm   ·   {self.count.value()} 页")

    def _refresh(self):
        w, h = fitz.paper_size(self.size_box.currentText())
        if self.orientation.currentIndex():
            w, h = h, w
        self.paper = _Paper(w, h, self.patterns.checkedButton().text(), self.spacing.value())
        self._summary()
        ratio = self.devicePixelRatioF()
        scale = min(self.preview.width() / w, self.preview.height() / h) * ratio
        with fitz.open() as pdf:
            page = pdf.new_page(width=w, height=h)
            self.paper.draw(page)
            pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale))
            image = QImage(pix.samples_mv, pix.width, pix.height, pix.stride, QImage.Format_RGB888)
            preview = QPixmap.fromImage(image)
            preview.setDevicePixelRatio(ratio)
            self.preview.setPixmap(preview)


def _choose(parent, index=None, rect=None):
    dialog = _PaperDialog(parent, index, rect)
    try:
        if dialog.exec():
            return dialog.paper, dialog.count.value()
    finally:
        dialog.deleteLater()


def new_notebook(parent):
    choice = _choose(parent)
    if not choice:
        return None
    paper, count = choice
    doc = Document()
    try:
        paper.insert(doc.pdf, 1, count)
        doc.pdf.delete_page(0)  # Remove Document's initial blank A4.
    except Exception:
        doc.close()
        raise
    return doc


def insert_paper(parent, doc, index):
    choice = _choose(parent, index, doc.pdf[index].rect)
    if not choice:
        return None
    paper, count = choice
    with doc.change("插入笔记纸"):
        paper.insert(doc.pdf, index + 1, count)
    return index + 1

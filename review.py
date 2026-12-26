"""In-memory annotation review and export. No PDF objects survive a completed scan."""

from dataclasses import dataclass
from functools import lru_cache
from html import escape
from pathlib import Path
import re
import time

import pymupdf as fitz
from PySide6.QtCore import QBuffer, QIODevice, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QPlainTextEdit, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)
from document import iter_annotations
from style import icon, tool


LABELS = {
    "Ink": "手写", "Highlight": "高亮", "Underline": "下划线", "StrikeOut": "删除线",
    "Squiggly": "波浪线", "Square": "矩形", "FreeText": "文字", "Text": "便签",
    "Line": "线段", "Circle": "椭圆", "Polygon": "多边形", "PolyLine": "折线",
    "Stamp": "图章", "FileAttachment": "附件", "Caret": "插入符", "Redact": "遮盖标记",
}


@dataclass(frozen=True)
class Note:
    page: int
    xref: int
    rect: fitz.Rect
    kind: str
    color: str
    author: str
    comment: str
    excerpt: str
    place: str

    @property
    def label(self):
        return LABELS.get(self.kind, self.kind)

    @property
    def text(self):
        return "\n".join(filter(None, (self.comment, self.excerpt))) or self.place

    def header(self, count):
        label = f"{self.label} {count} 笔" if count > 1 else self.label
        return f"第 {self.page + 1} 页  ·  {label}" + (f"  ·  {self.author}" if self.author else "")


def _color(annot, kind):
    if kind == "FreeText":
        # FreeText's stroke is the border, not the text color.
        for block in annot.get_text("dict", flags=0)["blocks"]:
            for line in block.get("lines", []):
                for span in line["spans"]:
                    return f"#{span['color']:06X}"
    colors = annot.colors
    values = colors.get("stroke") or colors.get("fill") or []
    if len(values) == 1:
        values = values * 3
    if len(values) not in (3, 4):
        return ""
    color = QColor.fromCmykF(*values) if len(values) == 4 else QColor.fromRgbF(*values)
    return color.name().upper()


def _position(rect, page):
    x = (rect.x0 + rect.x1) / (2 * page.width)
    y = (rect.y0 + rect.y1) / (2 * page.height)
    column = 0 if x < 1 / 3 else 1 if x < 2 / 3 else 2
    row = 0 if y < 1 / 3 else 1 if y < 2 / 3 else 2
    return ("左上方", "上方", "右上方", "左侧", "中间", "右侧", "左下方", "下方", "右下方")[row * 3 + column]


def _read_page(page, can_copy):
    """Use just the page content for quotes. Overlapping FreeText is a separate note."""
    rotation, area, index = page.rotation_matrix, page.rect, page.number
    text = None
    for annot in iter_annotations(page):
        if annot.flags & (fitz.PDF_ANNOT_IS_HIDDEN | fitz.PDF_ANNOT_IS_NO_VIEW):
            continue
        kind = annot.type[1]
        rect = fitz.Rect(annot.bounds)
        box = rect * rotation
        info = annot.info
        comment = info.get("content", "").strip()
        excerpt = ""
        markup = kind in ("Highlight", "Underline", "StrikeOut", "Squiggly")
        if can_copy and (markup or kind == "Text"):
            if text is None:
                text = fitz.TextPage(page.get_displaylist(annots=False).get_textpage())
            if markup:
                vertices = annot.vertices or []
                parts = [
                    text.extractTextbox(fitz.Quad(vertices[i:i+4]).rect * rotation)
                    for i in range(0, len(vertices) - 3, 4)
                ]
                quote = " ".join(" ".join(parts).split())
                if quote and quote != comment:
                    excerpt = "摘录  " + quote
            else:
                quote = " ".join(text.extractTextbox(box + (-120, -10, 170, 12)).split())
                if quote:
                    excerpt = "附近正文  " + quote[:180]
        yield Note(index, annot.xref, rect, kind, _color(annot, kind),
                   info.get("title", "").strip(), comment, excerpt, _position(box, area))


@lru_cache(maxsize=64)
def _swatch(color):
    image = QPixmap(28, 28)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setBrush(QColor(color or "#FFFFFF"))
    painter.setPen(QColor("#55818a97"))
    painter.drawEllipse(3, 3, 22, 22)
    if not color:
        painter.drawLine(5, 23, 23, 5)
    painter.end()
    return QIcon(image)


class FilterBox(QComboBox):
    def __init__(self, title):
        super().__init__()
        self.setAccessibleName(title)
        self.setToolTip(title)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.view().setMinimumWidth(138)
        self.view().setStyleSheet("QAbstractItemView::item{min-height:34px;}")

    def paintEvent(self, event):
        super().paintEvent(event)
        with QPainter(self) as painter:
            icon("ChevronDown", "#68798d").paint(painter, self.width() - 17, self.height() // 2 - 7, 14, 14)


class Review(QWidget):
    countChanged = Signal(int)

    def __init__(self):
        super().__init__()
        self.view = self.scan = None
        self.current = None
        self.records = []
        self.pages = {}
        self.groups = []
        self.changed = set()
        self.setStyleSheet(
            "QComboBox{padding:6px 4px;min-height:22px;} QComboBox::drop-down{border:0;width:17px;}"
            "QLineEdit{min-height:22px;} QCheckBox{min-height:34px;}"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(7)
        self.query = QLineEdit()
        self.query.setPlaceholderText("查找批注、摘录或作者")
        self.query.setClearButtonEnabled(True)
        layout.addWidget(self.query)
        self.page = FilterBox("按页码筛选")
        self.kind = FilterBox("按类型筛选")
        self.color = FilterBox("按颜色筛选")
        self.combine = QCheckBox("合并手写")
        self.combine.setToolTip("合并同页、同色、同一作者的无附言笔迹，仅影响列表和导出")
        self.combine.setChecked(True)
        for left, right in ((self.page, self.kind), (self.color, self.combine)):
            row = QHBoxLayout()
            row.addWidget(left, 1)
            row.addWidget(right, 1 if right is self.kind else 0)
            layout.addLayout(row)
        row = QHBoxLayout()
        self.status = QLabel()
        self.status.setStyleSheet("color:#5a697c;")
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        row.addWidget(self.status, 1)
        self.clear = QPushButton("重置")
        self.clear.setStyleSheet("padding:4px 8px;")
        self.clear.clicked.connect(self.reset)
        row.addWidget(self.clear)
        layout.addLayout(row)
        self.empty = QLabel()
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setWordWrap(True)
        self.empty.setStyleSheet("color:#68798d")
        layout.addWidget(self.empty, 1)
        self.list = QListWidget()
        self.list.setUniformItemSizes(True)
        self.list.setIconSize(QSize(14, 14))
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.list.setStyleSheet("QListWidget::item{padding:7px 3px;border-bottom:1px solid #edf0f3;}")
        layout.addWidget(self.list, 1)
        self.detail = QWidget()
        detail = QHBoxLayout(self.detail)
        detail.setContentsMargins(0, 0, 0, 0)
        self.body = QPlainTextEdit()
        self.body.setReadOnly(True)
        self.body.setFixedHeight(93)
        self.body.setStyleSheet("background:#f6f8fa;border:0;padding:5px;color:#465568;")
        detail.addWidget(self.body)
        self.preview = QLabel()
        self.preview.setFixedHeight(93)
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.preview.setStyleSheet("border-radius:6px;border:1px solid #dce1e7;background:white;")
        detail.addWidget(self.preview)
        self.edit = tool("Pencil", "编辑这条批注", self._activate)
        detail.addWidget(self.edit)
        layout.addWidget(self.detail)
        self.detail.hide()
        for box in (self.page, self.kind, self.color):
            box.currentIndexChanged.connect(self.render)
        self.query.textChanged.connect(self.render)
        self.combine.toggled.connect(self.render)
        self.list.currentRowChanged.connect(self.describe)
        self.query.returnPressed.connect(self.next)

    def _activate(self):
        item = self.list.currentItem()
        if item:
            self.list.itemDoubleClicked.emit(item)

    def next(self):
        if self.groups and self.scan is None and not self.changed:
            row = (self.list.currentRow() + 1) % len(self.groups)
            self.list.setCurrentRow(row)
            self.list.itemClicked.emit(self.list.item(row))

    def reset(self):
        for box in (self.page, self.kind, self.color):
            with QSignalBlocker(box):
                box.setCurrentIndex(0)
        with QSignalBlocker(self.query):
            self.query.clear()
        self.render()

    def detach(self):
        if self.view:
            self.view.annotated.disconnect(self.invalidate)
        self.view = self.scan = None
        self.changed.clear()
        self.records.clear()
        self.pages.clear()
        self.groups.clear()
        self.list.clear()
        self.body.clear()
        self.preview.clear()
        self.reset()

    def invalidate(self, index):
        if self.scan is not None:
            # Never resume a live annotation iterator after a PDF mutation.
            self.scan.close()
        self.changed.add(index)
        self.countChanged.emit(0)

    def start(self, view, partial=False):
        if self.view is not view:
            self.detach()
            self.view = view
            view.annotated.connect(self.invalidate)
        if not partial or self.scan is not None or not self.changed:
            self.pages.clear()
            indices = range(len(view.doc.pdf))
        else:
            indices = sorted(self.changed)
        self.changed.clear()
        self.scan = self._collect(indices)
        self.status.setText("正在整理批注…")
        self.countChanged.emit(0)
        self.list.setEnabled(False)
        self.detail.hide()

    def _collect(self, indices):
        doc = self.view.doc
        can_copy = doc.allowed(fitz.PDF_PERM_COPY)
        for i in indices:
            notes = []
            try:
                for note in _read_page(doc.pdf[i], can_copy):
                    notes.append(note)
                    yield i
            except Exception as exc:
                self.view.message.emit(f"无法读取第 {i+1} 页批注 · {exc}")
            self.pages[i] = notes
            yield i

    def advance(self):
        deadline = time.monotonic() + 0.009
        page = 0
        while time.monotonic() < deadline:
            try:
                page = next(self.scan)
            except StopIteration:
                self.scan = None
                self.populate()
                return True
        self.status.setText(f"整理中  ·  第 {page+1} 页")
        return False

    def populate(self):
        self.records = [note for notes in self.pages.values() for note in notes]
        pages = [(f"第 {i+1} 页", i) for i, notes in self.pages.items() if notes]
        kinds = sorted({(n.label, n.kind) for n in self.records})
        colors = sorted({(n.color or "无色", n.color) for n in self.records})
        for box, title, options in (
            (self.page, "全部页", [("当前页", -1), *pages]),
            (self.kind, "全部类型", kinds),
            (self.color, "全部颜色", colors),
        ):
            with QSignalBlocker(box):
                selected = box.currentData()
                previous = box.currentText()
                box.clear()
                box.addItem(title)
                for label, value in options:
                    if box is self.color:
                        box.addItem(_swatch(value), label, value)
                    else:
                        box.addItem(label, value)
                if selected is not None and box.findData(selected) < 0:
                    # A deletion must not silently broaden the next export.
                    box.addItem(previous, selected)
                box.setCurrentIndex(max(0, box.findData(selected)))
        self.list.setEnabled(True)
        self.render()

    def render(self):
        if not self.view or self.scan is not None or self.changed:
            return
        page, kind, color = (box.currentData() for box in (self.page, self.kind, self.color))
        query = self.query.text().strip().casefold()
        self.clear.setEnabled(bool(query) or any(x is not None for x in (page, kind, color)))
        self.current = self.view.current
        if page == -1:
            page = self.current
        grouped = {}
        count = 0
        for n in self.records:
            if (page is not None and page != n.page) or (kind and kind != n.kind):
                continue
            if color is not None and color != n.color:
                continue
            if query and query not in f"{n.text} {n.author} {n.label} {n.color}".casefold():
                continue
            count += 1
            if self.combine.isChecked() and n.kind == "Ink" and not n.comment:
                key = n.page, n.color, n.author
            else:
                key = n.page, n.xref
            grouped.setdefault(key, []).append(n)
        previous = self.list.currentRow()
        selected = self.groups[previous][0] if 0 <= previous < len(self.groups) else None
        self.groups = list(grouped.values())
        self.list.setUpdatesEnabled(False)
        self.list.clear()
        for notes in self.groups:
            n = notes[0]
            title = n.header(len(notes))
            caption = " ".join(n.text.split())
            if len(notes) > 1:
                caption = f"首笔在{n.place} · 双击展开"
            item = QListWidgetItem(_swatch(n.color), f"{title}\n{caption[:110]}")
            item.setToolTip(f"{escape(title)}  {n.color}<br>{escape(n.text[:500])}")
            item.setSizeHint(QSize(0, 60))
            self.list.addItem(item)
            if selected and n.page == selected.page and n.xref == selected.xref:
                self.list.setCurrentItem(item)
        self.list.setUpdatesEnabled(True)
        self.list.setVisible(bool(count))
        self.empty.setVisible(not count)
        self.empty.setText("没有符合条件的批注" if self.records else "此文档暂无批注")
        total = len(self.records)
        shown = str(total) if count == total else f"{count} / {total}"
        self.status.setText(f"{shown} 条" + (f" · {len(grouped)} 组" if count > len(grouped) else ""))
        self.countChanged.emit(count)

    def sync(self):
        if self.view and self.page.currentData() == -1 and self.current != self.view.current:
            self.render()

    def describe(self, row):
        valid = 0 <= row < len(self.groups)
        self.detail.setVisible(valid)
        if valid:
            notes = self.groups[row]
            n = notes[0]
            show_ink = n.kind == "Ink" and not n.comment and self.view.doc.allowed(fitz.PDF_PERM_COPY)
            if show_ink:
                try:
                    image = _ink_image(self.view.doc.pdf[n.page], notes)
                    self.preview.setPixmap(QPixmap.fromImage(image.scaled(
                        max(90, self.width() - 56), 85, Qt.KeepAspectRatio, Qt.SmoothTransformation
                    )))
                except Exception:
                    show_ink = False
            self.preview.setVisible(show_ink)
            self.body.setVisible(not show_ink)
            info = f"{n.place}  ·  {n.color or '无色'}"
            self.body.setPlainText(info + ("\n" + n.text if n.text != n.place else ""))
            self.edit.setIcon(icon("List" if len(notes) > 1 else "Pencil"))
            self.edit.setToolTip("展开单笔" if len(notes) > 1 else "编辑这条批注")
            self.edit.setAccessibleName(self.edit.toolTip())

    def locate(self, item, edit=False):
        row = self.list.row(item)
        if self.scan is not None or self.changed or not 0 <= row < len(self.groups):
            return
        group = self.groups[row]
        n = group[0]
        self.view.jump(n.page, n.rect)
        self.view.selected = (n.page, n.xref)
        self.view.viewport().update()
        if edit:
            if len(group) > 1:
                self.combine.setChecked(False)
                self.list.setCurrentRow(next(i for i, items in enumerate(self.groups) if items[0] is n))
            else:
                self.view.request.emit("properties", n.page, n.xref)

    def export(self):
        if self.scan is not None or self.changed or not self.groups:
            return
        from page_tools import _output, _progress, _source_check

        doc = self.view.doc
        if not doc.allowed(fitz.PDF_PERM_COPY):
            self.view.message.emit("此文档限制复制，无法导出批注内容")
            return
        name, selected = QFileDialog.getSaveFileName(
            self, "导出当前批注结果", "批注笔记", "离线网页，含手写图 (*.html);;Markdown，文字摘要 (*.md)"
        )
        if not name:
            return
        try:
            path = Path(name)
            if path.suffix.lower() not in (".md", ".html"):
                path = Path(name + (".md" if "*.md" in selected else ".html"))
                if path.exists():
                    raise FileExistsError(f"{path.name} 已存在，请选用其他名称。")
            _source_check(path, [doc.path])
            total = sum(map(len, self.groups))
            with _output(path, replace=path.exists()) as tmp, _progress(self, "正在导出批注", total) as report:
                _write_report(tmp, doc, self.groups, report)
                report(total)
            self.view.message.emit(f"已导出 {total} 条批注 · {path.name}")
        except InterruptedError:
            return
        except Exception as exc:
            self.view.message.emit(f"导出失败 · {exc}")


def _ink_image(page, notes, report=None, offset=0):
    """Compose only matching annotation appearances, without the page or other notes."""
    region = fitz.Rect()
    for note in notes:
        region |= note.rect
    region *= page.rotation_matrix
    zoom = min(2, 1200 / max(1, region.width, region.height))
    matrix = fitz.Matrix(zoom, zoom)
    bounds = (region * matrix).irect
    canvas = QImage(bounds.width + 4, bounds.height + 4, QImage.Format_RGB32)
    canvas.fill(Qt.white)
    painter = QPainter(canvas)
    try:
        wanted = {n.xref for n in notes}
        annotations = (a for a in iter_annotations(page) if a.xref in wanted) if len(notes) > 1 else (
            page.load_annot(notes[0].xref),
        )
        for index, annot in enumerate(annotations):
            if report and index % 32 == 0:
                report(offset + index)
            pix = annot.get_pixmap(matrix=matrix, alpha=True)
            piece = QImage(pix.samples_mv, pix.width, pix.height, pix.stride, QImage.Format_RGBA8888_Premultiplied)
            painter.drawImage(pix.x - bounds.x0 + 2, pix.y - bounds.y0 + 2, piece)
    finally:
        painter.end()
    return canvas


def _encode_png(canvas):
    data = QBuffer()
    data.open(QIODevice.WriteOnly)
    if not canvas.save(data, "PNG"):
        raise OSError("无法生成手写预览。")
    return bytes(data.data().toBase64()).decode("ascii")


def _markdown(text):
    return re.sub(r"([\\\[\]*_])", r"\\\1", escape(text))


def _write_report(path, doc, groups, report):
    title = (Path(doc.path).stem if doc.path else "未命名") + " · 批注笔记"
    web = path.suffix.lower() == ".html"
    written = 0
    with path.open("w", encoding="utf-8") as stream:
        if web:
            stream.write(
                '<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
                '<meta name="viewport" content="width=device-width,initial-scale=1">'
                f"<title>{escape(title)}</title><style>body{{max-width:760px;margin:36px auto;"
                "font:16px/1.6 system-ui;color:#263445;padding:0 20px}h1{font-size:24px}"
                "article{border-top:1px solid #dce2e8;break-inside:avoid;padding:16px 0}"
                "h2{font-size:16px;margin:0}small{color:#637184}p{white-space:pre-wrap;overflow-wrap:anywhere}"
                "img{display:block;max-width:100%;max-height:560px;margin:10px 0}</style>"
                f"<h1>{escape(title)}</h1>"
            )
        else:
            stream.write(f"# {_markdown(title)}\n\n")
        for notes in groups:
            if written % 32 == 0:
                report(written)
            n = notes[0]
            header = n.header(len(notes))
            location = ("首笔在" if len(notes) > 1 else "") + n.place
            details = f"{location} · {n.color or '无色'}"
            content = "\n".join(filter(None, (n.comment, n.excerpt)))
            if web:
                stream.write(f"<article><h2>{escape(header)}</h2><small>{details}</small>")
                if content:
                    stream.write(f"<p>{escape(content)}</p>")
                if n.kind == "Ink":
                    png = _encode_png(_ink_image(doc.pdf[n.page], notes, report, written))
                    stream.write(f'<img alt="手写批注" src="data:image/png;base64,{png}">')
                stream.write("</article>\n")
            else:
                stream.write(f"## {_markdown(header)}\n\n{details}\n\n")
                if content:
                    stream.write("> " + _markdown(content).replace("\n", "\n> ") + "\n\n")
            written += len(notes)
        if web:
            stream.write("</html>")

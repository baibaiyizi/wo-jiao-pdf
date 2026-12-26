"""Read-only comparison of the open PDF and a second local document."""

from dataclasses import dataclass
from pathlib import Path
from time import strftime
from unicodedata import normalize

import pymupdf as fitz
from PIL import Image, ImageChops, ImageFilter
from PySide6.QtCore import QSignalBlocker, QSize, Qt, QTimer
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
)

from page_tools import _destination, _output, _progress
from style import BRAND, icon

LONG_EDGE = 1200
THRESHOLD = 18
LIMIT = f"逐页对齐，按长边 {LONG_EDGE} 像素比较可见内容和批注。细小变化可能漏检，增删页不会自动重排。"


@dataclass(frozen=True)
class Finding:
    reason: str
    ratio: float | None = None

    @property
    def changed(self):
        return bool(self.reason)

    @property
    def detail(self):
        if not self.reason:
            return "未发现差异"
        if not self.ratio:
            return self.reason
        area = "<0.01%" if self.ratio < 0.0001 else f"{self.ratio:.2%}"
        return f"{self.reason}   ·   像素差异 {area}"


def _bitmap(page, scale):
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), colorspace=fitz.csRGB, alpha=False, annots=True)
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def compare_page(left, right, index):
    """The only high-memory result is the requested pair and its difference mask."""
    if not 0 <= index < max(len(left), len(right)):
        raise IndexError("页码超出范围。")
    pages = [pdf[index] if index < len(pdf) else None for pdf in (left, right)]
    edge = max(max(page.rect.width, page.rect.height) for page in pages if page is not None)
    if not 0.01 < edge < 10_000_000:
        raise ValueError(f"第 {index + 1} 页尺寸无效。")
    images = [_bitmap(p, LONG_EDGE / edge) if p is not None else None for p in pages]
    if pages[0] is None or pages[1] is None:
        reason = "仅对照文档有此页" if pages[0] is None else "仅当前文档有此页"
        return Finding(reason), images, None
    a, b = pages
    width = max(im.width for im in images)
    height = max(im.height for im in images)
    for i, image in enumerate(images):
        if image.size != (width, height):
            images[i] = Image.new("RGB", (width, height), "white")
            images[i].paste(image)
    rgb = ImageChops.difference(*images).split()
    peak = ImageChops.lighter(ImageChops.lighter(rgb[0], rgb[1]), rgb[2])
    mask = peak.point(lambda n: 255 if n > THRESHOLD else 0)
    ratio = mask.histogram()[255] / (width * height)
    changes = []
    if abs(a.rect.width - b.rect.width) > 0.1 or abs(a.rect.height - b.rect.height) > 0.1:
        changes.append("尺寸")
    if ratio:
        changes.append("画面")
    if all(pdf.permissions & fitz.PDF_PERM_COPY for pdf in (left, right)):
        if normalize("NFC", a.get_text()) != normalize("NFC", b.get_text()):
            changes.append("文字")
    reason = "、".join(changes) + "不同" if changes else ""
    return Finding(reason, ratio), images, mask if ratio else None


def tinted(image, mask, side):
    if mask is None:
        return image
    color = "#e64836" if side == 0 else "#1469d2"
    return Image.composite(Image.new("RGB", image.size, color), image, mask)


def write_report(findings, names, destination, *, replace=False):
    """A compact PDF with a page-by-page summary, never copies the original page images."""
    with fitz.open() as report:
        count = sum(f.changed for f in findings)
        for offset in range(0, len(findings), 24):
            page = report.new_page(width=595, height=842)
            navy, gray, accent = (0.15, 0.22, 0.29), (0.34, 0.39, 0.44), (0.72, 0.22, 0.09)

            def label(x, y, value, size=10, color=navy):
                page.insert_text(
                    (x, y),
                    value,
                    fontname="helv" if value.isascii() else "china-s",
                    fontsize=size,
                    color=color,
                )

            label(39, 49, f"{BRAND}  /  文档比较", 18)
            label(450, 48, strftime("%Y-%m-%d %H:%M"), 10, gray)
            for i, name in enumerate(names):
                display = name if len(name) <= 44 else name[:22] + "…" + name[-21:]
                label(39, 77 + i * 18, ("当前文档    " if i == 0 else "对照文档    ") + display)
            label(39, 125, f"比较 {len(findings)} 页，其中 {count} 页有差异", 12, accent)
            label(
                39,
                147,
                f"按相同页码比较，长边 {LONG_EDGE} 像素。像素比例按高亮扩展前的差异面积计算。",
                9,
                gray,
            )
            label(
                39,
                163,
                "文字比较限可提取的文本。微小差异可能漏检，未比较附件、元数据和不可见的批注详情。",
                9,
                gray,
            )
            page.draw_rect((38, 179, 557, 204), color=None, fill=(0.92, 0.94, 0.96))
            label(51, 196, "页码")
            label(114, 196, "比较结果")
            for row, finding in enumerate(findings[offset : offset + 24]):
                y = 222 + row * 24
                label(51, y, str(offset + row + 1), 10, gray)
                label(114, y, finding.detail, 10, accent if finding.changed else gray)
                page.draw_line((38, y + 7), (557, y + 7), color=(0.88, 0.9, 0.92), width=0.6)
            label(500, 813, f"{offset // 24 + 1} / {(len(findings) + 23) // 24}", 10, gray)
        with _output(destination, replace=replace) as temp:
            report.save(str(temp), deflate=True, garbage=3)


def _button(label, fn, symbol=None):
    button = QPushButton(label)
    button.setAutoDefault(False)
    button.setMinimumHeight(38)
    if symbol:
        button.setIcon(icon(symbol))
        button.setIconSize(QSize(17, 17))
    button.clicked.connect(lambda _: fn())
    return button


class CompareDialog(QDialog):
    def __init__(self, parent, doc, second, index):
        super().__init__(parent)
        self.setWindowTitle("比较文档")
        self.setStyleSheet("QPushButton{padding: 6px 9px;}")
        size = self.screen().availableGeometry()
        self.resize(min(1210, size.width() - 40), min(860, size.height() - 90))
        self.pdfs = doc.pdf, second
        self.paths = doc.path, second.name
        self.names = [Path(p).name if p else "未命名文档" for p in self.paths]
        self.count = max(map(len, self.pdfs))
        self.index = index
        self.findings = {}
        self.cursor = 0
        self.scanner = QTimer(self, interval=35)
        self.scanner.timeout.connect(self.scan_one)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 14, 16, 14)
        outer.setSpacing(10)
        row = QHBoxLayout()
        outer.addLayout(row)
        self.prev = _button("", lambda: self.show_page(self.index - 1), "ChevronLeft")
        self.next = _button("", lambda: self.show_page(self.index + 1), "ChevronRight")
        for button, label in ((self.prev, "上一页"), (self.next, "下一页")):
            button.setAccessibleName(label)
            button.setToolTip(label)
            button.setFixedWidth(38)
        row.addWidget(self.prev)
        self.page_number = QSpinBox()
        self.page_number.setRange(1, self.count)
        self.page_number.setKeyboardTracking(False)
        self.page_number.setSuffix(f" / {self.count}")
        self.page_number.setAccessibleName("页码")
        self.page_number.valueChanged.connect(lambda n: self.show_page(n - 1))
        row.addWidget(self.page_number)
        row.addWidget(self.next)
        row.addSpacing(8)
        row.addWidget(_button("上一处差异", lambda: self.jump_difference(-1), "ChevronsLeft"))
        row.addWidget(_button("下一处差异", lambda: self.jump_difference(1), "ChevronsRight"))
        row.addStretch()
        self.mark = QCheckBox("高亮差异")
        self.mark.setChecked(True)
        self.mark.toggled.connect(self.redraw)
        row.addWidget(self.mark)
        self.zoom = QComboBox()
        self.zoom.setAccessibleName("缩放")
        self.zoom.addItems(["适合页面", "适合宽度", "50%", "75%", "100%", "150%", "200%"])
        self.zoom.currentIndexChanged.connect(self.redraw)
        row.addWidget(self.zoom)
        self.scrollers, self.sheets = [], []
        panes = QHBoxLayout()
        panes.setSpacing(10)
        outer.addLayout(panes, 1)
        for i, title in enumerate(("当前文档", "对照文档")):
            pane = QVBoxLayout()
            panes.addLayout(pane, 1)
            heading = QLabel(f"{title}   ·   {len(self.pdfs[i])} 页")
            heading.setStyleSheet("font-weight:600;color:" + ("#b93f29" if not i else "#205eb5"))
            pane.addWidget(heading)
            filename = QLabel(self.names[i])
            filename.setTextFormat(Qt.TextFormat.PlainText)
            filename.setToolTip(self.paths[i] or self.names[i])
            filename.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            pane.addWidget(filename)
            scroll = QScrollArea()
            scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
            scroll.setStyleSheet("QScrollArea{border:0;background:#e7ebef;border-radius:8px;}")
            sheet = QLabel()
            sheet.setAlignment(Qt.AlignmentFlag.AlignCenter)
            sheet.setStyleSheet("background:white;color:#526175;")
            scroll.setWidget(sheet)
            pane.addWidget(scroll, 1)
            self.scrollers.append(scroll)
            self.sheets.append(sheet)
        for src, dest in ((0, 1), (1, 0)):
            for bar in ("horizontalScrollBar", "verticalScrollBar"):
                other = getattr(self.scrollers[dest], bar)()
                getattr(self.scrollers[src], bar)().valueChanged.connect(other.setValue)
        footer = QHBoxLayout()
        outer.addLayout(footer)
        self.detail = QLabel()
        self.detail.setWordWrap(True)
        footer.addWidget(self.detail, 1)
        self.status = QLabel()
        footer.addWidget(self.status)
        self.pause = _button("暂停", self.toggle)
        footer.addWidget(self.pause)
        self.report = _button("导出报告", self.export, "FileDown")
        footer.addWidget(self.report)
        footer.addWidget(_button("关闭", self.accept))
        note = LIMIT
        if not all(pdf.permissions & fitz.PDF_PERM_COPY for pdf in self.pdfs):
            note += " 文档权限限制，未比较文字，不可导出报告。"
            self.report.setEnabled(False)
        note_label = QLabel(note)
        note_label.setWordWrap(True)
        note_label.setStyleSheet("color:#586676;font-size:12px;")
        outer.addWidget(note_label)
        self.images = []
        self.mask = None
        self.resize_timer = QTimer(self, interval=65, singleShot=True)
        self.resize_timer.timeout.connect(self.redraw)
        self.show_page(index)
        if self.images:
            self.toggle()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "resize_timer"):
            self.resize_timer.start()

    def done(self, result):
        self.scanner.stop()
        self.resize_timer.stop()
        super().done(result)

    def toggle(self):
        if self.scanner.isActive():
            self.scanner.stop()
        elif len(self.findings) < self.count:
            self.scanner.start()
        self.update_status()

    def update_status(self):
        n = len(self.findings)
        if n >= self.count:
            self.scanner.stop()
        self.pause.setEnabled(n < self.count)
        self.pause.setText("暂停" if self.scanner.isActive() else "继续")
        if n == self.count:
            self.pause.hide()
        self.status.setText(
            f"已比对 {n}/{self.count} 页   ·   {sum(f.changed for f in self.findings.values())} 页不同"
        )

    def inspect(self, index):
        if index not in self.findings:
            self.findings[index] = compare_page(*self.pdfs, index)[0]
        return self.findings[index]

    def scan_one(self):
        try:
            while self.cursor in self.findings:
                self.cursor += 1
            if self.cursor < self.count:
                self.inspect(self.cursor)
            self.update_status()
        except Exception as error:
            self.scanner.stop()
            self.update_status()
            QMessageBox.warning(self, "比较已暂停", f"无法比较第 {self.cursor + 1} 页。\n{error}")

    def show_page(self, index):
        if not 0 <= index < self.count:
            return
        try:
            finding, images, mask = compare_page(*self.pdfs, index)
            self.images = images
            self.mask = (
                mask.filter(ImageFilter.MaxFilter(5)).point(lambda v: int(v * 0.53))
                if mask is not None
                else None
            )
            self.findings[index] = finding
            self.index = index
            self.detail.setText(f"第 {index + 1} 页   ·   {finding.detail}")
            self.detail.setStyleSheet(
                "font-weight:600;color:" + ("#b93f29" if finding.changed else "#2b6e57")
            )
            self.prev.setEnabled(index > 0)
            self.next.setEnabled(index + 1 < self.count)
            self.redraw()
            for area in self.scrollers:
                area.verticalScrollBar().setValue(0)
                area.horizontalScrollBar().setValue(0)
            self.update_status()
        except Exception as error:
            self.scanner.stop()
            QMessageBox.warning(self, "无法查看页面", str(error))
        with QSignalBlocker(self.page_number):
            self.page_number.setValue(self.index + 1)

    def redraw(self):
        if not self.images:
            return
        ref = next(im for im in self.images if im is not None)
        area = self.scrollers[0]
        w, h = area.width() - 24, area.height() - 24
        if min(w, h) < 10:
            return
        j = self.zoom.currentIndex()
        factor = [min(w / ref.width, h / ref.height), w / ref.width, 0.50, 0.75, 1, 1.5, 2][j]
        size = QSize(max(1, int(ref.width * factor)), max(1, int(ref.height * factor)))
        for i, (image, label) in enumerate(zip(self.images, self.sheets)):
            if image is None:
                label.setText("此文档没有这一页")
            else:
                img = tinted(image, self.mask if self.mark.isChecked() else None, i)
                qimage = QImage(
                    img.tobytes(), img.width, img.height, 3 * img.width, QImage.Format.Format_RGB888
                )
                label.setPixmap(
                    QPixmap.fromImage(
                        qimage.scaled(
                            size,
                            Qt.AspectRatioMode.IgnoreAspectRatio,
                            Qt.TransformationMode.SmoothTransformation,
                        )
                    )
                )
            label.resize(size)

    def jump_difference(self, step):
        active = self.scanner.isActive()
        self.scanner.stop()
        try:
            with _progress(self, "正在查找差异页…", self.count) as report:
                for k in range(1, self.count):
                    report(k - 1)
                    number = (self.index + k * step) % self.count
                    if self.inspect(number).changed:
                        self.show_page(number)
                        return
            self.detail.setText("仅当前页有差异" if self.inspect(self.index).changed else "未发现差异页")
        except InterruptedError:
            pass
        except Exception as e:
            QMessageBox.warning(self, "无法定位差异", str(e))
        finally:
            if active:
                self.scanner.start()
            self.update_status()

    def export(self):
        active = self.scanner.isActive()
        self.scanner.stop()
        try:
            base = Path(self.paths[0]) if self.paths[0] else Path.home() / self.names[0]
            dest = _destination(
                self, "导出差异报告", base.with_name(base.stem + "-差异报告.pdf"), "pdf", self.paths
            )
            if not dest:
                return
            with _progress(self, "正在比较剩余页面…", self.count) as report:
                for i in range(self.count):
                    report(i)
                    self.inspect(i)
            write_report([self.findings[i] for i in range(self.count)], self.names, dest, replace=True)
            QMessageBox.information(self, "报告已保存", str(dest))
        except InterruptedError:
            pass
        except Exception as e:
            QMessageBox.warning(self, "报告生成失败", str(e))
        finally:
            if active:
                self.scanner.start()
            self.update_status()


def compare(parent, doc, index):
    path, _ = QFileDialog.getOpenFileName(parent, "选择对照文档", "", "PDF 文档 (*.pdf)")
    if not path:
        return
    try:
        with fitz.open(path) as other:
            if not other.is_pdf:
                raise ValueError("请选择 PDF 文档。")
            if other.needs_pass:
                prompt = "请输入对照文档的打开密码。"
                while True:
                    pw, ok = QInputDialog.getText(
                        parent, "解锁对照文档", prompt, QLineEdit.EchoMode.Password
                    )
                    if not ok:
                        return
                    if other.authenticate(pw):
                        break
                    prompt = "密码错误，请重新输入。"
            if not len(other):
                raise ValueError("对照文档没有可显示的页面。")
            dialog = CompareDialog(parent, doc, other, index)
            try:
                dialog.exec()
            finally:
                dialog.scanner.stop()
                dialog.resize_timer.stop()
                dialog.deleteLater()
    except Exception as error:
        QMessageBox.warning(parent, "无法比较文档", str(error))

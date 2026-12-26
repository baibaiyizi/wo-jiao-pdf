"""Page operations and file conversions. Page numbers in Python are zero based."""

from __future__ import annotations

import io
import math
import os
import re
import tempfile
from contextlib import contextmanager
from pathlib import Path

import pymupdf as fitz
from PySide6.QtCore import QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListView,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)
from style import BRAND

IMAGE_FILTER = "图像 (*.png *.jpg *.jpeg *.bmp *.tif *.tiff *.webp *.gif)"
PDF_FILTER = "PDF 文档 (*.pdf)"
MM = 72 / 25.4


def page_range(text, count):
    """Parse '1, 3-5, 8' without allowing invalid or repeated pages."""
    if not text.strip() or text.strip() == "全部":
        return list(range(count))
    pages = []
    for part in re.split(r"[,，、]", text):
        m = re.fullmatch(r"\s*(\d+)\s*(?:[-–—至]\s*(\d+))?\s*", part)
        if not m:
            raise ValueError("页码格式错误，请输入如 1-3, 5, 8。")
        first, last = int(m[1]), int(m[2] or m[1])
        if not 1 <= first <= last <= count:
            raise ValueError(f"请输入 1 至 {count} 之间的页码，范围需从小到大。")
        pages.extend(range(first - 1, last))
    if len(set(pages)) != len(pages):
        raise ValueError("所选页码有重复。")
    return pages


def page_text(pages):
    result = []
    start = end = None
    for p in pages:
        if start is not None and p != end + 1:
            result.append(str(start + 1) if start == end else f"{start + 1}-{end + 1}")
            start = None
        if start is None:
            start = p
        end = p
    if start is not None:
        result.append(str(start + 1) if start == end else f"{start + 1}-{end + 1}")
    return ", ".join(result)


def _permission(pdf, permission):
    if not pdf.permissions & permission:
        raise PermissionError("此 PDF 的文档权限不允许该操作。")


@contextmanager
def _output(path, *, replace=False):
    """Write beside the destination. Publish only a completed output."""
    path = Path(path)
    if not replace and path.exists():
        raise FileExistsError(f"文件已存在，未覆盖：{path.name}")
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".ink-", suffix=path.suffix)
    os.close(fd)
    tmp = Path(name)
    try:
        yield tmp
        if not tmp.stat().st_size:
            raise ValueError("输出文件为空。")
        if replace:
            os.replace(tmp, path)
        elif os.name == "nt":
            os.rename(tmp, path)
        else:
            os.link(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


@contextmanager
def _progress(parent, label, total):
    dialog = QProgressDialog(label, "取消", 0, total, parent)
    dialog.setWindowTitle(BRAND)
    dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
    dialog.setMinimumDuration(450)
    dialog.setAutoClose(False)
    dialog.setAutoReset(False)

    def report(n):
        dialog.setValue(n)
        if dialog.wasCanceled():
            raise InterruptedError

    try:
        yield report
    finally:
        dialog.close()
        dialog.deleteLater()


def _source_check(path, inputs):
    for source in inputs:
        if source and (
            Path(path).resolve() == Path(source).resolve()
            or (Path(path).exists() and Path(source).exists() and os.path.samefile(path, source))
        ):
            raise ValueError("请选择新的文件名，原文件将保留。")


def _destination(parent, title, proposed, ext, inputs):
    name, _ = QFileDialog.getSaveFileName(parent, title, str(proposed), f"{ext.upper()} (*.{ext})")
    if not name:
        return None
    path = Path(name)
    if path.suffix.lower() != "." + ext:
        path = Path(name + "." + ext)
        if path.exists():
            raise FileExistsError(f"{path.name} 已存在，请使用其他名称。")
    _source_check(path, inputs)
    return path


def _copy(pdf, pages):
    # select() keeps document-level metadata and adjusts outlines.
    out = fitz.open(stream=pdf.tobytes())
    if pages != list(range(pdf.page_count)):
        out.select(pages)
    return out


def _write_pdf(pdf, path, password=None, replace=False):
    kwargs = {}
    if password:
        if len(password.encode("utf-8")) > 40:
            raise ValueError("密码过长，请使用不超过 40 个 UTF-8 字节的密码。")
        kwargs.update(encryption=fitz.PDF_ENCRYPT_AES_256, owner_pw=password, user_pw=password)
    with _output(path, replace=replace) as tmp:
        pdf.save(str(tmp), garbage=3, deflate=True, use_objstms=True, **kwargs)


def pdf_copy(pdf, pages, path, kind="extract", *, password=None, dpi=0, replace=False):
    _permission(pdf, fitz.PDF_PERM_COPY)
    with _copy(pdf, pages) as out:
        if kind == "flatten":
            out.bake(annots=True, widgets=True)
        elif kind == "compress" and dpi:
            out.rewrite_images(dpi_threshold=int(dpi * 1.25), dpi_target=dpi, quality=82, bitonal=False)
        _write_pdf(out, path, password, replace)


def _image_pages(pdf, filename, at):
    from PIL import Image, ImageOps, ImageSequence

    with Image.open(filename) as image:
        for frame in ImageSequence.Iterator(image):
            pic = ImageOps.exif_transpose(frame)
            # Use a consistent physical page size, retaining the original resolution.
            scale = min(595 / min(pic.size), 842 / max(pic.size))
            w, h = (max(1, v * scale) for v in pic.size)
            page = pdf.new_page(pno=at, width=w, height=h)
            if image.format == "JPEG" and image.getexif().get(274, 1) == 1:
                page.insert_image(page.rect, filename=str(filename))
            else:
                data = io.BytesIO()
                pic.convert("RGBA" if "A" in pic.getbands() or "transparency" in pic.info else "RGB").save(
                    data, format="PNG"
                )
                page.insert_image(page.rect, stream=data.getvalue())
            at += 1
    return at


def insert_files(pdf, files, at, passwords=None, progress=None):
    if not 0 <= at <= pdf.page_count:
        raise ValueError("插入位置超出文档范围。")
    for i, filename in enumerate(files):
        if progress:
            progress(i)
        if Path(filename).suffix.lower() != ".pdf":
            at = _image_pages(pdf, filename, at)
            continue
        with fitz.open(filename) as src:
            if not src.is_pdf:
                raise ValueError(f"无法读取 PDF：{Path(filename).name}")
            if src.needs_pass and not src.authenticate((passwords or {}).get(str(filename), "")):
                raise ValueError(f"密码不正确：{Path(filename).name}")
            _permission(src, fitz.PDF_PERM_COPY)
            n = src.page_count
            pdf.insert_pdf(src, start_at=at)
            at += n
    return at


def crop(pdf, pages, margins):
    """Margins in mm, in display order (left, top, right, bottom). None resets."""
    targets = []
    for n in pages:
        p = pdf[n]
        if margins is None:
            box = fitz.Rect(p.mediabox.x0, 0, p.mediabox.x1, p.mediabox.height)
        else:
            l, t, r, b = [v * MM for v in margins]
            screen = fitz.Rect(l, t, p.rect.width - r, p.rect.height - b)
            if min(screen.width, screen.height) < 10:
                raise ValueError(f"裁剪边距超过第 {n + 1} 页尺寸。")
            base = p.cropbox_position
            box = screen * p.derotation_matrix + (base.x, base.y, base.x, base.y)
        targets.append((n, box))
    for n, box in targets:
        pdf[n].set_cropbox(box)


def imprint(pdf, pages, text, size, opacity, position, start=1):
    """Place page numbers and watermarks relative to the displayed page."""
    if not text.strip():
        raise ValueError("请输入内容。")
    for i, n in enumerate(pages):
        label = text.replace("{页码}", str(start + i)).replace("{总页数}", str(len(pages)))
        page = pdf[n]
        face = "helv" if label.isascii() else "china-s"
        length = fitz.get_text_length(label, fontname=face, fontsize=size)
        scale = min(1, page.rect.width * 0.90 / max(length, 1))
        width, pt = length * scale, size * scale
        x, y = (page.rect.width - width) / 2, page.rect.height / 2 + pt * 0.35
        if position in ("底部居中", "右下角"):
            y = page.rect.height - max(pt * 0.65, 18)
        if position == "顶部居中":
            y = pt + 16
        if position == "右下角":
            x = page.rect.width - width - 18
        origin = fitz.Point(x, y) * page.derotation_matrix
        morph = None
        if position == "居中倾斜":
            center = fitz.Point(page.rect.width / 2, page.rect.height / 2)
            morph = (center * page.derotation_matrix, fitz.Matrix(32))
        page.insert_text(
            origin,
            label,
            fontsize=pt,
            fontname=face,
            color=(0.20, 0.23, 0.27),
            fill_opacity=opacity,
            rotate=page.rotation,
            morph=morph,
        )


def reorder(pdf, selected, dest):
    """Move selected pages, preserving their order, before the original slot dest."""
    moving = set(selected)
    order = [p for p in range(pdf.page_count) if p not in moving]
    target = dest - sum(x < dest for x in moving)
    order[target:target] = sorted(moving)
    if order != list(range(pdf.page_count)):
        pdf.select(order)
    return list(range(target, target + len(moving)))


def _clean(text):
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "", text)


def to_word(pdf, pages, dest, *, replace=False, progress=None):
    """Reflow text and illustrations in reading order into editable Word paragraphs."""
    from docx import Document
    from docx.shared import Pt, RGBColor
    from docx.oxml.ns import qn
    from PIL import Image

    _permission(pdf, fitz.PDF_PERM_COPY)
    word = Document()
    section = word.sections[0]
    section.left_margin = section.right_margin = Pt(42)
    section.top_margin = section.bottom_margin = Pt(40)
    line_width = section.page_width.pt - 84
    for i, n in enumerate(pages):
        if progress:
            progress(i)
        if i:
            word.add_page_break()
        page = pdf[n]
        for block in page.get_text("dict", sort=True)["blocks"]:
            if block["type"] == 1:
                with Image.open(io.BytesIO(block["image"])) as image:
                    buf = io.BytesIO()
                    image.convert("RGB").save(buf, "PNG")
                    w = min(
                        line_width,
                        max(8, block["bbox"][2] - block["bbox"][0]),
                        680 * image.width / image.height,
                    )
                    word.add_picture(buf, width=Pt(w))
                continue
            if not block.get("lines"):
                continue
            para = word.add_paragraph()
            para.paragraph_format.space_after = Pt(5)
            for j, line in enumerate(block["lines"]):
                if j:
                    para.add_run().add_break()
                for span in line["spans"]:
                    run = para.add_run(_clean(span["text"]))
                    run.bold = bool(span["flags"] & 16)
                    run.italic = bool(span["flags"] & 2)
                    run.font.size = Pt(max(5, min(72, span["size"])))
                    run.font.color.rgb = RGBColor.from_string(f"{span['color'] & 0xFFFFFF:06X}")
                    run.font.name = "Times New Roman"
                    run._element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")
    with _output(dest, replace=replace) as tmp:
        word.save(tmp)


def to_excel(pdf, pages, dest, *, strategy="lines", replace=False, progress=None):
    """Each detected grid becomes a separate sheet. Input is data, never a formula."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    _permission(pdf, fitz.PDF_PERM_COPY)
    book = Workbook()
    book.remove(book.active)
    header_fill = PatternFill("solid", fgColor="31415C")
    header_font = Font(name="Microsoft YaHei", bold=True, color="FFFFFF")
    alignment = Alignment(vertical="center", wrap_text=True)
    for i, n in enumerate(pages):
        if progress:
            progress(i)
        # PyMuPDF normalizes page rotations during table detection. Keep this off the live PDF.
        with fitz.open() as single:
            single.insert_pdf(pdf, from_page=n, to_page=n, annots=False, widgets=False, links=False)
            page = single[0]
            found = page.find_tables(use_layout=False, strategy=strategy)
            for number, table in enumerate(found.tables, 1):
                rows = table.extract()
                if not rows:
                    continue
                sheet = book.create_sheet(f"第{n + 1}页-表{number}")
                widths = {}
                for y, row in enumerate(rows, 1):
                    for x, value in enumerate(row, 1):
                        if value is None:
                            continue
                        data = _clean(str(value))
                        if len(data) > 32767:
                            raise ValueError(f"第 {n + 1} 页的单元格文字超过 Excel 长度上限。")
                        cell = sheet.cell(y, x)
                        cell.value = data
                        cell.data_type = "s"
                        cell.number_format = "@"
                        cell.alignment = alignment
                        widths[x] = max(widths.get(x, 12), min(52, len(data) + 4))
                        if y == 1:
                            cell.font = header_font
                            cell.fill = header_fill
                for index, width in widths.items():
                    sheet.column_dimensions[get_column_letter(index)].width = width
                sheet.freeze_panes = "A2"
                sheet.auto_filter.ref = sheet.dimensions
                sheet.row_dimensions[1].height = 25
    if not book.sheetnames:
        raise ValueError("所选页面没有识别到表格。请检查页码和表格类型，扫描件请先做文字识别。")
    with _output(dest, replace=replace) as tmp:
        book.save(tmp)


def to_slides(pdf, pages, dest, *, dpi=150, replace=False, progress=None):
    """One raster image per slide, centered without stretching or clipping."""
    from pptx import Presentation
    from pptx.util import Inches

    _permission(pdf, fitz.PDF_PERM_COPY)
    deck = Presentation()
    first = pdf[pages[0]].rect
    factor = 12 / max(first.width, first.height)
    width = deck.slide_width = Inches(max(1, first.width * factor))
    height = deck.slide_height = Inches(max(1, first.height * factor))
    for i, n in enumerate(pages):
        if progress:
            progress(i)
        page = pdf[n]
        scale = min(dpi / 72, math.sqrt(24_000_000 / page.rect.get_area()))
        pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale))
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        ratio = min(width / pix.width, height / pix.height)
        w, h = int(pix.width * ratio), int(pix.height * ratio)
        slide.shapes.add_picture(io.BytesIO(pix.tobytes("png")), (width - w) // 2, (height - h) // 2, w, h)
    with _output(dest, replace=replace) as tmp:
        deck.save(tmp)


def _targets(directory, names):
    paths = [Path(directory) / name for name in names]
    for path in paths:
        if path.exists():
            raise FileExistsError(f"已存在 {path.name}，请改选空文件夹。")
    return paths


def to_images(pdf, pages, directory, stem, dpi, ext, progress=None):
    _permission(pdf, fitz.PDF_PERM_COPY)
    paths = _targets(directory, [f"{stem}-{n + 1:03d}.{ext}" for n in pages])
    for i, (n, path) in enumerate(zip(pages, paths)):
        if progress:
            progress(i)
        page = pdf[n]
        if page.rect.get_area() * (dpi / 72) ** 2 > 80_000_000:
            raise ValueError(f"第 {n + 1} 页尺寸过大，请降低输出分辨率。")
        with _output(path) as tmp:
            page.get_pixmap(dpi=dpi).save(str(tmp))
    return paths


def split(pdf, pages, directory, stem, every, progress=None):
    _permission(pdf, fitz.PDF_PERM_COPY)
    chunks = [pages[i : i + every] for i in range(0, len(pages), every)]
    paths = _targets(directory, [f"{stem}-{i + 1:03d}.pdf" for i in range(len(chunks))])
    for i, (chunk, path) in enumerate(zip(chunks, paths)):
        if progress:
            progress(i)
        with fitz.open() as out:
            for group in page_text(chunk).split(", "):
                numbers = group.split("-")
                out.insert_pdf(pdf, from_page=int(numbers[0]) - 1, to_page=int(numbers[-1]) - 1)
            _write_pdf(out, path)
    return paths


def _btn(label, fn, primary=False):
    from style import icon

    b = QPushButton(label)
    b.setAutoDefault(False)
    b.setMinimumHeight(40)
    symbols = {
        "插入文件": "FileInput",
        "空白页": "FilePlus",
        "复制": "Copy",
        "左转": "RotateCcw",
        "右转": "RotateCw",
        "裁剪": "Crop",
        "删除": "Trash2",
        "撤销": "Undo2",
        "水印": "Stamp",
        "页码": "FileDigit",
        "提取": "FileDown",
        "拆分": "Split",
    }
    if label in symbols:
        b.setIcon(icon(symbols[label]))
        b.setIconSize(QSize(17, 17))
    if primary:
        b.setProperty("primary", True)
    b.clicked.connect(lambda: fn())
    return b


def _combo(items):
    control = QComboBox()
    control.addItems(items)
    return control


def _spin(start, lo, hi, suffix="", decimal=False):
    spin = QDoubleSpinBox() if decimal else QSpinBox()
    if decimal:
        spin.setDecimals(1)
    spin.setRange(lo, hi)
    spin.setValue(start)
    spin.setSuffix(suffix)
    return spin


class Options(QDialog):
    def __init__(self, parent, title, confirm):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(412)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 18, 22, 18)
        outer.setSpacing(16)
        self.body = QFormLayout()
        self.body.setSpacing(12)
        self.body.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        outer.addLayout(self.body)
        actions = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        actions.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        ok = actions.button(QDialogButtonBox.StandardButton.Ok)
        ok.setText(confirm)
        ok.setProperty("primary", True)
        actions.accepted.connect(self.accept)
        actions.rejected.connect(self.reject)
        outer.addWidget(actions)
        self.page_count = 0

    def add(self, name, widget):
        self.body.addRow(name, widget)
        return widget

    def help(self, text):
        label = QLabel(text)
        label.setWordWrap(True)
        label.setStyleSheet("color:#586373;line-height:1.4")
        self.body.addRow(label)

    def range(self, count, selected=None):
        self.page_count = count
        self.page_input = self.add("页码范围", QLineEdit(page_text(selected or [])))
        self.page_input.setPlaceholderText(f"全部 {count} 页，可输入 1-3, 5")
        self.page_input.setClearButtonEnabled(True)

    def accept(self):
        if self.page_count:
            try:
                self.pages = page_range(self.page_input.text(), self.page_count)
            except ValueError as e:
                QMessageBox.warning(self, "请检查页码", str(e))
                self.page_input.setFocus()
                return
        super().accept()


def _choose_sources(parent, images_only=False, paths=None):
    accept = (
        IMAGE_FILTER
        if images_only
        else (
            "PDF 和图片 (*.pdf *.jpg *.jpeg *.png *.bmp *.tif *.tiff *.webp *.gif);;"
            + PDF_FILTER
            + ";;"
            + IMAGE_FILTER
        )
    )
    if paths is None:
        paths, _ = QFileDialog.getOpenFileNames(parent, "选择文件", "", accept)
    if not paths:
        return [], {}
    if len(paths) > 1:
        dlg = Options(parent, "排列文件", "确定")
        dlg.help("按从上到下的顺序合并。拖动文件可更改顺序。")
        items = QListWidget()
        items.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        items.setDefaultDropAction(Qt.DropAction.MoveAction)
        for file in paths:
            item = QListWidgetItem(Path(file).name, items)
            item.setToolTip(file)
            item.setData(Qt.ItemDataRole.UserRole, file)
        dlg.body.addRow(items)
        if not dlg.exec():
            return [], {}
        paths = [items.item(i).data(Qt.ItemDataRole.UserRole) for i in range(items.count())]
    passwords = {}
    for file in paths:
        if Path(file).suffix.lower() == ".pdf":
            with fitz.open(file) as src:
                if not src.needs_pass:
                    continue
                pw, ok = QInputDialog.getText(
                    parent, "解锁文档", Path(file).name, QLineEdit.EchoMode.Password
                )
                if not ok:
                    return [], {}
                if not src.authenticate(pw):
                    raise ValueError(f"密码不正确：{Path(file).name}")
                passwords[file] = pw
    return paths, passwords


def _insert(parent, doc, index, action):
    count = doc.pdf.page_count
    files, passwords = [], {}
    if action != "blank":
        files, passwords = _choose_sources(parent)
        if not files:
            return None
    dlg = Options(
        parent, {"blank": "插入空白页", "merge": "合并文件", "insert": "插入 PDF 或图片"}[action], "插入"
    )
    where = dlg.add("插入位置", _combo(["指定页之后", "指定页之前", "文档末尾", "文档开头"]))
    ref = dlg.add("参考页码", _spin(index + 1, 1, count))
    where.currentIndexChanged.connect(lambda i: ref.setEnabled(i < 2))
    if action == "merge":
        where.setCurrentIndex(2)
    if action == "blank":
        size = dlg.add("纸张", _combo(["与当前页相同", "A4 纵向", "A4 横向", "A5 纵向", "Letter 纵向"]))
        amount = dlg.add("页数", _spin(1, 1, 500))
    else:
        dlg.help(f"已选 {len(files)} 个文件。新页面将按文件顺序插入。")
    if not dlg.exec():
        return None
    at = [ref.value(), ref.value() - 1, count, 0][where.currentIndex()]
    if action == "blank":
        r = doc.pdf[index].rect
        w, h = [(r.width, r.height), (595, 842), (842, 595), (420, 595), (612, 792)][size.currentIndex()]
        with doc.change("插入空白页"):
            for i in range(amount.value()):
                doc.pdf.new_page(pno=at + i, width=w, height=h)
    else:
        with fitz.open() as prepared:
            with _progress(parent, "正在插入文档…", len(files)) as progress:
                insert_files(prepared, files, 0, passwords, progress)
            with doc.change("插入文档"):
                doc.pdf.insert_pdf(prepared, start_at=at)
    return at


def _apply_page_edit(parent, doc, selected, action):
    title = {"crop": "裁剪页面", "numbers": "添加页码", "watermark": "添加水印"}[action]
    dlg = Options(parent, title, "应用")
    dlg.range(doc.pdf.page_count, selected)
    if action == "crop":
        values = [
            dlg.add(label, _spin(0, 0, 1000, " mm", True)) for label in ("左侧", "顶部", "右侧", "底部")
        ]
        reset = QCheckBox("恢复页面原始尺寸")
        dlg.body.addRow(reset)
        for spin in values:
            reset.toggled.connect(spin.setDisabled)
        dlg.help("边距从当前可见边缘向内计算。裁剪只隐藏内容，不能用来删除敏感信息。")
    else:
        stamp = action == "watermark"
        text = dlg.add(
            "水印文字" if stamp else "格式", QLineEdit("内部资料" if stamp else "{页码} / {总页数}")
        )
        if not stamp:
            first = dlg.add("起始页码", _spin(1, 0, 999999))
            dlg.help("{页码} 从起始页码递增，{总页数} 是选择的页面数量。")
        locs = ["底部居中", "右下角", "顶部居中"]
        position = dlg.add("位置", _combo((["居中倾斜", "居中"] if stamp else []) + locs))
        size = dlg.add("字号", _spin(48 if stamp else 11, 5, 200, " pt"))
        opacity = dlg.add("不透明度", _spin(18 if stamp else 100, 1, 100, " %"))
    if not dlg.exec():
        return None
    if action == "crop" and not reset.isChecked() and not any(w.value() for w in values):
        return None
    with doc.change(title):
        if action == "crop":
            crop(doc.pdf, dlg.pages, None if reset.isChecked() else [w.value() for w in values])
        else:
            imprint(
                doc.pdf,
                dlg.pages,
                text.text(),
                size.value(),
                opacity.value() / 100,
                position.currentText(),
                1 if stamp else first.value(),
            )
    return dlg.pages[0]


def _rearrange(parent, doc, selected, action):
    if action == "delete":
        if len(selected) >= doc.pdf.page_count:
            raise ValueError("至少保留一页文档。")
        if (
            QMessageBox.question(
                parent,
                "删除页面",
                f"删除选中的 {len(selected)} 页？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            != QMessageBox.StandardButton.Yes
        ):
            return None
    labels = {"left": "逆时针旋转", "right": "顺时针旋转", "duplicate": "复制页面", "delete": "删除页面"}
    with doc.change(labels[action]):
        pdf = doc.pdf
        if action in ("left", "right"):
            for n in selected:
                page = pdf[n]
                page.set_rotation(page.rotation + (90 if action == "right" else -90))
        elif action == "duplicate":
            offset = selected[-1] + 1
            for i, n in enumerate(selected):
                pdf.fullcopy_page(n, to=offset + i if offset + i < pdf.page_count else -1)
            return offset
        else:
            pdf.delete_pages(selected)
    return min(selected[0], doc.pdf.page_count - 1)


def _operation(parent, doc, selected, action, manual=False):
    if action in ("extract", "split"):
        _export(parent, doc, action, selected if manual or action == "extract" else None)
        return None
    if action in ("insert", "merge", "blank"):
        return _insert(parent, doc, selected[-1], action)
    if action in ("crop", "watermark", "numbers"):
        pages = selected if manual or action == "crop" else None
        return _apply_page_edit(parent, doc, pages, action)
    return _rearrange(parent, doc, selected, action)


def _pixmap_image(pix):
    return QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format.Format_RGB888).copy()


class PageGrid(QListWidget):
    moved = Signal(list, int)

    def __init__(self):
        super().__init__()
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setMovement(QListView.Movement.Snap)
        self.setIconSize(QSize(130, 160))
        self.setGridSize(QSize(164, 202))
        self.setUniformItemSizes(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setDragDropOverwriteMode(False)
        self.setStyleSheet("""
            QListWidget{background:#eef0f3;border:0;border-radius:10px;padding:6px}
            QListWidget::item{border:2px solid transparent;border-radius:8px;padding:6px;color:#364054}
            QListWidget::item:selected{background:#ffebe3;border:2px solid #db512f;color:#9b3019}
            QListWidget::item:hover{background:#ffe1d4}""")

    def selection(self):
        return sorted(self.row(x) for x in self.selectedItems())

    def dropEvent(self, event):
        if event.source() != self or not self.selection():
            event.ignore()
            return
        pos = event.position().toPoint()
        target = self.itemAt(pos)
        dest = self.count()
        if target:
            dest = self.row(target) + int(pos.x() > self.visualItemRect(target).center().x())
        else:
            for i in range(self.count()):
                rect = self.visualItemRect(self.item(i))
                if pos.y() < rect.top() or (pos.y() <= rect.bottom() and pos.x() < rect.center().x()):
                    dest = i
                    break
        selected = self.selection()
        event.ignore()  # Model updates from the PDF only, never from QListWidget's drag logic.
        self.moved.emit(selected, dest)


class Organizer(QDialog):
    def __init__(self, parent, doc, index, on_change=None):
        super().__init__(parent)
        self.doc = doc
        self.on_change = on_change
        self.setWindowTitle("管理页面")
        space = self.screen().availableGeometry()
        self.resize(min(940, space.width() - 32), min(790, space.height() - 92))
        self.setStyleSheet("QPushButton {padding: 6px 10px;}")
        self.index = index
        self.changed = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 16)
        layout.setSpacing(12)
        self.grid = PageGrid()
        self.grid.setAccessibleName("文档页面")
        self.count = QLabel()
        self.grid.itemSelectionChanged.connect(self.update_count)
        self.grid.itemDoubleClicked.connect(self.jump)
        self.grid.moved.connect(self.move_pages)
        top, bottom = QHBoxLayout(), QHBoxLayout()
        layout.addLayout(top)
        layout.addWidget(self.grid, 1)
        layout.addLayout(bottom)
        for label, action in (
            ("插入文件", "insert"),
            ("空白页", "blank"),
            ("复制", "duplicate"),
            ("左转", "left"),
            ("右转", "right"),
            ("裁剪", "crop"),
            ("删除", "delete"),
        ):
            top.addWidget(_btn(label, lambda a=action: self.run_action(a)))
        top.addStretch()
        top.addWidget(_btn("全选", self.grid.selectAll))
        self.undo = _btn("撤销", self.undo_change)
        top.addWidget(self.undo)
        bottom.addWidget(self.count)
        bottom.addStretch()
        for label, action in (
            ("水印", "watermark"),
            ("页码", "numbers"),
            ("提取", "extract"),
            ("拆分", "split"),
        ):
            bottom.addWidget(_btn(label, lambda a=action: self.run_action(a)))
        bottom.addWidget(_btn("完成", self.accept, True))
        hint = QLabel(
            "拖动调整顺序  ·  Ctrl 或 Shift 多选  ·  双击跳转  ·  修改在文档中生效，保存后写入文件"
        )
        hint.setStyleSheet("color:#606b78;font-size:12px")
        layout.addWidget(hint)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.next_thumb)
        self.grid.verticalScrollBar().valueChanged.connect(self.refresh_visible)
        self.reload([index])

    def update_count(self):
        selected = self.grid.selection()
        self.count.setText(f"已选 {len(selected)} 页  /  共 {self.doc.pdf.page_count} 页")
        if selected:
            self.index = selected[0]

    def reload(self, selected):
        self.timer.stop()
        self.grid.blockSignals(True)
        self.grid.clear()
        placeholder = QPixmap(118, 157)
        placeholder.fill(Qt.GlobalColor.white)
        for n in range(self.doc.pdf.page_count):
            self.grid.addItem(QListWidgetItem(QIcon(placeholder), str(n + 1)))
        first = self.grid.item(selected[0])
        self.grid.setCurrentItem(first)
        for i in selected:
            self.grid.item(i).setSelected(True)
        self.grid.blockSignals(False)
        self.update_count()
        self.grid.scrollToItem(first)
        self.undo.setEnabled(self.doc.can_undo)
        self.refresh_visible()
        if self.changed and self.on_change:
            self.on_change(self.index)

    def showEvent(self, event):
        super().showEvent(event)
        self.grid.scrollToItem(self.grid.currentItem())
        self.refresh_visible()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.refresh_visible()

    def refresh_visible(self):
        if hasattr(self, "timer"):
            self.timer.start(12)

    def next_thumb(self):
        visible = self.grid.viewport().rect().adjusted(0, -202, 0, 202)
        for row in range(self.grid.count()):
            item = self.grid.item(row)
            if item.data(Qt.ItemDataRole.UserRole):
                continue
            bounds = self.grid.visualItemRect(item)
            if bounds.top() > visible.bottom():
                break
            if bounds.intersects(visible):
                item.setData(Qt.ItemDataRole.UserRole, True)
                try:
                    page = self.doc.pdf[row]
                    s = min(130 / max(1, page.rect.width), 160 / max(1, page.rect.height))
                    image = _pixmap_image(page.get_pixmap(matrix=fitz.Matrix(s, s)))
                    item.setIcon(QIcon(QPixmap.fromImage(image)))
                except (RuntimeError, ValueError) as error:
                    item.setToolTip(str(error))
                return
        self.timer.stop()

    def jump(self, item):
        self.index = self.grid.row(item)
        self.accept()

    def move_pages(self, pages, dest):
        try:
            with self.doc.change("调整页序"):
                new = reorder(self.doc.pdf, pages, dest)
            self.changed = True
            self.reload(new)
        except Exception as e:
            QMessageBox.warning(self, "无法调整页面", str(e))

    def undo_change(self):
        try:
            self.doc.undo()
            self.changed = True
            self.reload([min(self.index, self.doc.pdf.page_count - 1)])
        except Exception as e:
            QMessageBox.warning(self, "无法撤销", str(e))

    def run_action(self, action):
        pages = self.grid.selection()
        if not pages:
            QMessageBox.information(self, "管理页面", "请先选择要处理的页面。")
            return
        try:
            n = _operation(self, self.doc, pages, action, True)
            if n is not None:
                self.changed = True
                self.reload(pages if action in ("left", "right") else [n])
        except InterruptedError:
            pass
        except Exception as e:
            QMessageBox.warning(self, "页面操作失败", str(e))


def organize(parent, doc, index, action="manage", on_change=None):
    try:
        if action != "manage":
            return _operation(parent, doc, [index], action)
        dlg = Organizer(parent, doc, index, on_change)
        accepted = dlg.exec()
        dlg.timer.stop()
        dlg.deleteLater()
        return dlg.index if accepted or dlg.changed else None
    except InterruptedError:
        return None
    except Exception as error:
        QMessageBox.warning(parent, "页面操作失败", str(error))
        return None


def _export(parent, doc, kind, selected=None):
    _permission(doc.pdf, fitz.PDF_PERM_COPY)
    labels = {
        "extract": "提取页面",
        "split": "拆分文档",
        "images": "导出图片",
        "text": "导出纯文本",
        "docx": "转为 Word",
        "compress": "压缩 PDF",
        "flatten": "固定批注与表单",
        "encrypt": "设置或移除打开密码",
        "pptx": "转为 PowerPoint",
        "xlsx": "提取表格到 Excel",
    }
    title = labels[kind]
    dlg = Options(parent, title, "选择保存位置")
    count = doc.pdf.page_count
    source = Path(doc.path) if doc.path else Path.home() / "文档.pdf"
    if kind not in ("encrypt", "compress", "flatten"):
        dlg.range(count, selected)
    if kind == "split":
        every = dlg.add("每份页数", _spin(1, 1, count, " 页"))
        dlg.help("按所选顺序拆分成多个 PDF，不会覆盖已有文件。")
    elif kind == "images":
        fmt = dlg.add("图片格式", _combo(["PNG", "JPEG"]))
        res = dlg.add("分辨率", _combo(["150 dpi", "300 dpi", "96 dpi", "72 dpi"]))
        dlg.help("每页输出一张图片，包含可见的批注与表单内容。")
    elif kind == "docx":
        dlg.help("按阅读顺序导出可编辑的文字和图片。复杂版面和表格可能需要调整，扫描件请先做文字识别。")
    elif kind == "xlsx":
        mode = dlg.add("表格类型", _combo(["带边框的表格", "按文字列对齐的表格"]))
        dlg.help("每张表格单独生成一个工作表，所有值按文本导出。扫描件请先做文字识别。")
    elif kind == "pptx":
        resolution = dlg.add("清晰度", _combo(["150 dpi", "220 dpi", "96 dpi"]))
        dlg.help("每页作为整张图片放进一张幻灯片，保留原排版和批注。幻灯片比例以所选第一页为准。")
    elif kind == "text":
        dlg.help("导出可提取的正文，每页用换页符分隔。扫描件请先做文字识别。")
    elif kind == "compress":
        quality = dlg.add(
            "压缩方式", _combo(["优化文件结构，保留原图", "降采样至 150 dpi", "降采样至 96 dpi"])
        )
        dlg.help("会生成新的 PDF 副本。降采样会降低图片清晰度，实际体积取决于文件内容。")
    elif kind == "flatten":
        dlg.help("副本会将批注和表单转为固定页面内容，不能再单独编辑。请保留原件。")
    elif kind == "encrypt":
        pw = dlg.add("新密码", QLineEdit())
        confirm = dlg.add("再次输入", QLineEdit())
        for edit in (pw, confirm):
            edit.setEchoMode(QLineEdit.EchoMode.Password)
        remove = QCheckBox("另存为无密码副本")
        remove.setVisible(bool((doc.pdf.metadata or {}).get("encryption")))
        dlg.body.addRow(remove)
        remove.toggled.connect(pw.setDisabled)
        remove.toggled.connect(confirm.setDisabled)
        dlg.help("使用 AES-256 加密副本。请妥善保管密码，原文件保持不变。")
    if kind != "encrypt" and (doc.pdf.metadata or {}).get("encryption"):
        dlg.help("注意：导出的文件不继承原 PDF 的打开密码。")
    if not dlg.exec():
        return
    pages = dlg.pages if dlg.page_count else list(range(count))
    password = None
    if kind == "encrypt" and not remove.isChecked():
        if not pw.text() or pw.text() != confirm.text():
            raise ValueError("密码不能为空，两次输入必须一致。")
        password = pw.text()
    if kind in ("split", "images"):
        directory = QFileDialog.getExistingDirectory(parent, "选择输出文件夹", str(source.parent))
        if not directory:
            return
        total = math.ceil(len(pages) / every.value()) if kind == "split" else len(pages)
        with _progress(parent, "正在导出文件…", total) as report:
            if kind == "split":
                files = split(doc.pdf, pages, directory, source.stem, every.value(), report)
            else:
                dpi = int(res.currentText().split()[0])
                ext = ["png", "jpg"][fmt.currentIndex()]
                files = to_images(doc.pdf, pages, directory, source.stem, dpi, ext, report)
        QMessageBox.information(parent, title, f"已导出 {len(files)} 个文件。\n{directory}")
        return
    ext = kind if kind in {"docx", "xlsx", "pptx"} else ("txt" if kind == "text" else "pdf")
    suffix = {
        "extract": "提取",
        "flatten": "固定批注",
        "encrypt": "加密" if password else "无密码",
        "compress": "压缩",
    }.get(kind, "")
    proposed = source.with_name(source.stem + ("-" + suffix if suffix else "") + "." + ext)
    dest = _destination(parent, title, proposed, ext, [doc.path])
    if not dest:
        return
    with _progress(parent, "正在生成副本…", len(pages)) as report:
        report(0)
        if kind == "text":
            with _output(dest, replace=True) as tmp:
                with tmp.open("w", encoding="utf-8") as fp:
                    for i, n in enumerate(pages):
                        report(i)
                        if i:
                            fp.write("\f\n")
                        fp.write(doc.pdf[n].get_text(sort=True))
        elif kind == "docx":
            to_word(doc.pdf, pages, dest, replace=True, progress=report)
        elif kind == "xlsx":
            to_excel(
                doc.pdf,
                pages,
                dest,
                strategy=("lines", "text")[mode.currentIndex()],
                replace=True,
                progress=report,
            )
        elif kind == "pptx":
            to_slides(
                doc.pdf,
                pages,
                dest,
                dpi=int(resolution.currentText().split()[0]),
                replace=True,
                progress=report,
            )
        else:
            dpi = [0, 150, 96][quality.currentIndex()] if kind == "compress" else 0
            pdf_copy(doc.pdf, pages, dest, kind, password=password, dpi=dpi, replace=True)
    msg = f"已保存到\n{dest}"
    if kind == "compress" and doc.path and source.is_file():
        msg += f"\n\n原文件 {source.stat().st_size / 1048576:.2f} MB，副本 {dest.stat().st_size / 1048576:.2f} MB"
    QMessageBox.information(parent, title, msg)


def export_pdf(parent, doc, index, kind):
    try:
        _export(parent, doc, kind)
    except InterruptedError:
        QMessageBox.information(parent, "已取消导出", "已生成的完整文件保留在所选目录中。")
    except Exception as error:
        QMessageBox.warning(parent, "无法导出", str(error))


def _paint_pages(pdf, printer, pages, report):
    from PySide6.QtPrintSupport import QPrinter

    _permission(pdf, fitz.PDF_PERM_PRINT)
    if printer.pageOrder() == QPrinter.PageOrder.LastPageFirst:
        pages = list(reversed(pages))
    painter = QPainter()
    if not painter.begin(printer):
        raise OSError("无法启动打印任务，请检查打印机。")
    try:
        paper = printer.pageRect(QPrinter.Unit.DevicePixel)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        for i, n in enumerate(pages):
            report(i)
            if i and not printer.newPage():
                raise OSError("打印机无法接收下一页。")
            page = pdf[n]
            factor = min(paper.width() / page.rect.width, paper.height() / page.rect.height)
            w, h = factor * page.rect.width, factor * page.rect.height
            dpi = 300 if pdf.permissions & fitz.PDF_PERM_PRINT_HQ else 150
            render = min(
                factor, factor * dpi / printer.resolution(), math.sqrt(20_000_000 / page.rect.get_area())
            )
            pix = page.get_pixmap(matrix=fitz.Matrix(render, render))
            rect = QRectF((paper.width() - w) / 2, (paper.height() - h) / 2, w, h)
            painter.drawImage(rect, _pixmap_image(pix))
    except Exception:
        printer.abort()
        raise
    finally:
        painter.end()


def print_pdf(parent, doc, index):
    from PySide6.QtPrintSupport import QPrintDialog, QPrinter

    try:
        _permission(doc.pdf, fitz.PDF_PERM_PRINT)
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        printer.setDocName(Path(doc.path).name if doc.path else "未命名文档")
        dlg = QPrintDialog(printer, parent)
        dlg.setMinMax(1, doc.pdf.page_count)
        dlg.setOption(QPrintDialog.PrintDialogOption.PrintPageRange)
        dlg.setOption(QPrintDialog.PrintDialogOption.PrintCurrentPage)
        if not dlg.exec():
            return
        if printer.printRange() == QPrinter.PrintRange.CurrentPage:
            pages = [index]
        elif printer.printRange() == QPrinter.PrintRange.PageRange:
            ranges = printer.pageRanges()
            pages = [p for p in range(doc.pdf.page_count) if ranges.contains(p + 1)]
            if not pages:
                pages = list(range(max(0, printer.fromPage() - 1), printer.toPage()))
        else:
            pages = list(range(doc.pdf.page_count))
        if not pages:
            raise ValueError("未选择要打印的页面。")
        with _progress(parent, "正在打印…", len(pages)) as report:
            _paint_pages(doc.pdf, printer, pages, report)
    except InterruptedError:
        pass
    except Exception as error:
        QMessageBox.warning(parent, "打印失败", str(error))


def _office_convert(source, destination, status):
    """Run desktop Office in a separate process, isolated from the Qt event loop."""
    app = file = None
    quit_app = False
    message = ""
    try:
        from win32com.client import DispatchEx

        ext = Path(source).suffix.lower()
        if ext == ".docx":
            app = DispatchEx("Word.Application")
            quit_app = True
            app.AutomationSecurity = 3  # msoAutomationSecurityForceDisable
            app.DisplayAlerts = 0
            app.Visible = False
            file = app.Documents.Open(source, False, True, False)
            file.ExportAsFixedFormat(destination, 17)
        elif ext == ".xlsx":
            app = DispatchEx("Excel.Application")
            quit_app = True
            app.AutomationSecurity = 3
            app.EnableEvents = False
            app.Visible = False
            app.DisplayAlerts = False
            file = app.Workbooks.Open(source, 0, True)  # UpdateLinks=0, ReadOnly=True
            file.ExportAsFixedFormat(0, destination)
        elif ext == ".pptx":
            app = DispatchEx("PowerPoint.Application")
            # PowerPoint may return a running application, unlike Word and Excel.
            quit_app = app.Presentations.Count == 0
            security = app.AutomationSecurity
            try:
                app.AutomationSecurity = 3
                file = app.Presentations.Open(source, -1, 0, 0)
                file.SaveAs(destination, 32)
            finally:
                app.AutomationSecurity = security
    except Exception as error:
        message = str(error)[:450]
    finally:
        try:
            if file is not None:
                if ext == ".pptx":
                    file.Close()
                else:
                    file.Close(0)
        finally:
            file = None
            if quit_app:
                app.Quit()
            app = None
            status.send(message)
            status.close()


def _check_office(path):
    import zipfile
    from xml.etree import ElementTree

    if Path(path).suffix.lower() not in (".docx", ".xlsx", ".pptx"):
        raise ValueError("仅支持 DOCX、XLSX 和 PPTX 文件。")
    if not zipfile.is_zipfile(path):
        raise ValueError("不支持加密或损坏的 Office 文件。")
    with zipfile.ZipFile(path) as zipped:
        for entry in zipped.infolist():
            name = entry.filename.lower()
            if name.endswith(("vbaproject.bin", "/connections.xml")):
                raise ValueError("不支持自动转换含宏或外部数据连接的文档。")
            if name.endswith(".rels"):
                if entry.file_size > 16 * 1024 * 1024:
                    raise ValueError("Office 关系清单过大。")
                for rel in ElementTree.fromstring(zipped.read(entry)):
                    if rel.get("TargetMode") == "External" and not rel.get("Type", "").endswith(
                        "/hyperlink"
                    ):
                        raise ValueError("请先在 Office 内嵌入外部引用的文件，再重新转换。")


def office_pdf(parent, source, dest, replace=False):
    import multiprocessing as mp
    import time

    _check_office(source)
    _source_check(dest, [source])
    ctx = mp.get_context("spawn")
    with _output(dest, replace=replace) as target:
        recv, send = ctx.Pipe(duplex=False)
        process = ctx.Process(
            target=_office_convert, args=(str(Path(source).resolve()), str(target.resolve()), send)
        )
        busy = QProgressDialog("正在通过 Microsoft Office 转换…", "取消", 0, 0, parent)
        busy.setWindowTitle("生成 PDF")
        busy.setWindowModality(Qt.WindowModality.ApplicationModal)
        busy.show()
        try:
            process.start()
            send.close()
            stop = time.monotonic() + 120
            while process.is_alive():
                process.join(0.04)
                QApplication.processEvents()
                if busy.wasCanceled():
                    raise InterruptedError
                if time.monotonic() > stop:
                    raise TimeoutError("Office 转换超时，请检查文件是否受保护或等待输入。")
            error = recv.recv() if not process.exitcode and recv.poll() else "转换进程未完成"
            if error or not target.stat().st_size:
                raise OSError("请确认已安装相应 Microsoft Office 应用，且文件可正常打开。\n" + error)
            with fitz.open(target) as converted:
                if not converted.is_pdf or not converted.page_count:
                    raise OSError("Office 未生成有效的 PDF。")
        finally:
            if process.is_alive():
                process.terminate()
                process.join(3)
            recv.close()
            send.close()
            busy.close()
            busy.deleteLater()


def create_pdf(parent, kind, paths=None):
    try:
        if kind == "office":
            name, _ = QFileDialog.getOpenFileName(
                parent, "选择 Office 文档", "", "Office 文档 (*.docx *.xlsx *.pptx)"
            )
            if not name:
                return None
            target = _destination(parent, "创建 PDF", Path(name).with_suffix(".pdf"), "pdf", [name])
            if not target:
                return None
            office_pdf(parent, name, target, replace=True)
        else:
            files, passwords = _choose_sources(parent, kind == "images", paths)
            if not files:
                return None
            first = Path(files[0])
            name = "合并文档.pdf" if len(files) > 1 else first.stem + ".pdf"
            target = _destination(parent, "创建 PDF", first.parent / name, "pdf", files)
            if not target:
                return None
            with fitz.open() as out, _progress(parent, "正在创建 PDF…", len(files)) as report:
                insert_files(out, files, 0, passwords, report)
                _write_pdf(out, target, replace=True)
        return str(target)
    except InterruptedError:
        return None
    except Exception as error:
        QMessageBox.warning(parent, "无法创建 PDF", str(error))
        return None

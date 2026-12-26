"""Replace a deliberately selected part of a scan, never a whole image on tap."""

from collections import Counter
import math
import re

import pymupdf as fitz
from PIL import Image, ImageChops
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QDoubleSpinBox, QLabel, QPlainTextEdit

from editing import _Editor, _bounds, _ensure_no_redactions


def _scan_image(page, box):
    pdf = page.parent
    _ensure_no_redactions(page)
    if box.is_empty or box.is_infinite or box not in _bounds(page) or min(box.width, box.height) < 8:
        raise ValueError("请在扫描图像内拖框，完整框住需要替换的文字。")
    if (any(box.intersects(a.bounds) for a in page.annots())
            or any(box.intersects(w.rect) for w in page.widgets())
            or any(box.intersects(link["from"] * page.derotation_matrix) for link in page.get_links())):
        raise ValueError("选框与批注、链接或表单重叠，请缩小选区。")
    for kind, bounds in page.get_bboxlog():
        if not box.intersects(fitz.Rect(bounds)):
            continue
        if kind in ("fill-text", "stroke-text"):
            raise ValueError("选框与可见正文重叠，请避开正文再框选。")
        if kind in ("fill-path", "stroke-path", "fill-shade"):
            raise ValueError("选框与矢量图形重叠，无法只替换扫描图像。")

    images = page.get_image_info(xrefs=True)
    hits = [img for img in images if box.intersects(fitz.Rect(img["bbox"]))]
    if len(hits) != 1 or box not in fitz.Rect(hits[0]["bbox"]):
        raise ValueError("请将红框完整放在同一张扫描图像中，避开多张图重叠的区域。")
    image = hits[0]
    xref = image["xref"]
    a, b, c, d, _, _ = image["transform"]
    if (not xref or image.get("has-mask") or image["colorspace"] not in (1, 3)
            or not ((a == d == 0) or (b == c == 0))):
        raise ValueError("此图像含透明蒙版、倾斜变换或不支持的格式，无法安全替换。")
    streams = page.get_contents() + [x[0] for x in page.get_xobjects()]
    if (pdf.get_ocgs() or any(re.search(rb"/(?:ActualText|Alt)\b", pdf.xref_stream(x)) for x in streams)
            or page.get_text() != page.get_text(flags=fitz.TEXTFLAGS_TEXT | fitz.TEXT_IGNORE_ACTUALTEXT)):
        raise ValueError("文档含可选图层或替代文字，替换后可能留下原文，已停止。")
    if sum(img["xref"] == xref for img in images) != 1:
        raise ValueError("此扫描图像在页面中被多次使用，无法安全替换。")
    refs = set(streams)
    for i in range(len(pdf)):
        if i == page.number:
            continue
        if (any(xref in row[:2] for row in pdf.get_page_images(i))
                or any(row[0] in refs for row in pdf.get_page_xobjects(i))
                or refs.intersection(pdf[i].get_contents())):
            raise ValueError("扫描图像或文字层与其他页面共享，已停止替换。")
    # At half resolution MuPDF can decode JPEGs with a reduced DCT. Comparing
    # that preview against a lossless redacted image causes false positives.
    density = max(image["width"] / math.hypot(a, b), image["height"] / math.hypot(c, d))
    scale = min(max(1, density * .55), 4200 / max(page.rect.width, page.rect.height))
    return xref, scale


def _hidden_text(page, box):
    lines = []
    flags = fitz.TEXTFLAGS_RAWDICT & ~fitz.TEXT_PRESERVE_IMAGES
    for block in page.get_text("rawdict", flags=flags)["blocks"]:
        for line in block.get("lines", ()):
            selected = []
            for span in line["spans"]:
                for char in span["chars"]:
                    area = fitz.Rect(char["bbox"])
                    if not box.intersects(area):
                        continue
                    if not char["c"].isspace():
                        if span.get("alpha") != 0:
                            raise ValueError("选框内还有可编辑的正文，请避开正文再框选。")
                        if area not in box:
                            raise ValueError("选框边缘切到了识别文字，请完整框住目标或避开相邻文字。")
                    selected.append(char["c"])
            text = "".join(selected).strip()
            if text:
                lines.append(text)
    return "\n".join(lines)


def _preview(page, box, ratio):
    target = box * page.rotation_matrix
    clip = (target + (-12, -12, 12, 12)) & page.rect
    scale = min(5, 440 / clip.width, 165 / clip.height) * ratio
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=clip, annots=False)
    image = QImage(pix.samples_mv, pix.width, pix.height, pix.stride, QImage.Format_RGB888)
    preview = QPixmap.fromImage(image)
    painter = QPainter(preview)
    painter.setPen(QPen(QColor("#d72b26"), 2 * ratio))
    painter.drawRect(QRectF(target.x0 * scale - pix.x, target.y0 * scale - pix.y,
                            target.width * scale, target.height * scale))
    painter.end()
    preview.setDevicePixelRatio(ratio)
    return preview


def _write(page, box, text, size):
    if not text.strip():
        raise ValueError("请输入替换文字。")
    font = "helv" if text.isascii() else "china-s"
    result = page.insert_textbox(box + (2, 2, -2, -2), text, fontsize=size, fontname=font,
                                 rotate=page.rotation, color=(.09, .1, .13))
    if result < 0:
        raise ValueError("文字放不下，请减小字号、缩短文字或扩大选区。")


def _letters(text):
    return Counter("".join(text.split()))


def _ask(parent, page, box, old_text):
    with _Editor(parent, "替换扫描件文字", "替换所选区域") as dialog:
        dialog.setMinimumWidth(480)
        image = QLabel()
        image.setAlignment(Qt.AlignCenter)
        image.setPixmap(_preview(page, box, dialog.devicePixelRatioF()))
        dialog.fields.addRow(image)
        warning = QLabel("红框内的图像和隐藏文字将替换为白底新文字，框外内容保留。")
        warning.setWordWrap(True)
        warning.setStyleSheet("color:#a4381b;")
        dialog.fields.addRow(warning)
        editor = QPlainTextEdit()
        editor.setPlaceholderText("输入替换文字")
        editor.setFixedHeight(86)
        editor.setPlainText(old_text)
        editor.selectAll()
        dialog.fields.addRow("替换为", editor)
        size = QDoubleSpinBox()
        size.setDecimals(1)
        size.setRange(2, 240)
        size.setSuffix(" pt")
        visual = box * page.rotation_matrix
        size.setValue(min(12, (visual.height - 5) / (1.8 * max(1, len(old_text.splitlines())))))
        dialog.fields.addRow("字号", size)
        hint = dialog.hint("")

        def validate():
            text = editor.toPlainText()
            try:
                with fitz.open() as scratch:
                    test = scratch.new_page(width=visual.width, height=visual.height)
                    _write(test, test.rect, text, size.value())
                    if _letters(test.get_text()) != _letters(text):
                        raise ValueError("含有无法正确写入的字符或文字超出选区。")
            except ValueError as exc:
                dialog.submit.setEnabled(False)
                hint.setText(str(exc))
                return
            dialog.submit.setEnabled(True)
            hint.setText("可一次撤销。涉及敏感信息时，请另用永久遮盖工具。")

        editor.textChanged.connect(validate)
        size.valueChanged.connect(validate)
        validate()
        editor.setFocus()
        if dialog.exec() and dialog.submit.isEnabled():
            return editor.toPlainText(), size.value()


def _render(page, scale):
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), annots=False)
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def edit_scan(parent, doc, index, rect):
    """Edit only a fully enclosed image region. Geometry is in unrotated points."""
    if not doc.allowed(fitz.PDF_PERM_MODIFY):
        raise PermissionError("此 PDF 未授权修改页面内容。")
    page = doc.pdf[index]
    box = fitz.Rect(rect).normalize()
    original, scale = _scan_image(page, box)
    old_text = _hidden_text(page, box)
    choice = _ask(parent, page, box, old_text)
    if not choice:
        return False
    text, size = choice
    before = _render(page, scale)
    annots = page.annot_xrefs()
    expected = _letters(page.get_text()) - _letters(old_text)
    with doc.change("替换扫描件文字"):
        page.add_redact_annot(box, fill=(1, 1, 1), cross_out=False)
        applied = page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_PIXELS,
                                         graphics=fitz.PDF_REDACT_LINE_ART_NONE,
                                         text=fitz.PDF_REDACT_TEXT_REMOVE)
        if (not applied or page.annot_xrefs() != annots or _letters(page.get_text()) != expected
                or _hidden_text(page, box) or any(row[0] == original for row in page.get_images())):
            raise ValueError("无法单独移除所选图像或识别文字，已撤销修改。")
        _write(page, box, text, size)
        if _letters(page.get_text()) != expected + _letters(text):
            raise ValueError("写入后的文字校验失败，已撤销修改。")
        # Allow only the one-pixel sampling fringe at the redaction boundary.
        area = box * page.rotation_matrix * fitz.Matrix(scale, scale)
        changed = ImageChops.difference(before, _render(page, scale))
        changed.paste((0, 0, 0), (math.floor(area.x0) - 1, math.floor(area.y0) - 1,
                                  math.ceil(area.x1) + 1, math.ceil(area.y1) + 1))
        if changed.getbbox():
            raise ValueError("检测到选区外的画面变化，已撤销修改。")
    return True

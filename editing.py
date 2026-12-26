"""Local PDF content, form and signature editors. Coordinates are in unrotated page points."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from math import sqrt
from pathlib import Path

import pymupdf as fitz
from PySide6.QtCore import QByteArray, QBuffer, QEvent, QIODevice, QPointF, QRectF, Qt, QUrl
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QImageReader, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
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
    QMessageBox,
    QPlainTextEdit,
    QProgressDialog,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)


class _Editor(QDialog):
    def __init__(self, parent, title, submit="确定"):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(380)
        self.layout_box = QVBoxLayout(self)
        self.layout_box.setContentsMargins(22, 18, 22, 18)
        self.layout_box.setSpacing(14)
        self.fields = QFormLayout()
        self.fields.setSpacing(10)
        self.fields.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.layout_box.addLayout(self.fields)
        self.buttons = QDialogButtonBox()
        self.submit = self.buttons.addButton(submit, QDialogButtonBox.ButtonRole.AcceptRole)
        self.submit.setProperty("primary", True)
        self.submit.setDefault(True)
        self.buttons.addButton("取消", QDialogButtonBox.ButtonRole.RejectRole)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.layout_box.addWidget(self.buttons)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        # Signals in modal forms can capture other widgets. Dispose the whole
        # form on return, instead of keeping it alive until the reader closes.
        self.deleteLater()

    def hint(self, text):
        label = QLabel(text)
        label.setWordWrap(True)
        label.setStyleSheet("color: #616971; font-size: 12px;")
        self.layout_box.insertWidget(self.layout_box.count() - 1, label)
        return label


def _center(rect):
    return (rect.tl + rect.br) * 0.5


def _click(rect):
    return rect.width < 4 or rect.height < 4


def _bounds(page):
    return page.rect * page.derotation_matrix


def _ensure_no_redactions(page):
    if next(page.annots(types=[fitz.PDF_ANNOT_REDACT]), None) is not None:
        raise ValueError("此页还有待应用的密文标记。请先处理这些标记，以免误删其他内容。")


class ScanTextError(ValueError):
    """The selection includes the invisible search layer of a scan."""


@dataclass
class _Selection:
    text: str
    boxes: list[fitz.Rect]
    origins: list[fitz.Point]
    widths: list[float]
    size: float
    color: int
    font: str
    neighbours: list[tuple]
    partial: bool
    source: str
    overlap: bool
    surrounding_size: float
    char_boxes: tuple = ()
    source_font: str = ""

    @property
    def origin(self):
        return self.origins[0]


def _body_text(page, *, characters=True):
    """Exclude annotation and form appearances from selectable PDF text."""
    flags = (fitz.TEXTFLAGS_RAWDICT if characters else fitz.TEXTFLAGS_DICT) & ~fitz.TEXT_PRESERVE_IMAGES
    if not page.annot_xrefs():
        return page.get_text("rawdict" if characters else "dict", flags=flags)
    rotation = page.rotation
    if rotation:
        page.set_rotation(0)
    try:
        display = page.get_displaylist(annots=False)
        text = fitz.TextPage(display.get_textpage(flags))
        return text.extractRAWDICT() if characters else text.extractDICT()
    finally:
        if rotation:
            page.set_rotation(rotation)


def _find_text(page, rect):
    """A tap selects a contiguous run, even if fallback fonts split it into spans."""
    regions = rect if isinstance(rect, list) else [rect]
    click = not isinstance(rect, list) and rect.width < 4 and rect.height < 4
    if click:
        center = _center(rect)
    spans = []
    raw = _body_text(page)
    all_chars = []
    for block in raw["blocks"]:
        for line in block.get("lines", []):
            for span in line["spans"]:
                all_chars.extend(span["chars"])
                box = fitz.Rect(span["bbox"])
                if click:
                    if not box.y0 - 1 <= center.y <= box.y1 + 1:
                        continue
                    chars = span["chars"]
                else:
                    hits = [r for r in regions if box.intersects(r)]
                    if not hits:
                        continue
                    chars = [
                        c for c in span["chars"] if any(_center(fitz.Rect(c["bbox"])) in r for r in hits)
                    ]
                if not chars:
                    continue
                extent = fitz.Rect(chars[0]["bbox"])
                for c in chars[1:]:
                    extent |= fitz.Rect(c["bbox"])
                spans.append((line, span, chars, extent))
    if click:
        hits = [i for i, s in enumerate(spans) if center in s[3] + (-1, -1, 1, 1)]
        if not hits:
            return None
        left = right = min(hits, key=lambda i: abs(_center(spans[i][3]).y - center.y))

        def adjacent(a, b):
            first, second = a[1], b[1]
            return (
                a[0] is b[0]
                and first["color"] == second["color"]
                and abs(first["size"] - second["size"]) < 0.1
                and abs(first["origin"][1] - second["origin"][1]) < 0.5
                and abs(a[3].x1 - b[3].x0) < 0.5
            )

        while left and adjacent(spans[left - 1], spans[left]):
            left -= 1
        while right + 1 < len(spans) and adjacent(spans[right], spans[right + 1]):
            right += 1
        spans = spans[left : right + 1]
    if not spans:
        return None
    chunks, origins, bands = [], [], []
    last = None
    for line, span, chars, box in spans:
        if "GlyphLessFont" in span["font"] or span.get("alpha") == 0:
            raise ScanTextError("这是扫描图像上的隐形文字层，不能直接更改可见图像。")
        if abs(line["dir"][0] - 1) > 0.001:
            raise ValueError("所选文字含竖排或旋转排版，无法直接替换。")
        if line is not last:
            if last is not None:
                chunks.append("\n")
            origins.append(fitz.Point(chars[0]["origin"]))
        chunks.append("".join(c["c"] for c in chars))
        # Start and end inside the first/last glyph to spare kerned neighbours.
        left, right = fitz.Rect(chars[0]["bbox"]), fitz.Rect(chars[-1]["bbox"])
        box.x0 += left.width * 0.3
        box.x1 -= right.width * 0.3
        bands.append(box)
        last = line
    first = spans[0][1]
    selected = {id(c) for _, _, chars, _ in spans for c in chars}
    others = [c for c in all_chars if id(c) not in selected]
    edge = _bounds(page).x1
    widths, neighbours = [], []
    for point in origins:
        row = [c for c in others if abs(c["origin"][1] - point.y) < first["size"] * 0.5]
        ahead = [c for c in row if c["bbox"][0] > point.x]
        right = min((c for c in ahead if not c["c"].isspace()), key=lambda c: c["bbox"][0], default=None)
        # Keep the real space between words out of a replacement's drawing area.
        limit = right["bbox"][0] if right else edge
        if right and len(origins) == 1:
            limit = min(c["bbox"][0] for c in ahead)
        widths.append(limit - point.x)
        if right and any(c["origin"][0] < point.x for c in row):
            neighbours.append((right["c"], fitz.Point(right["origin"])))
    font = (
        "hebo"
        if first["flags"] & fitz.TEXT_FONT_BOLD
        else ("tiro" if first["flags"] & fitz.TEXT_FONT_SERIFED else "helv")
    )
    if first["font"] in fitz.Base14_fontnames and first["font"] not in ("Symbol", "ZapfDingbats"):
        font = first["font"]
    partial = any(
        id(c) not in selected and not c["c"].isspace()
        for span in spans[0][0]["spans"]
        for c in span["chars"]
    )
    source = "".join(c["c"] for _, _, chars, _ in spans for c in chars if not c["synthetic"])
    overlap = any(
        box.x0 < (c["bbox"][0] + c["bbox"][2]) / 2 < box.x1
        and c["bbox"][1] < (box.y0 + box.y1) / 2 < c["bbox"][3]
        for c in others
        if not c["c"].isspace()
        for box in bands
    )
    # Recover the natural size when a previously shortened run is edited
    # again. Both neighbouring runs must agree on the original baseline.
    neighbours_on_line = [
        run
        for run in spans[0][0]["spans"]
        if abs(run["origin"][1] - origins[0].y) < 0.1
        and any(id(c) not in selected and not c["c"].isspace() for c in run["chars"])
    ]
    surrounding_size = first["size"]
    if len(neighbours_on_line) >= 2:
        left, right = neighbours_on_line[0], neighbours_on_line[-1]
        if left["bbox"][0] < origins[0].x < right["bbox"][0] and abs(left["size"] - right["size"]) < 0.05:
            surrounding_size = left["size"]
    return _Selection(
        "".join(chunks),
        bands,
        origins,
        widths,
        first["size"],
        first["color"],
        font,
        neighbours,
        partial,
        source,
        overlap,
        surrounding_size,
        tuple(fitz.Rect(c["bbox"]) for _, _, chars, _ in spans for c in chars),
        first["font"],
    )


def _code_widths(page):
    widths = {}
    for _, _, kind, _, name, encoding in page.get_fonts():
        if kind in ("TrueType", "Type1", "MMType1"):
            widths["/" + name] = 1
        elif encoding == "Identity-H" or encoding.endswith("-UTF16-H"):
            widths["/" + name] = 2
    return widths


def _separate_glyphs(page):
    """MuPDF drops one advance when a redaction starts mid-string.

    Keep PDF character codes intact but give them separate TJ entries. Limit
    this to standard single-byte and fixed-width two-byte horizontal fonts.
    """
    from pypdf.generic import (
        ArrayObject,
        ByteStringObject,
        ContentStream,
        DecodedStreamObject,
        TextStringObject,
    )

    widths = _code_widths(page)
    source = DecodedStreamObject()
    source.set_data(page.read_contents())
    stream = ContentStream(source, None)
    step = None
    for i, (args, op) in enumerate(stream.operations):
        if op == b"Tf":
            step = widths.get(args[0])
        elif step and op in (b"Tj", b"TJ"):
            parts = ArrayObject()
            for item in args if op == b"Tj" else args[0]:
                if isinstance(item, (TextStringObject, ByteStringObject)):
                    raw = item.original_bytes
                    if len(raw) % step:
                        raise ValueError("此页字体编码无法安全分割，请改为整行编辑。")
                    parts.extend(ByteStringObject(raw[j : j + step]) for j in range(0, len(raw), step))
                else:
                    parts.append(item)
            stream.operations[i] = ([parts], b"TJ")
    # Never modify a stream shared with other pages.
    xref = page.parent.get_new_xref()
    page.parent.update_object(xref, "<<>>")
    page.parent.update_stream(xref, stream.get_data())
    page.set_contents(xref)


def _fit_size(selection, face, text, size):
    if selection:
        if (
            selection.partial
            and len(selection.origins) == 1
            and abs(selection.size - size) < 0.01
            and len(text) < len(selection.text)
        ):
            size = max(size, selection.surrounding_size)
        for line, width in zip(text.splitlines(), selection.widths):
            length = face.text_length(line, fontsize=1)
            if length and length * size > width + 0.01:
                size = width / length
    return size


def _check_fit(selection, face, text, size):
    if selection and selection.overlap:
        raise ValueError("选区存在重叠正文，无法安全替换，已保留原文。")
    if selection and text.strip() and len(text.splitlines()) > len(selection.origins):
        raise ValueError("新文字行数超过选区，请减少换行或扩大选区。")
    actual = _fit_size(selection, face, text, size)
    if text.strip() and (actual < 1 or actual + 0.01 < min(6, size)):
        raise ValueError("原位置容不下这些文字，请缩短内容、选择整行或手动调整字号。")
    return actual


def _rows(selection, origin, text, size):
    for row, line in enumerate(text.splitlines()):
        if selection and row < len(selection.origins):
            point = selection.origins[row]
        elif row == 0:
            point = origin
        else:
            point = fitz.Point(point.x, point.y + size * 1.25)
        if line:
            yield point, line


def _draw_text(page, origin, text, face, size, color, selection):
    if face.name in fitz.Base14_fontnames and text.isascii():
        for point, line in _rows(selection, origin, text, size):
            page.insert_text(point, line, fontname=face.name, fontsize=size, color=color)
    else:
        writer = fitz.TextWriter(page.rect)
        for point, line in _rows(selection, origin, text, size):
            writer.append(point, line, font=face, fontsize=size)
        # Compensate for different top and bottom crop margins.
        dy = page.mediabox.height - page.cropbox.y1 - page.cropbox.y0
        writer.write_text(page, color=color, matrix=fitz.Matrix(1, 1).pretranslate(0, dy))


def _replace_inline(page, selection, text, face, size, color):
    """Replace a contiguous range of horizontal glyphs in PDF reading order.

    Use MuPDF to encode new fonts and glyphs, then splice only their text
    operators into the original Tj/TJ sequence. Do not overlay a second line.
    """
    from pypdf.generic import (
        ArrayObject,
        ByteStringObject,
        ContentStream,
        DecodedStreamObject,
        FloatObject,
        TextStringObject,
    )

    pdf = page.parent

    def parse(xref):
        stream = DecodedStreamObject()
        stream.set_data(pdf.xref_stream(xref))
        return ContentStream(stream, None)

    def glyphs():
        return [c for span in page.get_texttrace() for c in span["chars"]]

    message = "此处的字体编码或排版无法安全替换，已保留原文。"
    before = glyphs()
    if not selection.source:
        raise ValueError(message)
    first = next(
        (
            i
            for i, c in enumerate(before)
            if c[0] == ord(selection.source[0]) and abs(fitz.Point(c[2]) - selection.origin) < 0.02
        ),
        None,
    )
    if first is None:
        raise ValueError(message)
    stop = first + len(selection.source)
    if [c[0] for c in before[first:stop]] != list(map(ord, selection.source)):
        raise ValueError(message)

    widths = _code_widths(page)
    contents = page.get_contents()
    advance = 0
    insertion, intended = [], []
    if text:
        # A page-wide scale or translation must not affect the temporary
        # reference run. Only the original content streams are kept below.
        page.wrap_contents()
        _draw_text(page, selection.origin, text, face, size, color, selection)
        added = parse(page.get_contents()[-1])
        insertion = [(args, op) for args, op in added.operations if op in (b"Tf", b"Tj", b"TJ")]
        # The generated stream is a measurable reference. Reject missing
        # glyphs or a displaced baseline rather than silently committing.
        rendered = glyphs()
        index = next(
            (
                i
                for i in range(len(rendered) - len(text), -1, -1)
                if abs(fitz.Point(rendered[i][2]) - selection.origin) < 0.02
            ),
            None,
        )
        if index is None:
            raise ValueError(message)
        intended = rendered[index : index + len(text)]
        if [c[0] for c in intended] != list(map(ord, text)):
            raise ValueError("字体不支持所输入的字符，已撤回本次修改。")
        advance = intended[-1][3][2] - selection.origin.x
    old_rgb = fitz.sRGB_to_pdf(selection.color)
    if text and any(abs(a - b) > 0.0001 for a, b in zip(old_rgb, color)):
        insertion.insert(0, (list(map(FloatObject, color)), b"rg"))
        insertion.append((list(map(FloatObject, old_rgb)), b"rg"))

    cursor = 0
    tf = None
    scale = 1
    stack = []
    factor = 1
    for index, xref in enumerate(contents):
        if cursor >= stop:
            break
        stream = parse(xref)
        out = []
        changed = False
        for args, op in stream.operations:
            if op == b"q":
                stack.append((tf, scale))
            elif op == b"Q" and stack:
                tf, scale = stack.pop()
            elif op == b"Tf":
                tf = args
            elif op == b"Tz":
                scale = float(args[0]) / 100
            if cursor >= stop or op not in (b"Tj", b"TJ"):
                out.append((args, op))
                continue
            step = widths.get(tf[0]) if tf else None
            if not step or float(tf[1]) <= 0 or scale <= 0:
                raise ValueError(message)
            start = cursor
            left, right = ArrayObject(), ArrayObject()
            for item in args if op == b"Tj" else args[0]:
                if isinstance(item, (TextStringObject, ByteStringObject)):
                    raw = item.original_bytes
                    if len(raw) % step:
                        raise ValueError(message)
                    prefix = raw[: max(0, first - cursor) * step]
                    suffix = raw[max(0, stop - cursor) * step :]
                    if prefix:
                        left.append(ByteStringObject(prefix))
                    if suffix:
                        right.append(ByteStringObject(suffix))
                    cursor += len(raw) // step
                elif cursor <= first:
                    left.append(item)
                elif cursor >= stop:
                    right.append(item)
            if cursor <= first or cursor == start:
                out.append((args, op))
                continue

            changed = True
            if left:
                out.append(([left], b"TJ"))
            # Preserve the advance of each affected text-showing operation.
            # A single edit can span several runs using different fonts.
            delta = before[min(cursor, stop) - 1][3][2] - before[max(first, start)][2][0]
            if start <= first:
                # Tf is expressed in the source's local coordinate system,
                # whereas text extraction reports the size in page points.
                factor = float(tf[1]) * sqrt(scale) / selection.size
                if insertion:
                    if scale != 1:
                        out.append(([FloatObject(100)], b"Tz"))
                    for operands, operator in insertion:
                        if operator == b"Tf":
                            operands = [operands[0], FloatObject(float(operands[1]) * factor)]
                        out.append((operands, operator))
                    if scale != 1:
                        out.append(([FloatObject(scale * 100)], b"Tz"))
                    out.append((tf, b"Tf"))
                    delta -= advance
            if abs(delta) > 0.000001:
                units = -1000 * delta * factor / (float(tf[1]) * scale)
                # Small spacing adjustments avoid an extra synthetic word
                # space from readers that interpret large TJ gaps as spaces.
                count = min(100, 1 + int(abs(units) / 80))
                right[:0] = [FloatObject(units / count)] * count
            if right:
                out.append(([right], b"TJ"))
        if changed:
            stream.operations = out
            # The original stream can be shared by more than one page.
            copy = pdf.get_new_xref()
            pdf.update_object(copy, "<<>>")
            pdf.update_stream(copy, stream.get_data())
            contents[index] = copy
    if cursor < stop:
        raise ValueError(message)
    pdf.xref_set_key(page.xref, "Contents", "[" + " ".join(f"{n} 0 R" for n in contents) + "]")

    after = glyphs()
    end = first + len(text)
    if [c[0] for c in after[first:end]] != list(map(ord, text)):
        raise ValueError("写入后文字出现错误，已撤回本次修改。请检查字体或特殊字符。")
    for a, b in zip(intended, after[first:end]):
        if abs(fitz.Point(a[2]) - fitz.Point(b[2])) > 0.15 or abs(fitz.Rect(a[3]) - fitz.Rect(b[3])) > 0.25:
            raise ValueError("此处修改会导致文字变形或错位，已撤回本次修改。")
    old = before[:first] + before[stop:]
    new = after[:first] + after[end:]
    if len(old) != len(new) or any(
        a[0] != b[0] or abs(fitz.Point(a[2]) - fitz.Point(b[2])) > 0.1 for a, b in zip(old, new)
    ):
        raise ValueError(message)


def _write_text(page, origin, text, font, size, color, selection=None):
    face = fitz.Font(font)
    size = _check_fit(selection, face, text, size)
    expected = Counter("".join(page.get_text().split()))
    if selection:
        _ensure_no_redactions(page)
        expected.subtract("".join(selection.text.split()))
    inline = selection and len(selection.origins) == 1
    if inline:
        from pypdf.errors import PyPdfError

        try:
            _replace_inline(page, selection, text if text.strip() else "", face, size, color)
        except PyPdfError as exc:
            raise ValueError("无法解析这段文字，请改为整行编辑。") from exc
    elif selection:
        if selection.neighbours:
            from pypdf.errors import PyPdfError

            try:
                _separate_glyphs(page)
            except PyPdfError as exc:
                raise ValueError("无法单独解析这段文字，请改为选择整行编辑。") from exc
        # MuPDF redaction can also discard overlapping links and FreeText
        # annotations. A text edit must preserve all annotation objects.
        original_annots = page.annot_xrefs()
        if original_annots:
            kind, annots = page.parent.xref_get_key(page.xref, "Annots")
            if kind == "xref":
                annots = page.parent.xref_object(int(annots.split()[0]), compressed=True)
        # A thin band avoids capturing ascenders and descenders on adjacent lines.
        for box in selection.boxes:
            y = _center(box).y
            page.add_redact_annot(
                fitz.Rect(box.x0, y - 0.35, box.x1, y + 0.35), fill=False, cross_out=False
            )
        page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE, graphics=fitz.PDF_REDACT_LINE_ART_NONE)
        if original_annots and page.annot_xrefs() != original_annots:
            page.parent.xref_set_key(page.xref, "Annots", annots)
            page = page.parent.reload_page(page)
        # Text can overlap in PDFs. Reject the transaction if redaction
        # removed neighboring characters or left selected text behind.
        if Counter("".join(page.get_text().split())) != expected:
            raise ValueError(
                "无法单独修改所选文字，可能存在重叠内容、批注或表单。请缩小选区或使用对应工具。"
            )
        if selection.neighbours:
            raw = page.get_text("rawdict", flags=fitz.TEXTFLAGS_RAWDICT & ~fitz.TEXT_PRESERVE_IMAGES)
            remaining = [
                c
                for b in raw["blocks"]
                for line in b["lines"]
                for span in line["spans"]
                for c in span["chars"]
            ]
            for char, pos in selection.neighbours:
                if not any(c["c"] == char and abs(fitz.Point(c["origin"]) - pos) < 0.1 for c in remaining):
                    raise ValueError("局部修改会移动相邻文字，请改为选择整行编辑。")
    if text.strip():
        if not inline:
            _draw_text(page, origin, text, face, size, color, selection)
        # A missing glyph can silently become a blank or a different character.
        expected.update("".join(text.split()))
        if Counter("".join(page.get_text().split())) != expected:
            raise ValueError(
                "写入后有文字缺失或变成其他字符，已撤回本次修改。请检查字体、特殊字符和页面边界。"
            )
    elif selection and Counter("".join(page.get_text().split())) != expected:
        raise ValueError("删除会影响相邻文字，已保留原文。")


def replace_text(doc, index, selection, content, face=None, points=None, color=None):
    face = selection.font if face is None else face
    points = round(selection.size, 2) if points is None else points
    color = selection.color if color is None else color
    if (content, face, points, color) == (
        selection.text,
        selection.font,
        round(selection.size, 2),
        selection.color,
    ):
        return False
    origin = selection.origin
    font = fitz.Font(face)
    actual = _check_fit(selection, font, content, points)
    bounds = _bounds(doc.pdf[index])
    if any(
        point.x + font.text_length(line, fontsize=actual) > bounds.x1 + 1 or point.y > bounds.y1
        for point, line in _rows(selection, origin, content, actual)
    ):
        raise ValueError("文字超出页面，请减少文字或缩小字号。")
    with doc.change("编辑原文"):
        _write_text(doc.pdf[index], origin, content, face, points, fitz.sRGB_to_pdf(color), selection)
    return True


def insert_text(parent, doc, index, rect):
    with _Editor(parent, "添加正文", "添加") as editor:
        editor.resize(470, 340)
        area = QPlainTextEdit()
        area.setPlaceholderText("输入文字，按 Enter 换行")
        area.setMinimumHeight(105)
        editor.fields.addRow(area)
        family = QComboBox()
        for name, face in (("无衬线", "helv"), ("粗体", "hebo"), ("衬线", "tiro"), ("等宽", "cour")):
            family.addItem(name, face)
        size = QDoubleSpinBox()
        size.setRange(1, 512)
        size.setDecimals(2)
        size.setSuffix(" pt")
        size.setValue(14)
        color = QColor.fromRgb(0x21252D)
        color_button = QPushButton()

        def show_color():
            color_button.setText(color.name().upper())
            fg = "#ffffff" if color.lightnessF() < 0.48 else "#111111"
            color_button.setStyleSheet(f"background-color:{color.name()};color:{fg};padding:7px 12px")

        def choose_color():
            candidate = QColorDialog.getColor(color, editor, "文字颜色")
            if candidate.isValid():
                color.setRgb(candidate.rgb())
                show_color()

        show_color()
        color_button.clicked.connect(choose_color)
        tools = QHBoxLayout()
        for item in (family, size, color_button):
            tools.addWidget(item)
        editor.fields.addRow(tools)
        editor.hint("文字将写入页面正文，可搜索和复制。长行请手动换行。")
        area.setFocus()
        page = doc.pdf[index]
        bounds = _bounds(page)
        while editor.exec():
            content = area.toPlainText()
            points = size.value()
            face = family.currentData()
            if not content.strip():
                return False
            origin = fitz.Point(rect.x0, rect.y0 + points)
            font = fitz.Font(face)
            if any(
                point.x + font.text_length(line, fontsize=points) > bounds.x1 + 1 or point.y > bounds.y1
                for point, line in _rows(None, origin, content, points)
            ):
                QMessageBox.warning(editor, "文字超出页面", "请手动换行、缩小字号，或选择其他位置。")
                continue
            with doc.change("添加正文"):
                _write_text(doc.pdf[index], origin, content, face, points, color.getRgbF()[:3])
            return True
        return False


def _load_image(parent):
    path, _ = QFileDialog.getOpenFileName(
        parent, "选择图片", "", "图片 (*.png *.jpg *.jpeg *.bmp *.tif *.tiff *.webp)"
    )
    if not path:
        return None
    reader = QImageReader(path)
    reader.setAutoTransform(True)
    image = reader.read()
    if image.isNull():
        raise ValueError("无法读取图片。" + reader.errorString())
    return image


def _image_bytes(image):
    buffer = QByteArray()
    stream = QBuffer(buffer)
    stream.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(stream, "PNG"):
        raise ValueError("图片编码失败。")
    stream.close()
    return bytes(buffer)


def _image_box(page, rect, image, max_side):
    if not _click(rect):
        return rect & _bounds(page)
    bounds = _bounds(page)
    w, h = image.width(), image.height()
    if page.rotation % 180:
        w, h = h, w
    ratio = min(max_side / max(w, h), bounds.width / w, bounds.height / h)
    w, h = w * ratio, h * ratio
    x = min(rect.x0, bounds.x1 - w)
    y = min(rect.y0, bounds.y1 - h)
    return fitz.Rect(x, y, x + w, y + h)


def _insert_image(page, rect, image, size=240):
    bounds = _image_box(page, rect, image, size)
    page.insert_image(bounds, stream=_image_bytes(image), rotate=page.rotation)


def edit_image(parent, doc, index, rect):
    target = None
    if _click(rect):
        images = doc.pdf[index].get_image_info(xrefs=True)
        target = next(
            (
                im
                for im in reversed(images)
                if im["xref"] and im["width"] > 1 and _center(rect) in fitz.Rect(im["bbox"])
            ),
            None,
        )
    if target:
        with _Editor(parent, "编辑图片", "继续") as dialog:
            mode = QComboBox()
            mode.addItems(["替换图片", "删除图片", "在此处插入新图片"])
            dialog.fields.addRow("操作", mode)
            dialog.hint("替换或删除会影响文档中所有复用同一图片对象的位置。替换时沿用原图片的尺寸。")
            if not dialog.exec():
                return False
            if mode.currentIndex() == 1:
                with doc.change("删除图片"):
                    doc.pdf[index].delete_image(target["xref"])
                return True
            if mode.currentIndex() == 2:
                target = None
    image = _load_image(parent)
    if image is None:
        return False
    with doc.change("替换图片" if target else "插入图片"):
        if target:
            page = doc.pdf[index]
            page.replace_image(target["xref"], stream=_image_bytes(image))
            # Remove the unused same-digest resource created by replace_image.
            # Otherwise a later edit may hit its xref instead of the drawn image.
            page.clean_contents(sanitize=True)
        else:
            _insert_image(doc.pdf[index], rect, image)
    return True


def _redact_page(page, rect):
    _ensure_no_redactions(page)
    # MuPDF may retain a marked-content /ActualText string even after all
    # glyphs are removed. Include nested form XObjects and named properties.
    streams = page.get_contents() + [entry[0] for entry in page.get_xobjects()]
    if any(
        b"/ActualText" in page.parent.xref_stream(x) for x in streams if x > 0
    ) or page.get_text() != page.get_text(flags=fitz.TEXTFLAGS_TEXT | fitz.TEXT_IGNORE_ACTUALTEXT):
        raise ValueError("此页含辅助阅读用的替代文字，遮盖后可能仍可检索。已停止操作，页面未修改。")
    for widget in list(page.widgets()):
        if widget.rect.intersects(rect):
            page.delete_widget(widget)
    for ann in list(page.annots()):
        if ann.rect.intersects(rect):
            page.delete_annot(ann)
    for link in page.get_links():
        if (link["from"] * page.derotation_matrix).intersects(rect):
            page.delete_link(link)
    page.add_redact_annot(rect, fill=(0, 0, 0), cross_out=False)
    page.apply_redactions(
        images=fitz.PDF_REDACT_IMAGE_PIXELS, graphics=fitz.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED
    )


def redact(parent, doc, index, rect):
    if _click(rect):
        QMessageBox.information(parent, "遮盖内容", "请拖动框选需要永久移除的区域。")
        return False
    response = QMessageBox.warning(
        parent,
        "移除所选内容",
        "框内文字和图像像素将被清除并覆盖为黑色。与选框接触的线条、批注、链接和表单控件也会被移除。\n\n"
        "其他区域和页面、书签、附件及元数据中仍可能有同样的信息。请另存副本，重新打开后检查页面、搜索和复制结果。",
        QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel,
        QMessageBox.StandardButton.Cancel,
    )
    if response != QMessageBox.StandardButton.Ok:
        return False
    with doc.change("遮盖内容"):
        _redact_page(doc.pdf[index], rect)
    return True


def _fill_widget(widget, value):
    widget.field_value = value
    widget.update()


def _create_widget(page, rect, name, kind, value, choices=None, multiline=False):
    width = max(0.5, min(rect.height / 20, 1))
    widget = fitz.Widget()
    widget.field_type = kind
    widget.field_name = name
    widget.rect = rect
    widget.border_color = (0.33, 0.39, 0.46)
    widget.border_width = width
    widget.text_color = (0.08, 0.1, 0.14)
    if kind == fitz.PDF_WIDGET_TYPE_CHECKBOX:
        widget.field_value = bool(value)
    else:
        if choices:
            widget.choice_values = choices
        if multiline:
            widget.field_flags = fitz.PDF_TX_FIELD_IS_MULTILINE
        widget.text_fontsize = min(12, max(5, rect.height - 5))
        widget.field_value = value
    return page.add_widget(widget).xref


def _new_field(parent, doc, index, rect):
    if _click(rect):
        QMessageBox.information(parent, "表单", "点击现有表单可填写。请拖动框选空白区域来创建表单字段。")
        return False
    with _Editor(parent, "新建表单字段", "创建") as dialog:
        kind = QComboBox()
        kind.addItem("单行文本", fitz.PDF_WIDGET_TYPE_TEXT)
        kind.addItem("多行文本", fitz.PDF_WIDGET_TYPE_TEXT)
        kind.addItem("复选框", fitz.PDF_WIDGET_TYPE_CHECKBOX)
        kind.addItem("下拉菜单", fitz.PDF_WIDGET_TYPE_COMBOBOX)
        name = QLineEdit()
        existing = {widget.field_name for page in doc.pdf for widget in page.widgets()}
        number = len(existing) + 1
        while f"字段{number}" in existing:
            number += 1
        name.setText(f"字段{number}")
        name.selectAll()
        initial = QLineEdit()
        dropdown = QPlainTextEdit()
        dropdown.setPlaceholderText("每行一个选项，首行为默认值")
        dropdown.setFixedHeight(110)
        checked = QCheckBox("默认勾选")
        dialog.fields.addRow("名称", name)
        dialog.fields.addRow("类型", kind)
        dialog.fields.addRow("初始值", initial)
        dialog.fields.addRow("选项", dropdown)
        dialog.fields.addRow(checked)

        def sync():
            dialog.fields.setRowVisible(initial, kind.currentIndex() <= 1)
            dialog.fields.setRowVisible(dropdown, kind.currentIndex() == 3)
            dialog.fields.setRowVisible(checked, kind.currentIndex() == 2)

        kind.currentIndexChanged.connect(sync)
        sync()
        name.setFocus()
        while dialog.exec():
            label = name.text().strip()
            if not label or "." in label or label in existing:
                QMessageBox.warning(dialog, "字段名称", "请输入未使用过的字段名称，请勿包含英文句点。")
                continue
            value = initial.text()
            choices = None
            if kind.currentIndex() == 3:
                choices = [s.strip() for s in dropdown.toPlainText().splitlines() if s.strip()]
                if not choices:
                    QMessageBox.warning(dialog, "下拉菜单", "请至少填写一个选项。")
                    continue
                value = choices[0]
            if kind.currentIndex() == 2:
                value = checked.isChecked()
            with doc.change("新建表单字段"):
                _create_widget(
                    doc.pdf[index],
                    rect,
                    label,
                    kind.currentData(),
                    value,
                    choices,
                    kind.currentIndex() == 1,
                )
            return True
        return False


def edit_form(parent, doc, index, rect):
    page = doc.pdf[index]
    widget = next((w for w in page.widgets() if _center(rect) in w.rect), None)
    if not widget:
        return _new_field(parent, doc, index, rect)
    if widget.field_flags & fitz.PDF_FIELD_IS_READ_ONLY:
        QMessageBox.information(parent, "表单", "此字段为只读。")
        return False
    kind = widget.field_type
    old = widget.field_value or ""
    title = widget.field_label or widget.field_name or "表单内容"
    if kind in (fitz.PDF_WIDGET_TYPE_CHECKBOX, fitz.PDF_WIDGET_TYPE_RADIOBUTTON):
        on = widget.on_state()
        value = "Off" if old == on and kind == fitz.PDF_WIDGET_TYPE_CHECKBOX else on
    elif kind in (fitz.PDF_WIDGET_TYPE_COMBOBOX, fitz.PDF_WIDGET_TYPE_LISTBOX):
        options = widget.choice_values or []
        keys = [s if isinstance(s, str) else s[0] for s in options]
        values = [s if isinstance(s, str) else s[-1] for s in options]
        current = keys.index(old) if old in keys else 0
        edit = bool(widget.field_flags & fitz.PDF_CH_FIELD_IS_EDIT)
        choice, ok = QInputDialog.getItem(parent, "填写表单", title, values, current, edit)
        if not ok:
            return False
        value = keys[values.index(choice)] if choice in values else choice
    elif kind == fitz.PDF_WIDGET_TYPE_TEXT:
        if widget.field_flags & fitz.PDF_TX_FIELD_IS_MULTILINE:
            value, ok = QInputDialog.getMultiLineText(parent, "填写表单", title, old)
        else:
            echo = (
                QLineEdit.EchoMode.Password
                if widget.field_flags & fitz.PDF_TX_FIELD_IS_PASSWORD
                else QLineEdit.EchoMode.Normal
            )
            value, ok = QInputDialog.getText(parent, "填写表单", title, echo, old)
        if not ok:
            return False
        if widget.text_maxlen and len(value) > widget.text_maxlen:
            raise ValueError(f"此字段最多允许 {widget.text_maxlen} 个字符。")
    else:
        QMessageBox.information(
            parent, "表单", "仅支持填写文本、选项和列表。数字证书签署需要专用签名工具。"
        )
        return False
    if value == old:
        return False
    with doc.change("填写表单", permission=fitz.PDF_PERM_FORM):
        _fill_widget(widget, value)
    return True


class _SignaturePad(QWidget):
    """The preview is independent of the image to keep the guide line out of the PDF."""

    def __init__(self):
        super().__init__()
        self.setFixedSize(452, 170)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.image = QImage(self.width() * 3, self.height() * 3, QImage.Format.Format_ARGB32)
        self.color = QColor("#192c57")
        self.clear()

    def clear(self):
        self.image.fill(Qt.GlobalColor.transparent)
        self.last = None
        self.ink = QRectF()
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#f6f8fb"))
        painter.setPen(QPen(QColor("#aab3be"), 1, Qt.PenStyle.DashLine))
        painter.drawLine(15, self.height() - 38, self.width() - 15, self.height() - 38)
        painter.drawImage(self.rect(), self.image)
        painter.end()

    def _draw(self, position, width=2.3):
        painter = QPainter(self.image)
        painter.scale(3, 3)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(self.color, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        if self.last is None:
            painter.drawPoint(position)
        else:
            painter.drawLine(self.last, position)
        painter.end()
        self.last = QPointF(position)
        self.ink |= QRectF(position.x() - 5, position.y() - 5, 10, 10)
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.last = None
            self._draw(event.position())

    def mouseMoveEvent(self, event):
        if self.last is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self._draw(event.position())

    def mouseReleaseEvent(self, event):
        self.last = None

    def tabletEvent(self, event):
        if event.type() == QEvent.Type.TabletRelease:
            self.last = None
        elif event.type() == QEvent.Type.TabletPress or self.last is not None:
            self._draw(event.position(), 1.1 + 2.5 * event.pressure())
        event.accept()

    def result(self):
        crop = self.ink.intersected(QRectF(self.rect()))
        if crop.isEmpty():
            return None
        return self.image.copy(QRectF(crop.topLeft() * 3, crop.size() * 3).toAlignedRect())


def _typed_signature(name):
    if not name:
        return None
    font = QFont("KaiTi")
    font.setPixelSize(100)
    font.setItalic(True)
    bounds = QFontMetrics(font).boundingRect(name).adjusted(-16, -12, 16, 12)
    image = QImage(bounds.size(), QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setPen(QColor("#192c57"))
    painter.setFont(font)
    painter.drawText(-bounds.left(), -bounds.top(), name)
    painter.end()
    return image


def sign(parent, doc, index, rect):
    with _Editor(parent, "添加签名", "放置签名") as dialog:
        tabs = QTabWidget()
        dialog.fields.addRow(tabs)
        handwritten = QWidget()
        layout = QVBoxLayout(handwritten)
        pad = _SignaturePad()
        layout.addWidget(pad)
        erase = QPushButton("清空")
        erase.clicked.connect(pad.clear)
        layout.addWidget(erase, alignment=Qt.AlignmentFlag.AlignRight)
        tabs.addTab(handwritten, "手写")
        typed = QWidget()
        layout = QVBoxLayout(typed)
        typed_name = QLineEdit()
        typed_name.setMaxLength(48)
        typed_name.setPlaceholderText("输入姓名")
        preview = QLabel()
        preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(preview)
        layout.addWidget(typed_name)

        def update_preview(value):
            preview.clear()
            img = _typed_signature(value.strip())
            if img is not None:
                preview.setPixmap(
                    QPixmap.fromImage(img).scaled(
                        425,
                        110,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )

        typed_name.textChanged.connect(update_preview)
        tabs.addTab(typed, "输入姓名")
        imported = QWidget()
        layout = QVBoxLayout(imported)
        sample = QLabel()
        sample.setAlignment(Qt.AlignmentFlag.AlignCenter)
        image = None

        def load():
            nonlocal image
            try:
                img = _load_image(dialog)
            except ValueError as exc:
                QMessageBox.warning(dialog, "导入图片", str(exc))
                return
            if img is not None:
                image = img
                sample.setPixmap(
                    QPixmap.fromImage(img).scaled(
                        425,
                        140,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )

        browse = QPushButton("从图片导入")
        browse.clicked.connect(load)
        layout.addWidget(sample)
        layout.addWidget(browse)
        tabs.addTab(imported, "导入图片")
        dialog.hint("签名将作为图片放入页面，仅显示签名外观，不包含数字证书或身份验证。")
        while dialog.exec():
            if tabs.currentIndex() == 0:
                result = pad.result()
            elif tabs.currentIndex() == 1:
                result = _typed_signature(typed_name.text().strip())
            else:
                result = image
            if result is None:
                QMessageBox.information(dialog, "签名为空", "请先手写、输入姓名或导入签名图片。")
                continue
            with doc.change("添加签名"):
                _insert_image(doc.pdf[index], rect, result, size=144)
            return True
        return False


def add_link(parent, doc, index, rect):
    page = doc.pdf[index]
    existing = next(
        (link for link in page.get_links() if _center(rect) * page.rotation_matrix in link["from"]), None
    )
    if existing is not None:
        bounds = existing["from"] * page.derotation_matrix
    elif _click(rect):
        QMessageBox.information(parent, "添加链接", "请拖动框选链接的点击区域，或点击已有链接进行编辑。")
        return False
    else:
        bounds = rect
    with _Editor(parent, "编辑链接" if existing else "添加链接") as dialog:
        kind = QComboBox()
        kind.addItems(["打开网页或邮件", "跳转至文档页"])
        uri = QLineEdit("https://")
        number = QSpinBox()
        number.setRange(1, doc.pdf.page_count)
        number.setValue(index + 1)
        if existing:
            kind.addItem("删除链接")
            if existing["kind"] == fitz.LINK_GOTO:
                kind.setCurrentIndex(1)
                number.setValue(existing["page"] + 1)
            else:
                uri.setText(existing.get("uri", "https://"))
        dialog.fields.addRow("操作", kind)
        dialog.fields.addRow("地址", uri)
        dialog.fields.addRow("页码", number)

        def sync():
            dialog.fields.setRowVisible(uri, kind.currentIndex() == 0)
            dialog.fields.setRowVisible(number, kind.currentIndex() == 1)

        kind.currentIndexChanged.connect(sync)
        sync()
        while dialog.exec():
            link = None
            if kind.currentIndex() == 0:
                url = QUrl(uri.text().strip())
                if not url.isValid() or not (
                    (url.scheme() in ("http", "https") and url.host())
                    or (url.scheme() == "mailto" and "@" in url.path())
                ):
                    QMessageBox.warning(
                        dialog, "地址无效", "请输入完整的 https://、http:// 或 mailto: 地址。"
                    )
                    continue
                link = {
                    "kind": fitz.LINK_URI,
                    "from": bounds,
                    "uri": bytes(url.toEncoded()).decode("ascii"),
                }
            elif kind.currentIndex() == 1:
                link = {
                    "kind": fitz.LINK_GOTO,
                    "from": bounds,
                    "page": number.value() - 1,
                    "to": fitz.Point(0, 0),
                }
            with doc.change("编辑链接"):
                if existing:
                    page.delete_link(existing)
                if link:
                    page.insert_link(link)
            return True
        return False


_TESSDATA = Path(__file__).resolve().parent / "tessdata"


def _ocr_layer(page, language):
    """Render without annotations, transfer only OCR's invisible layer, never the scan."""
    if any("GlyphLessFont" in f[3] for f in page.get_fonts(full=True)):
        return None
    words = page.get_text("words")
    if words and not page.get_image_info():
        return None
    scale = min(
        200 / 72, 4500 / max(page.rect.width, page.rect.height), (12_000_000 / page.rect.get_area()) ** 0.5
    )
    pix = page.get_pixmap(
        matrix=fitz.Matrix(scale, scale), colorspace=fitz.csRGB, annots=False, alpha=False
    )
    dpi = max(1, round(72 * scale))
    pix.set_dpi(dpi, dpi)
    # A scanned page may already contain a searchable header or page number.
    for word in words:
        box = fitz.Rect(word[:4]) * page.rotation_matrix * fitz.Matrix(scale, scale)
        pix.set_rect(box.irect, (255, 255, 255))
    stream = pix.pdfocr_tobytes(language=language, tessdata=str(_TESSDATA))
    with fitz.open(stream=stream, filetype="pdf") as overlay:
        source = overlay[0]
        if not source.get_text().strip():
            return None
        # Strip the scan entirely. delete_image leaves a transparent bitmap
        # which can change antialiasing when an otherwise opaque PDF reopens.
        source.add_redact_annot(source.rect, fill=False, cross_out=False)
        source.apply_redactions(
            images=fitz.PDF_REDACT_IMAGE_REMOVE,
            graphics=fitz.PDF_REDACT_LINE_ART_NONE,
            text=fitz.PDF_REDACT_TEXT_NONE,
        )
        return overlay.tobytes(garbage=3, deflate=True)


def _apply_layer(page, data):
    with fitz.open(stream=data, filetype="pdf") as layer:
        page.show_pdf_page(_bounds(page), layer, 0, rotate=page.rotation, keep_proportion=False)


def ocr(parent, doc, index):
    with _Editor(parent, "识别扫描件文字", "开始识别") as dialog:
        languages = QComboBox()
        languages.addItem("简体中文 + 英文", "chi_sim+eng")
        languages.addItem("英文", "eng")
        languages.addItem("简体中文", "chi_sim")
        dialog.fields.addRow("识别语言", languages)
        start, end = QSpinBox(), QSpinBox()
        for spinner in (start, end):
            spinner.setRange(1, doc.pdf.page_count)
            spinner.setValue(index + 1)
        pages = QHBoxLayout()
        pages.addWidget(start)
        pages.addWidget(QLabel("至"))
        pages.addWidget(end)
        all_pages = QPushButton("全部")
        all_pages.clicked.connect(lambda: (start.setValue(1), end.setValue(doc.pdf.page_count)))
        pages.addWidget(all_pages)
        dialog.fields.addRow("页面范围", pages)
        dialog.hint(
            "本地识别并添加可搜索、可复制的隐形文字层。原扫描图像保持不变，识别结果可能有误，请对照原图核实。"
        )
        if not dialog.exec():
            return False
        if start.value() > end.value():
            raise ValueError("起始页不能大于结束页。")
        total = end.value() - start.value() + 1
        progress = QProgressDialog("准备识别", "取消", 0, total, parent)
        progress.setWindowModality(Qt.WindowModality.ApplicationModal)
        progress.setWindowTitle("本地文字识别")
        progress.setMinimumDuration(0)
        progress.setAutoClose(False)
        progress.setAutoReset(False)
        layers = {}
        try:
            for offset, number in enumerate(range(start.value() - 1, end.value())):
                progress.setLabelText(f"正在识别第 {number + 1} 页   ·   {offset + 1} / {total}")
                progress.setValue(offset)
                if progress.wasCanceled():
                    return False
                layer = _ocr_layer(doc.pdf[number], languages.currentData())
                if layer:
                    layers[number] = layer
            progress.setValue(total)
            if progress.wasCanceled():
                return False
        finally:
            progress.close()
            progress.deleteLater()
        if not layers:
            QMessageBox.information(
                parent, "文字识别", "没有识别到需要添加的文字。页面可能已有文本，或图像不够清晰。"
            )
            return False
        with doc.change("识别扫描件文字"):
            for number, data in layers.items():
                _apply_layer(doc.pdf[number], data)
        QMessageBox.information(
            parent, "识别完成", f"已为 {len(layers)} 页添加文字层。现在可搜索或复制，保存后即可保留。"
        )
        return True

"""PDF session. Geometry is in unrotated PyMuPDF page coordinates (points)."""

from __future__ import annotations

import hashlib
import math
import os
import re
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass
from itertools import cycle
from pathlib import Path

import pymupdf as fitz


class PasswordRequired(ValueError):
    pass


class ExternalChangeError(OSError):
    pass


def _identity(stat):
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


def _file_state(stream, data=None):
    # Synchronization tools can preserve size and modification time despite
    # changing the contents. Hash the exact bytes opened, not a later reread.
    s = os.fstat(stream.fileno())
    digest = hashlib.sha256(data) if data is not None else hashlib.file_digest(stream, "sha256")
    return _identity(s), digest.digest()


def _fingerprint(path):
    try:
        with open(path, "rb") as stream:
            return _file_state(stream)
    except FileNotFoundError:
        return None


def _replace_verified(tmp, target, expected):
    # Windows indexing or scanning a newly written PDF can hold a short-lived
    # sharing lock. Recheck the destination on every retry, never delete it.
    for wait in (0.025, 0.075, 0.2, 0.4, 0.5, 0.5, 0):
        try:
            if _fingerprint(target) != expected:
                raise ExternalChangeError("保存期间目标文件已被修改，请另存为。")
            # A new destination might have appeared since the last check.
            # On Windows rename refuses to overwrite it, unlike replace.
            if expected is None and os.name == "nt":
                os.rename(tmp, target)
            else:
                os.replace(tmp, target)
            return
        except FileExistsError as exc:
            raise ExternalChangeError("保存期间已出现同名文件，请另选文件名。") from exc
        except PermissionError as exc:
            if not wait or getattr(exc, "winerror", None) not in (5, 32, 33):
                raise
            time.sleep(wait)


def _authenticate(pdf, password):
    if not pdf.is_pdf or not pdf.page_count:
        raise ValueError("请选择包含页面的 PDF 文件。")
    level = pdf.authenticate(password) if pdf.needs_pass or password else 1
    if not level:
        raise PasswordRequired("需要输入正确的 PDF 打开密码。")
    return bool(level & 4)


@dataclass
class _State:
    version: int
    index: int | None
    data: bytes | str


class Document:
    """Own the live PDF, undo states and the identity of the last saved file.

    For a new stroke only the page's /Annots array changes among pre-existing
    objects. Keep its previous value; copying a whole PDF on pen-up would stall
    handwriting. Structural changes use an independent PDF snapshot instead.
    """

    def __init__(self, path=None, password=""):
        self.path = str(Path(path).resolve()) if path else None
        self._password = password or ""
        self._source = None
        self._undo = []
        self._redo = []
        self._changing = False
        self._version = self._serial = 0
        self._saved = 0 if self.path else -1
        if self.path:
            # A file-backed MuPDF document locks its source on Windows and
            # cannot be atomically replaced. Keep a stable read snapshot.
            with open(self.path, "rb") as stream:
                data = stream.read()
                self._source = _file_state(stream, data)
            self.pdf = self._open(data)
        else:
            self.pdf = fitz.open()
            self.pdf.new_page(width=595, height=842)
            self._owner = True

    def _open(self, data):
        pdf = fitz.open(stream=data, filetype="pdf")
        try:
            self._owner = _authenticate(pdf, self._password)
            return pdf
        except Exception:
            pdf.close()
            raise

    def close(self):
        if not self.pdf.is_closed:
            self.pdf.close()
        self._undo.clear()
        self._redo.clear()
        self._password = ""

    @property
    def can_undo(self):
        return bool(self._undo)

    @property
    def can_redo(self):
        return bool(self._redo)

    @property
    def dirty(self):
        return self._version != self._saved

    def allowed(self, permission):
        return self._owner or (self.pdf.permissions & permission) == permission

    def _snapshot(self, index=None):
        if index is None:
            data = self.pdf.tobytes(encryption=fitz.PDF_ENCRYPT_KEEP, no_new_id=True)
        else:
            # An /Annots array may itself be an indirect object.
            t, data = self.pdf.xref_get_key(self.pdf.page_xref(index), "Annots")
            if t == "xref":
                data = self.pdf.xref_object(int(data.split()[0]), compressed=True)
        return _State(self._version, index, data)

    def _restore(self, state):
        if state.index is None:
            old, self.pdf = self.pdf, self._open(state.data)
            old.close()
        else:
            page = self.pdf[state.index]
            self.pdf.xref_set_key(page.xref, "Annots", state.data)
            fitz.mupdf.pdf_sync_annots(fitz._as_pdf_page(page))
        self._version = state.version

    @contextmanager
    def change(self, label, permission=fitz.PDF_PERM_MODIFY, *, _page=None):
        if not self.allowed(permission):
            raise PermissionError(f"此 PDF 未授权执行“{label}”。")
        if self._changing:
            yield self.pdf
            return
        before = self._snapshot(_page)
        self._changing = True
        try:
            yield self.pdf
            if not self.pdf.page_count:
                raise ValueError("文档至少需要保留一页。")
        except BaseException:
            self._restore(before)
            raise
        finally:
            self._changing = False
        self._undo.append(before)
        self._redo.clear()
        self._serial += 1
        self._version = self._serial
        # Budget full-file snapshots while preserving ordinary pen history.
        size = 0
        for i, item in enumerate(reversed(self._undo)):
            size += len(item.data)
            if i >= 512 or (size > 128 * 1024**2 and i > 0):
                del self._undo[:-i]
                break

    def _step(self, source, target):
        if self._changing or not source:
            return False
        state = source[-1]
        current = self._snapshot(state.index)
        self._restore(state)
        source.pop()
        target.append(current)
        return True

    def undo(self):
        return self._step(self._undo, self._redo)

    def redo(self):
        return self._step(self._redo, self._undo)

    def changed_on_disk(self):
        return self.path is not None and _fingerprint(self.path) != self._source

    def set_source(self, path):
        self.path = str(path)
        self._source = _fingerprint(self.path)

    def save(self, path=None):
        if self._changing:
            raise RuntimeError("请在操作完成后保存。")
        if not path and not self.path:
            raise ValueError("请指定保存路径。")
        target = str(Path(path or self.path).absolute())
        if not self.path or os.path.normcase(target) != os.path.normcase(self.path):
            target = str(Path(target).resolve())
        original = self.path and os.path.normcase(target) == os.path.normcase(self.path)
        expected = self._source if original else _fingerprint(target)
        fd, tmp = tempfile.mkstemp(dir=Path(target).parent, suffix=".pdf")
        os.close(fd)
        try:
            # Clean a detached copy. Unreferenced objects may still be needed
            # by Undo, but they must never leak into the saved, redacted PDF.
            with self._open(self._snapshot().data) as clean:
                clean.save(tmp, garbage=1, deflate=True, encryption=fitz.PDF_ENCRYPT_KEEP)
            with fitz.open(tmp) as check:
                _authenticate(check, self._password)
                if check.page_count != self.pdf.page_count or check.is_repaired:
                    raise OSError("PDF 保存校验失败，原文件未改动。")
            with open(tmp, "r+b") as stream:
                os.fsync(stream.fileno())
                written = _file_state(stream)
            _replace_verified(tmp, target, expected)
        finally:
            Path(tmp).unlink(missing_ok=True)
        # Never mark a tab clean if another program already replaced or
        # removed the file during publication. Avoid rereading a large PDF.
        try:
            current = _identity(os.stat(target))
        except FileNotFoundError:
            current = None
        if current != written[0]:
            raise ExternalChangeError("文件刚保存就被其他程序改动或移除，请另存为副本。")
        self.path, self._source = target, written
        self._saved = self._version
        return target

    def annotate(self, index, kind, points, color, width, opacity=1.0, text="", fill=None, pressures=None):
        pts = list(points)
        if not pts:
            raise ValueError("缺少批注位置。")
        with self.change("添加批注", fitz.PDF_PERM_ANNOTATE, _page=index):
            p = self.pdf[index]
            if kind in ("highlight", "underline", "strikeout"):
                a = getattr(p, "add_" + kind + "_annot")(pts)
            elif kind == "ink":
                if len(pts) == 1:
                    pts.append((pts[0][0] + 0.01, pts[0][1] + 0.01))
                    if pressures:
                        pressures = [pressures[0]] * 2
                a = p.add_ink_annot([[tuple(point) for point in pts]])
            elif kind in ("line", "arrow"):
                a = p.add_line_annot(pts[0], pts[-1])
                if kind == "arrow":
                    a.set_line_ends(fitz.PDF_ANNOT_LE_NONE, fitz.PDF_ANNOT_LE_CLOSED_ARROW)
            elif kind in ("polyline", "polygon"):
                a = getattr(p, "add_" + kind + "_annot")(pts)
            elif kind == "note":
                a = p.add_text_annot(pts[0], text)
            else:
                if len(pts) > 1:
                    rect = fitz.Rect(pts[0], pts[-1]).normalize()
                else:
                    x, y = fitz.Point(pts[0]) * p.rotation_matrix
                    if kind == "text":
                        lines = text.splitlines() or [""]
                        w = min(370, max(96, width * (max(map(len, lines)) + 1)))
                        rows = sum(max(1, math.ceil(len(s) * width / (w - 4))) for s in lines)
                        h = (rows + 0.45) * width * 1.22
                    else:
                        w, h = 150, 44
                    x, y = max(0, min(x, p.rect.width - w)), max(0, min(y, p.rect.height - h))
                    rect = fitz.Rect(x, y, x + w, y + h) * p.derotation_matrix
                if kind == "rect":
                    a = p.add_rect_annot(rect)
                elif kind == "ellipse":
                    a = p.add_circle_annot(rect)
                elif kind == "stamp":
                    a = p.add_stamp_annot(rect)
                elif kind == "text":
                    a = p.add_freetext_annot(
                        rect,
                        text,
                        rotate=p.rotation,
                        fontsize=width,
                        text_color=color,
                        fill_color=fill,
                        opacity=opacity,
                    )
                    # MuPDF otherwise chooses a Japanese font missing many
                    # simplified Chinese glyphs, even for UTF-16 contents.
                    a.set_language("zh-Hans")
                    a.update(opacity=opacity)
                else:
                    raise ValueError(f"未知批注类型：{kind}")
            if kind != "text":
                a.set_colors(stroke=color, fill=fill)
                if kind in ("ink", "rect", "ellipse", "line", "arrow", "polygon", "polyline"):
                    a.set_border(width=width)
                if text:
                    a.set_info(content=text)
                a.update(opacity=opacity)
                if kind == "stamp" and text:
                    _stamp(p, a, rect, text, color)
                elif kind == "ink" and pressures is not None:
                    _pressure(p, a, pressures)
            return a.xref

    def hit(self, index, point, radius=4):
        page = self.pdf[index]
        result = 0
        x, y = point
        for a in iter_annotations(page, fitz.Rect(x - radius, y - radius, x + radius, y + radius)):
            if a.flags & (fitz.PDF_ANNOT_IS_HIDDEN | fitz.PDF_ANNOT_IS_NO_VIEW):
                continue
            if _contains(a, point, radius):
                result = a.xref
        return result

    def erase(self, index, point, radius, partial=False):
        return self.erase_path(index, [point], radius, partial)

    def erase_path(self, index, points, radius, partial=False):
        """One eraser gesture is one undo step, including all crossed strokes."""
        centers = list(_sample_eraser(points, radius))
        if not centers:
            return False
        page = self.pdf[index]
        hits = []
        xs, ys = zip(*centers)
        area = fitz.Rect(min(xs) - radius, min(ys) - radius, max(xs) + radius, max(ys) + radius)
        for a in editable_ink(page, area):
            left, top, right, bottom = a.bounds + (-radius, -radius, radius, radius)
            candidates = [(x, y) for x, y in centers if left <= x <= right and top <= y <= bottom]
            if not candidates:
                continue
            # Converting a native InkList to Python points is expensive. Read
            # it only once per candidate, even for long eraser gestures.
            strokes = a.vertices
            reach = radius + a.border.get("width", 1) / 2
            if any(_touches(strokes, pt, reach) for pt in candidates):
                hits.append((a.xref, candidates, strokes))
        if not hits:
            return False
        with self.change("擦除批注", fitz.PDF_PERM_ANNOTATE, _page=index):
            for xref, candidates, strokes in hits:
                a = page.load_annot(xref)
                if partial:
                    _erase_ink(page, a, strokes, candidates, radius)
                page.delete_annot(a)
        return True

    def remove_annot(self, index, xref):
        with self.change("删除批注", fitz.PDF_PERM_ANNOTATE, _page=index):
            page = self.pdf[index]
            page.delete_annot(_editable(page, xref))

    def move_annot(self, index, xref, dx, dy):
        with self.change("移动批注", fitz.PDF_PERM_ANNOTATE):
            page = self.pdf[index]
            a = _editable(page, xref)
            _translate(self.pdf, a, dx, dy)

    def edit_annot(self, index, xref, *, color=None, width=None, opacity=None, text=None):
        with self.change("编辑批注", fitz.PDF_PERM_ANNOTATE):
            page = self.pdf[index]
            a = _editable(page, xref)
            if text is not None:
                a.set_info(content=text)
            if a.type[1] == "FreeText":
                if text is not None:
                    a.set_language("zh-Hans")
                a.update(fontsize=width or 0, text_color=color, opacity=opacity)
            else:
                stamp = a.type[1] == "Stamp" and a.info["name"] == "Inkstone"
                bounds = a.bounds
                if color is not None:
                    a.set_colors(stroke=color)
                if width is not None:
                    a.set_border(width=width)
                a.update(opacity=opacity)
                if stamp:
                    _stamp(page, a, bounds, a.info["content"], a.colors["stroke"])
                if a.type[1] == "Ink":
                    _pressure(page, a, _pressures(page, a))


def _stamp(page, a, rect, text, color):
    """Give a standard PDF Stamp the appearance of a bordered CJK label."""
    pdf = page.parent
    visual = rect * page.rotation_matrix
    size = min(visual.height * 0.7, (visual.width - 8) / max(len(text), 1))
    if size < 2:
        raise ValueError("图章区域太小，请扩大范围。")
    border = min(2, visual.height / 14)
    label = page.add_freetext_annot(
        rect + (border / 2, border / 2, -border / 2, -border / 2),
        text,
        fontsize=size,
        text_color=color,
        border_width=border,
        align=1,
        rotate=page.rotation,
    )
    label.set_language("zh-Hans")
    label.update(opacity=a.opacity)
    for key in ("AP/N", "Rect"):
        pdf.xref_set_key(a.xref, key, pdf.xref_get_key(label.xref, key)[1])
    pdf.xref_set_key(a.xref, "Name", "/Inkstone")
    page.delete_annot(label)


_LOCKED = fitz.PDF_ANNOT_IS_READ_ONLY | fitz.PDF_ANNOT_IS_LOCKED | fitz.PDF_ANNOT_IS_LOCKED_CONTENTS
_NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)")


def _editable(page, xref):
    a = page.load_annot(xref)
    if not a:
        raise ValueError("找不到此批注。")
    if a.flags & _LOCKED:
        raise PermissionError("此批注已锁定。")
    return a


def _translate(pdf, a, dx, dy):
    # All PDF geometry arrays below use bottom-left coordinates. Moving only
    # /Rect would leave ink and text markup vertices behind in other readers.
    for key in ("Rect", "InkList", "QuadPoints", "Vertices", "L", "CL"):
        t, v = pdf.xref_get_key(a.xref, key)
        if t != "array":
            continue
        axis = cycle((dx, -dy))
        moved = _NUMBER.sub(lambda m: f"{float(m[0]) + next(axis):.5f}", v)
        pdf.xref_set_key(a.xref, key, moved)


def _dist(point, start, end):
    x, y = point[0] - start[0], point[1] - start[1]
    dx, dy = end[0] - start[0], end[1] - start[1]
    t = min(1, max(0, (x * dx + y * dy) / (dx * dx + dy * dy or 1)))
    return math.hypot(x - t * dx, y - t * dy)


def _pressures(page, a):
    kind, values = page.parent.xref_get_key(a.xref, "InkstonePressure")
    return [float(p) for p in _NUMBER.findall(values)] if kind == "array" else []


def _pressure(page, a, pressures):
    """Keep native InkList for editing and a variable-width appearance for display."""
    if not pressures:
        return
    pdf = page.parent
    paths = re.findall(r"\[([^][]+)]", pdf.xref_get_key(a.xref, "InkList")[1])
    samples = [min(1, max(0, float(p))) for p in pressures]
    if sum(len(_NUMBER.findall(path)) for path in paths) != 2 * len(samples):
        return
    pdf.xref_set_key(a.xref, "InkstonePressure", "[" + " ".join(f"{p:.3f}" for p in samples) + "]")
    width = a.border["width"]
    commands = ["q", "1 J 1 j"]
    if b"/H gs" in a._getAP():
        commands.append("/H gs")
    commands.append(fitz.ColorCode(a.colors["stroke"], "c"))
    i = 0
    for path in paths:
        coords = iter(_NUMBER.findall(path))
        previous = None
        for x, y in zip(coords, coords):
            if previous:
                w = width * (0.35 + 0.9 * samples[i])
                commands.append(f"{w:.3f} w {previous} m {x} {y} l S")
            previous = f"{x} {y}"
            i += 1
    commands.append("Q")
    a._setAP("\n".join(commands).encode("ascii"))


def _sample_eraser(points, radius):
    previous = None
    for point in points:
        pt = fitz.Point(point)
        if previous is not None:
            gap = pt - previous
            count = math.ceil(abs(gap) / max(0.5, radius))
            for i in range(1, count):
                yield previous + gap * (i / count)
        yield pt
        previous = pt


def _clip_stroke(stroke, centers, radius):
    """Split an ink polyline at eraser disk boundaries, interpolating pressure."""
    if len(stroke) == 1:
        if all(_dist(pt, stroke[0], stroke[0]) > radius for pt in centers):
            yield stroke
        return
    part = []
    for start, end in zip(stroke, stroke[1:]):
        x, y, pressure = start
        dx, dy, dp = end[0] - x, end[1] - y, end[2] - pressure
        length2 = dx * dx + dy * dy
        if not length2:
            continue
        # t is the fraction along a segment. Find the covered intervals.
        gaps = []
        for cx, cy in centers:
            t = ((cx - x) * dx + (cy - y) * dy) / length2
            h2 = radius**2 - ((cx - x) - t * dx) ** 2 - ((cy - y) - t * dy) ** 2
            if h2 > 0:
                delta = math.sqrt(h2 / length2)
                if t + delta > 0 and t - delta < 1:
                    gaps.append((max(0, t - delta), min(1, t + delta)))

        def at(t):
            return (x + dx * t, y + dy * t, pressure + dp * t)

        begin = 0
        for left, right in sorted(gaps):
            if left > begin:
                if not part:
                    part.append(at(begin))
                part.append(at(left))
            if part:
                yield part
                part = []
            begin = max(begin, right)
        if begin < 1:
            if not part:
                part.append(at(begin))
            part.append(end)
    if part:
        yield part


def iter_annotations(page, clip=None):
    """Read in paint order, optionally restricting work to a gesture's PDF bounds.

    Finish iterating before changing the page or deleting an annotation.
    """
    first = page.first_annot
    if not first:
        return
    # MuPDF bounds are in displayed coordinates. Test them before wrapping
    # individual pen strokes, especially when thousands share a page.
    if clip is not None:
        clip = clip * page.rotation_matrix
    item = first.this
    while item.m_internal:
        if clip is not None:
            r = fitz.mupdf.pdf_bound_annot(item)
            if r.x1 < clip.x0 or r.x0 > clip.x1 or r.y1 < clip.y0 or r.y0 > clip.y1:
                item = fitz.mupdf.pdf_next_annot(item)
                continue
        annot = fitz.Annot(item)
        annot.parent = page
        yield annot
        item = fitz.mupdf.pdf_next_annot(item)


def editable_ink(page, clip=None):
    for a in iter_annotations(page, clip):
        if a.type[0] == fitz.PDF_ANNOT_INK and not a.flags & (
            _LOCKED | fitz.PDF_ANNOT_IS_HIDDEN | fitz.PDF_ANNOT_IS_NO_VIEW
        ):
            yield a


@dataclass
class InkStyle:
    """Detached handwriting data shared by partial erasure and copy/paste."""

    color: list
    width: float
    opacity: float
    blend: str | None
    info: dict
    pressures: list

    @classmethod
    def read(cls, page, a):
        return cls(
            a.colors["stroke"],
            a.border.get("width", 1),
            a.opacity,
            a.blendmode,
            a.info,
            _pressures(page, a),
        )

    def add(self, page, paths):
        a = page.add_ink_annot(paths)
        a.set_info(info=self.info)
        a.set_colors(stroke=self.color)
        a.set_border(width=self.width)
        a.update(opacity=self.opacity, blend_mode=self.blend)
        _pressure(page, a, self.pressures)
        return a.xref


def _erase_ink(page, a, strokes, centers, radius):
    style = InkStyle.read(page, a)
    paths, strengths = [], []
    samples = iter(style.pressures)
    for stroke in strokes:
        line = [(x, y, next(samples, 0)) for x, y in stroke]
        for part in _clip_stroke(line, centers, radius + style.width / 2):
            paths.append([(x, y) for x, y, _ in part])
            strengths.extend(p for _, _, p in part)
    if paths:
        if style.pressures:
            style.pressures = strengths
        style.add(page, paths)


def _touches(strokes, point, radius):
    for stroke in strokes:
        if len(stroke) == 1 and _dist(point, stroke[0], stroke[0]) <= radius:
            return True
        if any(_dist(point, p1, p2) <= radius for p1, p2 in zip(stroke, stroke[1:])):
            return True
    return False


def _contains(a, point, radius):
    rp = fitz.Point(point)
    rect = a.bounds
    if rp not in rect + (-radius, -radius, radius, radius):
        return False
    kind = a.type[1]
    if kind in ("Highlight", "Underline", "StrikeOut", "Squiggly"):
        vertices = a.vertices
        return any(
            rp in fitz.Quad(vertices[i : i + 4]).rect + (-radius, -radius, radius, radius)
            for i in range(0, len(vertices), 4)
        )
    if kind in ("Ink", "Line", "PolyLine", "Polygon"):
        strokes = a.vertices if kind == "Ink" else [a.vertices]
        radius += a.border.get("width", 1) / 2
        if kind == "Polygon":
            strokes[0] += strokes[0][:1]
        return _touches(strokes, point, radius)
    return True

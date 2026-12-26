"""A paginated PDF surface. All editing coordinates are unrotated PDF points."""

import bisect
import math
import time
from collections import OrderedDict, deque
from dataclasses import dataclass

import pymupdf as fitz
from PySide6.QtCore import Qt, QPointF, QRectF, QTimer, Signal
from PySide6.QtGui import QImage, QPainter, QColor
from PySide6.QtWidgets import QAbstractScrollArea, QFrame

from gestures import InputMixin

GAP = 16
TILE = 768


@dataclass(frozen=True)
class ViewPosition:
    page: int
    fit: str
    zoom: float
    spread: bool
    x: float
    y: float


def as_point(p):
    return fitz.Point(p.x(), p.y())


class PdfView(InputMixin, QAbstractScrollArea):
    changed = Signal()
    annotated = Signal(int)
    location = Signal()
    moved = Signal()
    command = Signal(str)
    request = Signal(str, int, object)
    message = Signal(str)
    rendered = Signal()

    def __init__(self, doc, parent=None):
        super().__init__(parent)
        self.doc = doc
        self.setFrameShape(QFrame.NoFrame)
        self.setFocusPolicy(Qt.StrongFocus)
        self.viewport().setAttribute(Qt.WA_AcceptTouchEvents)
        # TouchUpdate already handles two-finger navigation.
        self.viewport().ungrabGesture(Qt.PanGesture)
        self.viewport().setAttribute(Qt.WA_OpaquePaintEvent)
        self.viewport().setMouseTracking(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.vbar = self.verticalScrollBar()
        self.hbar = self.horizontalScrollBar()
        self.vbar.setSingleStep(48)
        self.hbar.setSingleStep(48)
        self.fit = "width"
        self.zoom = 1.0
        self.current = 0
        self.back = deque(maxlen=80)
        self.forward = deque(maxlen=80)
        self.spread = False
        self.night = False
        self.search_marks = {}
        self.search_focus = None
        self.selection_bar = None
        self._reflowing = False
        self._tiles = OrderedDict()
        self._displays = OrderedDict()
        self._transforms = {}
        self._cache_bytes = 0
        self._painted = False
        self._repaint = QTimer(self, interval=1, singleShot=True)
        self._repaint.timeout.connect(self.viewport().update)
        self._measure = QTimer(self, interval=12)
        self._measure.timeout.connect(self._more_sizes)
        self.init_gestures()
        self.reload()

    def cleanup(self, *, close_document=True):
        self._repaint.stop()
        self._measure.stop()
        self.stop_motion()
        self.clear_cache()
        if close_document:
            self.doc.close()

    def clear_cache(self):
        self._display_page = None
        self._displays.clear()
        self._transforms.clear()
        self._edit_boxes.clear()
        self._tiles.clear()
        self._cache_bytes = 0

    def reload(self, index=0, *, keep_trail=False):
        self._measure.stop()
        if not keep_trail:
            self.back.clear()
            self.forward.clear()
        self.clear_cache()
        self.cancel_selection()
        self.search_marks.clear()
        self.search_focus = None
        n = len(self.doc.pdf)
        if not n:
            raise ValueError("文档中没有可显示的页面")
        self.current = max(0, min(n - 1, index))
        self.dims = [self._page_size(self.current)] * n
        self._measured = min(16, n)
        for i in range(self._measured):
            self.dims[i] = self._page_size(i)
        self._layout()
        self.jump(self.current, remember=False)
        if self._measured < n and self.isVisible():
            self._measure.start()

    def showEvent(self, event):
        super().showEvent(event)
        if self._measured < len(self.dims) and not self.doc.pdf.is_closed:
            self._measure.start()

    def hideEvent(self, event):
        self._measure.stop()
        self.stop_motion()
        # Inactive tabs can reuse their tiles without holding native page data.
        self._displays.clear()
        self._display_page = None
        super().hideEvent(event)

    def _page_size(self, i):
        r = self.doc.pdf[i].rect
        return max(1, r.width), max(1, r.height)

    def _measure_target(self, index):
        # A jump can land far ahead of background measurement. Fit the actual
        # pair immediately, including a rotated or differently sized neighbour.
        cols = 2 if self.spread else 1
        start = index // cols * cols
        changed = False
        for i in range(max(start, self._measured), min(start + cols, len(self.dims))):
            size = self._page_size(i)
            if size != self.dims[i]:
                self.dims[i] = size
                changed = True
        return changed

    def _more_sizes(self):
        if not self.isVisible() or self.drag:
            return
        end = min(self._measured + 80, len(self.dims))
        anchor = None
        t = time.monotonic()
        while self._measured < end:
            i = self._measured
            self._measured += 1
            try:
                size = self._page_size(i)
                if size != self.dims[i]:
                    if anchor is None:
                        anchor = self.anchor()
                    self.dims[i] = size
            except Exception:
                continue
            if time.monotonic() - t > 0.006:
                break
        if anchor is not None:
            self._layout(anchor)
        if self._measured == len(self.dims):
            self._measure.stop()

    def invalidate(self, i=None, bounds=None):
        if i is None:
            self.clear_cache()
        else:
            self._edit_boxes.pop(i, None)
            self._transforms.pop(i, None)
            self._displays.pop(i, None)
            if self._display_page == i:
                self._display_page = None
            if bounds is not None:
                bounds = bounds * self._transform(i)[0]
            for key in [key for key in self._tiles if key[0] == i]:
                _, z, x, y, _ = key
                if bounds is not None and not bounds.intersects(
                    fitz.Rect(x / z, y / z, (x + TILE) / z, (y + TILE) / z)
                ):
                    continue
                self._cache_bytes -= self._tiles.pop(key)[0].sizeInBytes()
        self.viewport().update()

    def changed_page(self, index, bounds=None):
        self.invalidate(index, bounds)
        self.annotated.emit(index)

    def _box(self, i):
        # Only construct rectangles for pages we actually visit or paint.
        w, h = self.dims[i]
        z = self.zoom
        row = i // 2 if self.spread else i
        x = (self._total_width - w * z) / 2
        if self.spread:
            if i % 2:
                x += (self.dims[i - 1][0] * z + GAP) / 2
            elif i + 1 < len(self.dims):
                x -= (self.dims[i + 1][0] * z + GAP) / 2
        return QRectF(x, self.rows[row], w * z, h * z)

    def page_rect(self, i):
        return self._box(i).translated(-self.hbar.value(), -self.vbar.value())

    def _transform(self, i):
        # Loading an annotated page for each pen point or search box is expensive.
        # Matrices are independent of zoom and hold no references to the PDF page.
        if i not in self._transforms:
            page = self.doc.pdf[i]
            self._transforms[i] = page.rotation_matrix, page.derotation_matrix
        return self._transforms[i]

    def to_pdf(self, i, pos):
        rel = pos - self.page_rect(i).topLeft()
        p = fitz.Point(rel.x() / self.zoom, rel.y() / self.zoom)
        return p * self._transform(i)[1]

    def from_pdf(self, i, pt):
        x, y = fitz.Point(pt) * self._transform(i)[0]
        return self.page_rect(i).topLeft() + QPointF(x * self.zoom, y * self.zoom)

    def from_rect(self, i, rect):
        r = fitz.Rect(rect) * self._transform(i)[0]
        base = self.page_rect(i).topLeft()
        return QRectF(
            base.x() + r.x0 * self.zoom,
            base.y() + r.y0 * self.zoom,
            r.width * self.zoom,
            r.height * self.zoom,
        )

    def visible_pages(self):
        first = max(0, bisect.bisect_right(self.rows, self.vbar.value()) - 1)
        end = bisect.bisect_right(self.rows, self.vbar.value() + self.viewport().height())
        cols = 2 if self.spread else 1
        return range(first * cols, min(end * cols, len(self.dims)))

    def page_at(self, pos):
        return next((i for i in self.visible_pages() if self.page_rect(i).contains(pos)), None)

    def anchor(self, pos=None):
        if not hasattr(self, "rows"):
            return None
        pos = pos or QPointF(self.viewport().width() / 2, self.viewport().height() / 2)
        i = self.page_at(pos)
        if i is None:
            i = min(self.current, len(self.dims) - 1)
        point = (pos - self.page_rect(i).topLeft()) / self.zoom
        return i, point, pos

    def _layout(self, anchor=None):
        if self._reflowing or not hasattr(self, "dims"):
            return
        self._reflowing = True
        vw, vh = self.viewport().width(), self.viewport().height()
        cols = 2 if self.spread else 1
        w, h = self.dims[self.current]
        if self.spread:
            start = self.current // 2 * 2
            group = self.dims[start : start + 2]
            w, h = sum(a for a, b in group), max(b for a, b in group)
        if self.fit:
            width_scale = max(10, vw - GAP * (cols + 1)) / w
            self.zoom = max(
                0.03,
                min(
                    8.0, width_scale if self.fit == "width" else min(width_scale, max(10, vh - 2 * GAP) / h)
                ),
            )
        z = self.zoom
        rows = []
        totalw = vw
        y = float(GAP)
        dims = self.dims
        for i in range(0, len(dims), cols):
            rows.append(y)
            pw, ph = dims[i]
            width = pw * z + 2 * GAP
            if cols == 2 and i + 1 < len(dims):
                other_w, other_h = dims[i + 1]
                width += other_w * z + GAP
                ph = max(ph, other_h)
            totalw = max(totalw, width)
            y += ph * z + GAP
        self.rows, self._total_width = rows, totalw
        self.hbar.setRange(0, max(0, math.ceil(totalw - vw - 1e-6)))
        self.vbar.setRange(0, max(0, math.ceil(y - vh - 1e-6)))
        self.hbar.setPageStep(vw)
        self.vbar.setPageStep(vh)
        if anchor:
            i, pt, pos = anchor
            offset = self._box(i).topLeft() + pt * z - pos
            self.hbar.setValue(round(offset.x()))
            self.vbar.setValue(round(offset.y()))
        self._reflowing = False
        self.viewport().update()
        self.location.emit()
        if self.selection_bar and not self.selection_bar.isHidden():
            self.selection_bar.reposition()

    def set_zoom(self, scale, pos=None):
        if isinstance(scale, str):
            self.fit = scale
            if scale == "width":
                self._layout(self._width_anchor())
            else:
                self.jump(self.current, remember=False)
                return
        else:
            anchor = self.anchor(pos)
            self.fit = ""
            self.zoom = max(0.08, min(12.0, float(scale)))
            self._layout(anchor)
        self.moved.emit()

    def set_spread(self, on):
        self.spread = on
        self._layout()
        self.jump(self.current, remember=False)

    def position(self):
        """Keep a PDF-space reading position independent of layout pixels."""
        r = self.page_rect(self.current)
        return ViewPosition(
            self.current,
            self.fit,
            self.zoom,
            self.spread,
            (GAP - r.left()) / self.zoom,
            (GAP - r.top()) / self.zoom,
        )

    def restore_position(self, place):
        self.stop_motion()
        index = min(place.page, len(self.dims) - 1)
        relayout = (
            self.fit != place.fit
            or self.spread != place.spread
            or (not place.fit and self.zoom != place.zoom)
            or (index != self.current and place.fit)
        )
        self.current = index
        self.fit, self.spread = place.fit, place.spread
        if not self.fit:
            self.zoom = place.zoom
        if self._measure_target(index) or relayout:
            self._layout()
        self._reflowing = True
        r = self._box(index)
        self.hbar.setValue(round(r.left() + place.x * self.zoom - GAP))
        self.vbar.setValue(round(r.top() + place.y * self.zoom - GAP))
        self._reflowing = False
        self.location.emit()
        self.viewport().update()
        self.moved.emit()

    def retrace(self, forward=False):
        source, dest = (self.forward, self.back) if forward else (self.back, self.forward)
        if source:
            dest.append(self.position())
            self.cancel_selection()
            self.restore_position(source.pop())

    def jump(self, index, rect=None, *, remember=True):
        self.stop_motion()
        before = self.position() if remember else None
        self.current = i = max(0, min(index, len(self.dims) - 1))
        if self._measure_target(i) or self.fit:
            self._layout()
        self._reflowing = True
        page = self._box(i - 1 if self.fit and self.spread and i % 2 else i)
        self.vbar.setValue(round(page.top() - GAP))
        if self.hbar.maximum():
            self.hbar.setValue(round(page.left() - GAP))
        if rect is not None:
            r = self.from_rect(i, rect)
            self.vbar.setValue(int(self.vbar.value() + r.top() - self.viewport().height() * 0.28))
            if not self.viewport().rect().contains(r.center().toPoint()):
                self.hbar.setValue(int(self.hbar.value() + r.center().x() - self.viewport().width() / 2))
        self._reflowing = False
        if remember and before != self.position():
            self.back.append(before)
            self.forward.clear()
        self.location.emit()
        self.viewport().update()
        self.moved.emit()

    def scrollContentsBy(self, dx, dy):
        if not hasattr(self, "rows"):
            return
        if not self._reflowing:
            vp = QRectF(self.viewport().rect())
            i = max(
                self.visible_pages(),
                key=lambda n: (
                    self.page_rect(n).intersected(vp).height() * self.page_rect(n).intersected(vp).width()
                ),
                default=self.current,
            )
            if i != self.current:
                self.current = i
                self.location.emit()
            self.moved.emit()
            if self.selection_bar and not self.selection_bar.isHidden():
                self.selection_bar.reposition()
        self.viewport().update()

    def _width_anchor(self):
        i = self.current // 2 * 2 if self.spread else self.current
        offset = (GAP - self.page_rect(i).top()) / self.zoom
        return i, QPointF(0, offset), QPointF(GAP, GAP)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "rows") and not self._reflowing:
            anchor = self._width_anchor() if self.fit else self.anchor(QPointF(0, 0))
            self._layout(anchor)

    def _raster(self, key):
        if key in self._tiles:
            self._tiles.move_to_end(key)
            return self._tiles[key]
        i, z, x, y, night = key
        clip = fitz.Rect(x / z, y / z, (x + TILE) / z, (y + TILE) / z)
        # A centered row can show neighbours both above and below. Keep these
        # three rows across zoom steps instead of reinterpreting every page.
        if self._display_page != i:
            if i in self._displays:
                self._displays.move_to_end(i)
            else:
                self._displays[i] = self.doc.pdf[i].get_displaylist(annots=True)
                while len(self._displays) > (6 if self.spread else 3):
                    self._displays.popitem(last=False)
            self._display_page = i
        pix = self._displays[i].get_pixmap(matrix=fitz.Matrix(z, z), clip=clip, alpha=False)
        image = QImage(pix.samples_mv, pix.width, pix.height, pix.stride, QImage.Format_RGB888).copy()
        if night:
            image.invertPixels()
        self._tiles[key] = image, pix.x, pix.y
        self._cache_bytes += image.sizeInBytes()
        while self._cache_bytes > 74 * 1024**2 and len(self._tiles) > 1:
            self._cache_bytes -= self._tiles.popitem(last=False)[1][0].sizeInBytes()
        return image, pix.x, pix.y

    def paintEvent(self, event):
        p = QPainter(self.viewport())
        p.setClipRegion(event.region())
        p.fillRect(event.rect(), QColor("#272b32" if self.night else "#e6e9ee"))
        start = time.monotonic()
        pending = False
        rendered_any = False
        created = False
        try:
            # Spend the first paint budget on the row being read, even when
            # rendering a sliver of the preceding scan would consume it all.
            cols = 2 if self.spread else 1
            row = self.current // cols
            for i in sorted(self.visible_pages(), key=lambda n: abs(n // cols - row)):
                page = self.page_rect(i)
                vp = page.intersected(QRectF(event.rect()))
                if vp.isEmpty():
                    continue
                p.fillRect(page.translated(0, 2).adjusted(-1, -1, 1, 1), QColor(0, 0, 0, 24))
                p.fillRect(page, QColor("#040404" if self.night else "#ffffff"))
                p.save()
                try:
                    p.setClipRect(page, Qt.IntersectClip)
                    ratio = self.devicePixelRatioF()
                    z = round(self.zoom * ratio, 6)
                    ox = max(0, math.floor((vp.left() - page.left()) * ratio / TILE))
                    oy = max(0, math.floor((vp.top() - page.top()) * ratio / TILE))
                    for iy in range(oy, math.ceil((vp.bottom() - page.top()) * ratio / TILE)):
                        for ix in range(ox, math.ceil((vp.right() - page.left()) * ratio / TILE)):
                            key = (i, z, ix * TILE, iy * TILE, self.night)
                            if key not in self._tiles:
                                if created and time.monotonic() - start > 0.018:
                                    pending = True
                                    continue
                                created = True
                            img, x, y = self._raster(key)
                            p.drawImage(
                                QRectF(
                                    page.x() + x / ratio,
                                    page.y() + y / ratio,
                                    img.width() / ratio,
                                    img.height() / ratio,
                                ),
                                img,
                            )
                            rendered_any = True
                    for hit in self.search_marks.get(i, ()):
                        c = (
                            QColor(255, 128, 16, 148)
                            if self.search_focus == (i, hit)
                            else QColor(255, 220, 16, 107)
                        )
                        p.fillRect(self.from_rect(i, hit), c)
                    self.draw_overlay(p, i)
                except Exception as exc:
                    p.setPen(QColor("#ba4827"))
                    p.drawText(vp, Qt.TextWordWrap, f"此页显示失败  {exc}")
                finally:
                    p.restore()
        finally:
            p.end()
        if pending:
            self._repaint.start()
        elif rendered_any and not self._painted:
            self._painted = True
            self.rendered.emit()

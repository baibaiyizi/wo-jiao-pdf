"""Lasso selection in displayed page points, independent of zoom and rotation."""

from dataclasses import dataclass

import pymupdf as fitz
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPainterPathStroker, QPen, QPolygonF, QTransform

from document import InkStyle, editable_ink


@dataclass
class Stroke:
    xref: int
    paths: list[QPolygonF]
    style: InkStyle

    def intersects(self, area):
        # Test the actual open lines. Closing a stroke into a polygon would
        # select a large loop when the user only encircles its empty middle.
        path = QPainterPath()
        for points in self.paths:
            path.addPolygon(points)
        stroker = QPainterPathStroker()
        stroker.setWidth(max(0.5, self.style.width))
        stroker.setCapStyle(Qt.RoundCap)
        return area.intersects(stroker.createStroke(path))


def select_ink(page, preview, origin, zoom):
    shape = QPainterPath()
    polygon = QPolygonF([(p - origin) / zoom for p in preview])
    tap = polygon.boundingRect().width() + polygon.boundingRect().height() < 5 / zoom
    if tap:
        shape.addEllipse(polygon[0], 5 / zoom, 5 / zoom)
    else:
        shape.addPolygon(polygon)
        shape.closeSubpath()
    items = []
    bounds = QRectF()
    rotation = page.rotation_matrix
    matrix = QTransform(*rotation)
    area = shape.boundingRect()
    clip = fitz.Rect(area.left(), area.top(), area.right(), area.bottom()) * page.derotation_matrix
    for a in editable_ink(page, clip):
        r = a.bounds * rotation
        if not area.intersects(QRectF(r.x0, r.y0, r.width, r.height)):
            continue
        paths = [matrix.map(QPolygonF([QPointF(*pt) for pt in line])) for line in a.vertices]
        item = Stroke(a.xref, paths, InkStyle.read(page, a))
        if not item.intersects(shape):
            continue
        if tap:
            items.clear()
            bounds = QRectF()
        items.append(item)
        pad = max(0.5, item.style.width / 2)
        for path in paths:
            bounds |= path.boundingRect().adjusted(-pad, -pad, pad, pad)
    return InkGroup(page.number, items, bounds) if items else None


@dataclass
class InkGroup:
    index: int
    items: list[Stroke]
    bounds: QRectF

    def screen_rect(self, view):
        origin = view.page_rect(self.index).topLeft()
        return QRectF(origin + self.bounds.topLeft() * view.zoom, self.bounds.size() * view.zoom)

    def offset(self, page, delta):
        box = self.bounds
        return QPointF(
            max(-box.left(), min(delta.x(), page.rect.width - box.right())),
            max(-box.top(), min(delta.y(), page.rect.height - box.bottom())),
        )

    def move(self, doc, delta):
        matrix = QTransform(*doc.pdf[self.index].derotation_matrix)
        shift = matrix.map(delta) - matrix.map(QPointF())
        moved = []
        with doc.change("移动笔迹", fitz.PDF_PERM_ANNOTATE):
            for item in self.items:
                doc.move_annot(self.index, item.xref, shift.x(), shift.y())
                moved.append(Stroke(item.xref, [p.translated(delta) for p in item.paths], item.style))
        return InkGroup(self.index, moved, self.bounds.translated(delta))

    def paste(self, doc, index, center):
        if not doc.allowed(fitz.PDF_PERM_COPY):
            raise PermissionError("文档权限不允许复制")
        page = doc.pdf[index]
        if self.bounds.width() > page.rect.width or self.bounds.height() > page.rect.height:
            raise ValueError("目标页面太小，无法容纳所选笔迹。")
        delta = self.offset(page, center - self.bounds.center())
        matrix = QTransform(*page.derotation_matrix)
        copies = []
        with doc.change("粘贴笔迹", fitz.PDF_PERM_ANNOTATE, _page=index):
            for item in self.items:
                paths = [p.translated(delta) for p in item.paths]
                points = [[(p.x(), p.y()) for p in matrix.map(line)] for line in paths]
                ref = item.style.add(page, points)
                copies.append(Stroke(ref, paths, item.style))
        return InkGroup(index, copies, self.bounds.translated(delta))

    def delete(self, doc):
        with doc.change("删除笔迹", fitz.PDF_PERM_ANNOTATE, _page=self.index):
            for item in self.items:
                doc.remove_annot(self.index, item.xref)

    def draw(self, painter, view, delta):
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        origin = view.page_rect(self.index).topLeft() + delta * view.zoom
        painter.translate(origin)
        painter.scale(view.zoom, view.zoom)
        for item in self.items:
            painter.setPen(
                QPen(
                    QColor(29, 124, 248, 100),
                    item.style.width + 3 / view.zoom,
                    Qt.SolidLine,
                    Qt.RoundCap,
                    Qt.RoundJoin,
                )
            )
            for line in item.paths:
                painter.drawPolyline(line)
        painter.restore()
        box = self.screen_rect(view).translated(delta * view.zoom).adjusted(-5, -5, 5, 5)
        painter.setPen(QPen(QColor("#1874db"), 1.5, Qt.DashLine))
        painter.setBrush(QColor(42, 125, 238, 18))
        painter.drawRoundedRect(box, 4, 4)
        text = f"{len(self.items)} 笔"
        label = QRectF(box.left(), box.top() - 25, painter.fontMetrics().horizontalAdvance(text) + 16, 23)
        if label.top() < max(0, view.page_rect(self.index).top()):
            label.moveTop(box.bottom() + 2)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#1874db"))
        painter.drawRoundedRect(label, 5, 5)
        painter.setPen(Qt.white)
        painter.drawText(label, Qt.AlignCenter, text)

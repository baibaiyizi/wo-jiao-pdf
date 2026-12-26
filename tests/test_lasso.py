import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf as fitz
import pytest
from PySide6.QtCore import QEvent, QPointF, Qt, QTimer
from PySide6.QtGui import QInputDevice, QPointingDevice, QTabletEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from document import Document
from reader import PdfView


@pytest.fixture
def view(qtbot):
    doc = Document()
    doc.pdf.new_page()
    v = PdfView(doc)
    qtbot.addWidget(v)
    v.resize(800, 620)
    v.show()
    QApplication.processEvents()
    v.set_tool("lasso")
    yield v
    v.hide()
    v.cleanup()


def draw(v, points, pen=False):
    vp = v.viewport()
    device = QPointingDevice(
        "test pen",
        862,
        QInputDevice.DeviceType.Stylus,
        QPointingDevice.PointerType.Pen,
        QInputDevice.Capability.Position,
        1,
        2,
    )
    for n, (x, y) in enumerate(points):
        pos = v.page_rect(0).topLeft() + QPointF(x, y) * v.zoom
        if pen:
            last = n == len(points) - 1
            kind = QEvent.TabletPress if not n else QEvent.TabletRelease if last else QEvent.TabletMove
            event = QTabletEvent(
                kind,
                device,
                pos,
                vp.mapToGlobal(pos),
                0.45,
                0,
                0,
                0,
                0,
                0,
                Qt.NoModifier,
                Qt.NoButton if kind == QEvent.TabletMove else Qt.LeftButton,
                Qt.NoButton if last else Qt.LeftButton,
            )
            assert QApplication.sendEvent(vp, event)
        elif not n:
            QTest.mousePress(vp, Qt.LeftButton, pos=pos.toPoint())
        elif n == len(points) - 1:
            QTest.mouseRelease(vp, Qt.LeftButton, pos=pos.toPoint())
        else:
            QTest.mouseMove(vp, pos.toPoint())
        QApplication.processEvents()


def prepare(v, angle=0):
    doc = v.doc
    doc.pdf[0].set_rotation(angle)
    doc.pdf[1].set_rotation((angle + 90) % 360)
    matrix = doc.pdf[0].derotation_matrix

    def coords(*points):
        return [tuple(fitz.Point(p) * matrix) for p in points]

    first = doc.annotate(
        0, "ink", coords((60, 70), (110, 90), (170, 70)), (0.8, 0.3, 0.2), 5, 0.65, pressures=[0.2, 0.4, 1]
    )
    second = doc.annotate(0, "ink", coords((70, 118), (130, 118)), (0.2, 0.3, 0.8), 3)
    # The third stroke is inside the bounding rectangle but outside the freeform loop.
    doc.annotate(0, "ink", coords((155, 158), (175, 158)), (0.1, 0.2, 0.3), 2)
    doc.annotate(0, "rect", coords((90, 50), (180, 100)), (0.1, 0.2, 0.3), 2)
    v.reload()
    QApplication.processEvents()
    return first, second


def circle(v, pen=False):
    draw(v, [(35, 50), (190, 50), (192, 100), (100, 170), (35, 145), (35, 50)], pen)


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
@pytest.mark.parametrize("pen", [False, True])
def test_lasso_group_move_copy_across_rotation(view, angle, pen, tmp_path):
    v = view
    doc = v.doc
    refs = prepare(v, angle)
    circle(v, pen)
    assert tuple(s.xref for s in v.ink_selection.items) == refs
    original = v.ink_selection.bounds.center()
    v.copy_selection()
    draw(v, [(80, 82), (120, 120), (140, 157)], pen)
    shifted = v.ink_selection.bounds.center() - original
    assert (shifted.x(), shifted.y()) == pytest.approx((60, 75), abs=1.5)
    assert v.ink_clipboard.bounds.center() == original

    def positions():
        p = doc.pdf[0]
        return [tuple(fitz.Point(p.load_annot(x).vertices[0][0]) * p.rotation_matrix) for x in refs]

    assert positions()[0] == pytest.approx((120, 145), abs=1.5)
    assert positions()[1] == pytest.approx((130, 193), abs=1.5)
    assert doc.undo() and positions() == [(60, 70), (70, 118)]
    assert doc.redo()
    v.reload(1)
    v.paste_selection()
    assert v.ink_selection.index == 1
    assert len(doc.pdf.page_annot_xrefs(1)) == 2
    v.delete_selection()
    assert not doc.pdf.page_annot_xrefs(1)
    assert doc.undo() and len(doc.pdf.page_annot_xrefs(1)) == 2
    assert doc.undo() and not doc.pdf.page_annot_xrefs(1)
    assert doc.redo() and len(doc.pdf.page_annot_xrefs(1)) == 2
    path = tmp_path / "套索.pdf"
    doc.save(path)
    with fitz.open(path) as pdf:
        p = pdf[1]
        a, b = p.annots()
        assert a.colors["stroke"] == pytest.approx([0.8, 0.3, 0.2])
        assert a.opacity == pytest.approx(0.65)
        assert b.colors["stroke"] == pytest.approx([0.2, 0.3, 0.8])
        assert a.border["width"] == 5 and b.border["width"] == 3
        assert b"6.250 w" in a._getAP()
        start, _, end = [fitz.Point(x) * p.rotation_matrix for x in a.vertices[0]]
        assert tuple(end - start) == pytest.approx((110, 0), abs=0.01)
        assert tuple(fitz.Point(b.vertices[0][0]) * p.rotation_matrix - start) == pytest.approx(
            (10, 48), abs=0.01
        )
        assert p.get_pixmap().pixel(round(start.x), round(start.y)) != (255, 255, 255)


def test_lasso_context_copy_and_paste(view):
    prepare(view)
    circle(view)
    v = view

    def choose(prefix):
        menu = QApplication.activePopupWidget()
        menu.close()
        next(a for a in menu.actions() if a.text().startswith(prefix)).trigger()

    QTimer.singleShot(0, lambda: choose("复制所选"))
    v.context(v.ink_selection.screen_rect(v).center())
    assert v.ink_clipboard
    v.jump(1)
    pos = QPointF(300, 240)
    QTimer.singleShot(0, lambda: choose("在此粘贴"))
    v.context(pos)
    assert v.ink_selection.index == 1
    assert (v.ink_selection.screen_rect(v).center() - pos).manhattanLength() < 0.1


def test_lasso_permissions_and_cancel(view, monkeypatch):
    refs = prepare(view)
    page = view.doc.pdf[0]
    a = page.load_annot(refs[0])
    a.set_flags(a.flags | fitz.PDF_ANNOT_IS_LOCKED)
    circle(view)
    assert [s.xref for s in view.ink_selection.items] == [refs[1]]
    monkeypatch.setattr(view.doc, "allowed", lambda p: False)
    view.copy_selection()
    assert not view.ink_clipboard
    view.delete_selection()
    assert len(view.doc.pdf.page_annot_xrefs(0)) == 4
    view.cancel_selection()
    assert not view.ink_selection

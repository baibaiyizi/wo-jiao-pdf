"""Send Qt tablet/touch events through the actual reader viewport, offscreen."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf as fitz
import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, QSettings, Qt, QTimer
from PySide6.QtGui import QColor, QInputDevice, QPointingDevice, QTabletEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDoubleSpinBox, QPushButton

import panels
from document import Document
from reader import PdfView


@pytest.fixture
def view(qtbot, tmp_path, monkeypatch):
    prefs = QSettings(str(tmp_path / "test-gestures.ini"), QSettings.IniFormat)
    monkeypatch.setattr(panels, "QSettings", lambda: prefs)
    d = Document()
    d.pdf.new_page()
    v = PdfView(d)
    qtbot.addWidget(v)
    v.resize(760, 520)
    v.show()
    QApplication.processEvents()
    messages = []
    v.message.connect(messages.append)
    yield v
    v.hide()
    v.cleanup()
    assert not messages, messages


@pytest.fixture
def finger(view):
    device = QTest.createTouchDevice(QInputDevice.DeviceType.TouchScreen)
    vp = view.viewport()

    def send(*events):
        seq = QTest.touchEvent(vp, device, False)
        for action, finger_id, x, y in events:
            getattr(seq, action)(finger_id, QPoint(x, y), vp)
        seq.commit()
        QApplication.processEvents()

    return send


@pytest.fixture
def tablet(view):
    cap = QInputDevice.Capability.Position | QInputDevice.Capability.Pressure
    pen, eraser = [
        QPointingDevice("Inkstone test", 900 + i, QInputDevice.DeviceType.Stylus, kind, cap, 1, 2)
        for i, kind in enumerate((QPointingDevice.PointerType.Pen, QPointingDevice.PointerType.Eraser))
    ]

    def send(event_type, xy, pressure=0.5, *, tail=False):
        pos = QPointF(*xy)
        vp = view.viewport()
        event = QTabletEvent(
            event_type,
            eraser if tail else pen,
            pos,
            vp.mapToGlobal(pos),
            pressure,
            0,
            0,
            0,
            0,
            0,
            Qt.NoModifier,
            Qt.NoButton if event_type == QEvent.TabletMove else Qt.LeftButton,
            Qt.NoButton if event_type == QEvent.TabletRelease else Qt.LeftButton,
        )
        assert QApplication.sendEvent(vp, event)
        assert event.isAccepted()
        QApplication.processEvents()

    return send


def _write(tablet, y=180):
    tablet(QEvent.TabletPress, (90, y), 0.1)
    tablet(QEvent.TabletMove, (180, y), 0.25)
    tablet(QEvent.TabletMove, (270, y), 1)
    tablet(QEvent.TabletRelease, (320, y), 0)


def _count(view):
    return len(view.doc.pdf.page_annot_xrefs(0))


def test_default_scroll_finger_writing_and_back(view, finger):
    assert not view.finger_ink and view.tool_name == "ink"
    finger(("press", 0, 200, 360))
    finger(("move", 0, 200, 220))
    finger(("release", 0, 200, 220))
    assert view.vbar.value() >= 140 and not _count(view)
    view.stop_motion()
    view.finger_ink = True
    before = view.vbar.value()
    pt = view.to_pdf(0, QPointF(250, 160))
    finger(("press", 0, 180, 160))
    finger(("move", 0, 250, 160))
    finger(("release", 0, 360, 160))
    assert view.vbar.value() == before
    assert _count(view) == 1 and view.doc.hit(0, pt)
    view.finger_ink = False
    finger(("press", 0, 220, 380))
    finger(("move", 0, 220, 270))
    finger(("release", 0, 220, 270))
    assert _count(view) == 1 and view.vbar.value() > before


def test_editing_tap_opens_text_but_swipe_and_pinch_only_navigate(view, finger):
    view.finger_ink = False
    view.set_tool("edit_text")
    requests = []
    view.request.connect(lambda *args: requests.append(args))
    finger(("press", 0, 200, 240))
    finger(("release", 0, 202, 242))
    assert len(requests) == 1 and requests[0][:2] == ("edit_text", 0)
    assert requests[0][2].is_empty
    finger(("press", 0, 200, 340))
    finger(("move", 0, 200, 220))
    finger(("release", 0, 200, 220))
    assert view.vbar.value() > 0
    view.stop_motion()
    zoom = view.zoom
    finger(("press", 0, 260, 300), ("press", 1, 440, 300))
    finger(("move", 0, 170, 300), ("move", 1, 530, 300))
    finger(("release", 0, 170, 300), ("release", 1, 530, 300))
    assert view.zoom > zoom and len(requests) == 1 and not _count(view)


@pytest.mark.parametrize("finger_ink", [False, True])
def test_pinch_zoom_anchors_document_and_pans_without_ink(view, finger, finger_ink):
    view.finger_ink = finger_ink
    old_zoom = view.zoom
    original = view.to_pdf(0, QPointF(350, 300))
    finger(("press", 0, 260, 300), ("press", 1, 440, 300))
    finger(("move", 0, 170, 300), ("move", 1, 530, 300))
    assert view.zoom == pytest.approx(old_zoom * 2)
    assert tuple(view.to_pdf(0, QPointF(350, 300))) == pytest.approx(tuple(original), abs=0.5)
    finger(("move", 0, 130, 230), ("move", 1, 490, 230))
    assert tuple(view.to_pdf(0, QPointF(310, 230))) == pytest.approx(tuple(original), abs=0.5)
    # Lifting the fingers one at a time must not start a new stroke.
    finger(("move", 0, 130, 230), ("release", 1, 490, 230))
    finger(("move", 0, 130, 190))
    finger(("move", 0, 130, 120))
    finger(("release", 0, 130, 120))
    assert not _count(view)


@pytest.mark.parametrize("palm_first", [False, True])
@pytest.mark.parametrize("finger_ink", [False, True])
def test_touch_contact_overlapping_pen_cannot_pan_or_leave_ink(
    view, tablet, finger, qtbot, palm_first, finger_ink
):
    view.finger_ink = finger_ink
    if palm_first:
        finger(("press", 0, 460, 380))
    tablet(QEvent.TabletPress, (90, 160))
    if not palm_first:
        finger(("press", 0, 460, 380))
    finger(("move", 0, 460, 320))
    tablet(QEvent.TabletMove, (300, 160))
    tablet(QEvent.TabletRelease, (360, 160))
    qtbot.wait(100)
    # The palm was already down when the pen lifted. Its continuing motion
    # must not be reinterpreted as a fresh swipe or a new finger stroke.
    finger(("move", 0, 460, 300))
    finger(("move", 0, 460, 220))
    finger(("release", 0, 460, 220))
    assert _count(view) == 1 and view.vbar.value() == 0
    assert view.doc.hit(0, view.to_pdf(0, QPointF(220, 160)))
    # A genuinely new gesture is accepted normally.
    finger(("press", 0, 460, 380))
    finger(("move", 0, 460, 280))
    finger(("release", 0, 460, 280))
    if finger_ink:
        assert _count(view) == 2
    else:
        assert view.vbar.value() >= 100


def test_pressure_appearance_and_pen_color_dialog(view, tablet):
    def choose_color():
        dlg = QApplication.activeModalWidget()
        try:
            choice = next(b for b in dlg.findChildren(QPushButton) if b.accessibleName() == "#d73e32")
            choice.click()
            dlg.findChild(QDoubleSpinBox).setValue(10)
            dlg.accept()
        except BaseException:
            dlg.reject()
            raise

    QTimer.singleShot(0, choose_color)
    assert panels.pen_settings(view, view)
    view.set_tool("ink", *panels.pen_values("ink"))
    assert view.color == "#d73e32"
    _write(tablet)
    view.set_tool("ink", "#188660", 3)
    _write(tablet, y=240)
    p = view.doc.pdf[0]
    a, b = p.annots()
    assert a.colors["stroke"] == pytest.approx(QColor("#d73e32").getRgbF()[:3])
    assert b.colors["stroke"] == pytest.approx(QColor("#188660").getRgbF()[:3])
    assert b.border["width"] == 3
    # Measure painted ink on the rendered PDF, not only the stored settings.
    pix = p.get_pixmap()

    def thickness(x):
        pt = view.to_pdf(0, QPointF(x, 180))
        return sum(
            pix.pixel(round(pt.x), y) != (255, 255, 255) for y in range(round(pt.y) - 12, round(pt.y) + 12)
        )

    assert thickness(225) > thickness(135) > 0


@pytest.mark.parametrize("partial", [False, True])
def test_pen_tail_eraser_keeps_active_pen_and_undo_history(view, tablet, partial):
    view.partial_erase = partial
    _write(tablet)
    middle = view.to_pdf(0, QPointF(195, 180))
    left = view.to_pdf(0, QPointF(120, 180))
    tablet(QEvent.TabletPress, (195, 140), tail=True)
    tablet(QEvent.TabletMove, (195, 180), tail=True)
    tablet(QEvent.TabletRelease, (195, 220), tail=True)
    assert view.tool_name == "ink" and not view.doc.hit(0, middle, radius=1)
    assert bool(view.doc.hit(0, left)) == partial
    assert view.doc.undo() and view.doc.hit(0, middle)
    assert view.doc.redo() and not view.doc.hit(0, middle, radius=1)


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_zoom_rotate_write_save_reopen(view, tablet, tmp_path, rotation):
    with view.doc.change("旋转"):
        view.doc.pdf[0].set_rotation(rotation)
    view.reload()
    view.set_zoom(1.7, QPointF(300, 170))
    QApplication.processEvents()
    start = view.to_pdf(0, QPointF(90, 180))
    end = view.to_pdf(0, QPointF(320, 180))
    _write(tablet)
    assert _count(view) == 1
    assert view.doc.undo() and not _count(view)
    assert view.doc.redo() and _count(view) == 1
    path = tmp_path / f"rotated-{rotation}.pdf"
    view.doc.save(path)
    with fitz.open(path) as pdf:
        p = pdf[0]
        a = next(p.annots())
        assert a.vertices[0][0] == pytest.approx(tuple(start), abs=0.01)
        assert a.vertices[0][-1] == pytest.approx(tuple(end), abs=0.01)
        mid = view.to_pdf(0, QPointF(210, 180)) * p.rotation_matrix
        assert p.get_pixmap().pixel(int(mid.x), int(mid.y)) != (255, 255, 255)

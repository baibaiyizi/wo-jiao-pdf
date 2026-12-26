"""Contact changes on a disposable PDF, through Qt's viewport event path."""

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QInputDevice, QPointingDevice, QTabletEvent
from PySide6.QtWidgets import QApplication
from test_dial import _tablet, pen as pen, win as win
from test_gestures import finger as finger, tablet as tablet, view as view


def hover(view, x=640, y=340):
    pen = QPointingDevice(
        "hover", 904, QInputDevice.DeviceType.Stylus, QPointingDevice.PointerType.Pen,
        QInputDevice.Capability.Position | QInputDevice.Capability.Pressure, 1, 2,
    )
    pos = QPointF(x, y)
    event = QTabletEvent(
        QEvent.TabletMove, pen, pos, view.viewport().mapToGlobal(pos),
        0, 0, 0, 0, 0, 0, Qt.NoModifier, Qt.NoButton, Qt.NoButton,
    )
    QApplication.sendEvent(view.viewport(), event)


@pytest.mark.parametrize("ink", [True, False])
def test_hover_does_not_interrupt_a_finger(view, finger, ink):
    view.finger_ink = ink
    finger(("press", 0, 190, 320))
    finger(("move", 0, 190, 280))
    hover(view)
    finger(("move", 0, 190, 180))
    finger(("release", 0, 190, 180))
    assert view.drag is None
    if ink:
        assert view.doc.hit(0, view.to_pdf(0, QPointF(190, 185)))
        assert view.vbar.value() == 0
    else:
        assert view.vbar.value() >= 140 and not view.doc.can_undo


def test_hover_still_rejects_a_new_palm_contact(view, finger):
    view.finger_ink = True
    hover(view)
    finger(("press", 0, 200, 190))
    finger(("move", 0, 260, 220))
    finger(("release", 0, 260, 220))
    assert view.drag is None and not view.doc.can_undo


def test_switching_to_select_preserves_finger_ink_without_extending_it(view, finger):
    view.finger_ink = True
    finger(("press", 0, 100, 160))
    finger(("move", 0, 200, 160))
    view.set_tool("select")
    finger(("move", 0, 320, 160))
    finger(("release", 0, 320, 160))
    assert view.doc.hit(0, view.to_pdf(0, QPointF(170, 160)))
    assert not view.doc.hit(0, view.to_pdf(0, QPointF(300, 160)))
    assert view.tool_name == "select" and not view.drag and not view.selection


def test_same_frame_contact_replacement_does_not_join_strokes(view, finger):
    view.finger_ink = True
    finger(("press", 0, 100, 160))
    finger(("move", 0, 180, 160))
    finger(("release", 0, 200, 160), ("press", 1, 420, 260))
    finger(("move", 1, 500, 260))
    finger(("release", 1, 500, 260))
    page = view.doc.pdf[0]
    assert len(list(page.annots())) == 2
    assert view.doc.hit(0, view.to_pdf(0, QPointF(199, 160)))
    assert not view.doc.hit(0, view.to_pdf(0, QPointF(310, 210)))
    assert view.doc.undo()
    assert len(view.doc.pdf.page_annot_xrefs(0)) == 1


def test_same_frame_contact_replacement_does_not_jump_page(view, finger):
    finger(("press", 0, 220, 320))
    finger(("move", 0, 220, 280))
    before = view.vbar.value()
    assert before == 40
    finger(("release", 0, 220, 280), ("press", 1, 220, 180))
    assert view.vbar.value() == before
    finger(("move", 1, 220, 140))
    finger(("release", 1, 220, 140))
    assert view.vbar.value() >= before + 40 and not view.doc.can_undo


def test_replacing_a_pinch_contact_rebases_the_zoom(view, finger):
    view.finger_ink = True
    before = view.zoom
    finger(("press", 0, 260, 300), ("press", 1, 440, 300))
    finger(("move", 0, 260, 300), ("move", 1, 440, 300), ("press", 2, 474, 300))
    finger(("release", 0, 260, 300), ("move", 1, 440, 300), ("move", 2, 474, 300))
    assert view.zoom == pytest.approx(before)
    finger(("move", 1, 423, 300), ("move", 2, 491, 300))
    assert view.zoom == pytest.approx(2 * before)
    finger(("release", 1, 423, 300), ("release", 2, 491, 300))
    assert not view.doc.can_undo


@pytest.mark.parametrize("interrupt", ["hover", "hide", "deactivate", "select", "next_press"])
def test_missing_pen_release_retains_only_contacted_ink(view, tablet, interrupt):
    tablet(QEvent.TabletPress, (120, 180))
    tablet(QEvent.TabletMove, (220, 180))
    if interrupt == "hover":
        hover(view)
    elif interrupt == "hide":
        view.hide()
        view.show()
    elif interrupt == "deactivate":
        QApplication.sendEvent(view, QEvent(QEvent.WindowDeactivate))
    elif interrupt == "select":
        view.set_tool("select")
    else:
        tablet(QEvent.TabletPress, (120, 280))
        tablet(QEvent.TabletRelease, (220, 280))
    assert not view._pen_down and view.drag is None
    assert view.doc.hit(0, view.to_pdf(0, QPointF(160, 180)))
    assert not view.doc.hit(0, view.to_pdf(0, QPointF(430, 260)))
    assert len(view.doc.pdf.page_annot_xrefs(0)) == (2 if interrupt == "next_press" else 1)


def test_interrupted_eraser_does_not_remove_ink(view, tablet):
    tablet(QEvent.TabletPress, (120, 180))
    tablet(QEvent.TabletRelease, (220, 180))
    tablet(QEvent.TabletPress, (170, 140), tail=True)
    tablet(QEvent.TabletMove, (170, 220), tail=True)
    hover(view)
    assert not view._pen_down and view.drag is None and view.tool_name == "ink"
    assert view.doc.hit(0, view.to_pdf(0, QPointF(170, 180)))


def test_deactivated_pan_releases_grab_cursor(view, tablet):
    view.set_tool("pan")
    tablet(QEvent.TabletPress, (200, 280))
    tablet(QEvent.TabletMove, (200, 220))
    QApplication.sendEvent(view, QEvent(QEvent.WindowDeactivate))
    assert view.viewport().cursor().shape() == Qt.OpenHandCursor


@pytest.mark.parametrize("interrupt", ["hover", "select", "deactivate"])
def test_palette_returns_after_interrupted_pen(win, qtbot, interrupt):
    v = win.view
    wheel = v.wheel
    end = wheel.center.mapTo(v, wheel.center.rect().center()) - v.viewport().pos()
    _tablet(v.viewport(), QEvent.TabletPress, QPointF(end.x() - 110, end.y()))
    _tablet(v.viewport(), QEvent.TabletMove, end)
    assert wheel.writing
    if interrupt == "hover":
        hover(v)
    elif interrupt == "select":
        win.pick("select", False)
    else:
        QApplication.sendEvent(v, QEvent(QEvent.WindowDeactivate))
    qtbot.waitUntil(lambda: not wheel.writing, timeout=700)
    assert wheel.isVisible() and not v._pen_down


def test_high_rate_pen_samples_preserve_rotation_without_page_reloads(view, tablet, monkeypatch):
    view.doc.pdf[0].set_rotation(90)
    view.reload()
    view.viewport().setUpdatesEnabled(False)
    points = [(100 + k, 160 + k % 8) for k in range(256)]
    page_type = type(view.doc.pdf)
    load_page = page_type.load_page
    loads = []

    def trace_load(pdf, index):
        loads.append(index)
        return load_page(pdf, index)

    tablet(QEvent.TabletPress, (90, 160))
    with monkeypatch.context() as patch:
        patch.setattr(page_type, "load_page", trace_load)
        for n, pos in enumerate(points):
            tablet(QEvent.TabletMove, pos, 0.1 + n / 320)
    tablet(QEvent.TabletRelease, points[-1], 0)
    view.viewport().setUpdatesEnabled(True)
    page = view.doc.pdf[0]
    stroke = next(page.annots()).vertices[0]
    assert len(stroke) == len(points) + 1
    for i in (0, 127, 255):
        expected = view.to_pdf(0, QPointF(*points[i]))
        assert stroke[i + 1] == pytest.approx(tuple(expected), abs=0.01)
    assert not loads

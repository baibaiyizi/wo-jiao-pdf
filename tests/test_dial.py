"""Exercise the floating tools using disposable preferences and a new blank PDF."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, QSettings, Qt, QTimer
from PySide6.QtGui import QInputDevice, QMouseEvent, QPointingDevice, QTabletEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import dial
import panels
import window
from favorite_pen import _FavoriteDialog
from recovery import Recovery


@pytest.fixture
def win(qtbot, monkeypatch, tmp_path):
    prefs = QSettings(str(tmp_path / "wheel.ini"), QSettings.IniFormat)
    prefs.setValue("drafts", False)
    for module in (dial, panels, window):
        monkeypatch.setattr(module, "QSettings", lambda: prefs)
    monkeypatch.setattr(window, "Recovery", lambda **kw: Recovery(tmp_path / "drafts", **kw))
    main = window.Window()
    main.confirm_close = lambda i: True
    main.resize(820, 560)
    main.show()
    main.new_file()
    qtbot.waitUntil(lambda: main.view.wheel.isVisible())
    QApplication.processEvents()
    yield main
    main.close()
    main.deleteLater()
    QApplication.processEvents()


def _tablet(widget, kind, pos):
    pen = _tablet.device
    pos = QPointF(pos)
    event = QTabletEvent(
        kind,
        pen,
        pos,
        widget.mapToGlobal(pos),
        0.8,
        0,
        0,
        0,
        0,
        0,
        Qt.NoModifier,
        Qt.NoButton if kind == QEvent.TabletMove else Qt.LeftButton,
        Qt.NoButton if kind == QEvent.TabletRelease else Qt.LeftButton,
    )
    assert QApplication.sendEvent(widget, event)
    assert event.isAccepted()


@pytest.fixture(autouse=True)
def pen(qapp):
    _tablet.device = QPointingDevice(
        "test pen",
        5612,
        QInputDevice.DeviceType.Stylus,
        QPointingDevice.PointerType.Pen,
        QInputDevice.Capability.Position,
        1,
        2,
    )


@pytest.mark.parametrize("device", ["mouse", "finger", "pen"])
def test_one_tap_presets_and_eraser_never_make_marks(win, device):
    v = win.view
    v.finger_ink = True
    w = v.wheel
    touch = QTest.createTouchDevice(QInputDevice.DeviceType.TouchScreen)

    def tap(button):
        p = button.rect().center()
        if device == "pen":
            _tablet(button, QEvent.TabletPress, p)
            _tablet(button, QEvent.TabletRelease, p)
        elif device == "finger":
            QTest.touchEvent(button, touch).press(0, p, button).commit()
            QTest.touchEvent(button, touch).release(0, p, button).commit()
        else:
            QTest.mouseClick(button, Qt.LeftButton, pos=p)
        QApplication.processEvents()

    tap(w.center)
    assert w.opened and w.ring[0].isChecked()
    tap(w.pin)
    assert w.pinned and not w.opened
    for n in (1, 2, 3, 0):
        tap(w.ring[n])
        assert v.tool_name == ("ink", "ink", "marker", "eraser")[n]
        assert w.ring[n].isChecked()
        assert sum(b.isChecked() for b in w.ring) == 1
        assert all(b.isVisible() for b in w.ring[:4])
        if n < 3:
            assert dial._pen(v) == dial.preset(n)
    assert not v.doc.can_undo and not v.doc.pdf.page_annot_xrefs(0)


@pytest.mark.parametrize("left", [False, True])
def test_windows_tap_does_not_click_new_target_under_finger(win, left):
    view = win.view
    wheel = view.wheel
    if left:
        wheel.flip()
    device = QTest.createTouchDevice(QInputDevice.DeviceType.TouchScreen)

    def tap(button):
        point = button.rect().center()
        screen = button.mapToGlobal(point)
        QTest.touchEvent(button, device).press(0, point, button).commit()
        QTest.touchEvent(button, device).release(0, point, button).commit()
        QApplication.processEvents()
        # On the Windows tablet the promoted mouse click arrives after the
        # palette has changed shape. Hit-test again at the original position.
        target = view.childAt(view.mapFromGlobal(screen))
        pos = QPointF(target.mapFromGlobal(screen))
        for kind, buttons in ((QEvent.MouseButtonPress, Qt.LeftButton), (QEvent.MouseButtonRelease, Qt.NoButton)):
            event = QMouseEvent(kind, pos, QPointF(screen), Qt.LeftButton, buttons, Qt.NoModifier, device)
            QApplication.sendEvent(target, event)
        return target

    assert tap(wheel.center) is wheel.ring[6]
    assert wheel.opened and view.tool_name == "ink"
    assert tap(wheel.ring[1]) is view.viewport()
    assert not wheel.opened and dial._pen(view) == dial.preset(1)
    assert not view.doc.can_undo and not view.doc.pdf.page_annot_xrefs(0)
    QTest.mouseClick(wheel.center, Qt.LeftButton)
    assert wheel.opened
    QTest.mouseClick(wheel.ring[3], Qt.LeftButton)
    assert view.tool_name == "eraser" and not wheel.opened


@pytest.mark.parametrize("size", [(178, 194), (135, 342), (340, 140), (760, 520)])
def test_buttons_stay_inside_narrow_canvas_and_mirror(win, size):
    v = win.view
    v.setFixedSize(*size)
    QApplication.processEvents()
    w = v.wheel
    w.center.click()
    for left in (False, True):
        assert w.left == left
        assert v.viewport().rect().contains(w.geometry())
        for b in [w.center, w.pin, w.edit, *w.ring]:
            pt = b.mapTo(v, b.rect().center())
            assert b.isVisible() and b.width() >= 40
            assert v.childAt(pt) is b
        if w.round:
            assert (w.ring[1].x() > w.center.x()) == left
        w.flip()


def test_pen_near_edge_temporarily_clears_space_and_still_writes(win, qtbot):
    v = win.view
    w = v.wheel
    w.toggle_pin()
    vp = v.viewport()
    before = w.geometry()
    end = before.center()
    start = end - QPoint(220, 0)
    _tablet(vp, QEvent.TabletPress, start)
    assert w.geometry() == before
    _tablet(vp, QEvent.TabletMove, end - QPoint(55, 0))
    assert w.writing and not vp.rect().intersects(w.geometry())
    _tablet(vp, QEvent.TabletMove, end)
    _tablet(vp, QEvent.TabletRelease, end)
    assert len(v.doc.pdf.page_annot_xrefs(0)) == 1
    qtbot.waitUntil(lambda: w.geometry() == before)
    assert w.pinned and not w.writing


def test_configure_independent_marker_and_cancel(win):
    v = win.view
    w = v.wheel
    prior = panels.pen_values("marker")

    def choose():
        dlg = QApplication.activeModalWidget()
        try:
            assert isinstance(dlg, _FavoriteDialog)
            dlg.kind.setCurrentIndex(dlg.kind.findData("marker"))
            dlg.set_color("#854bc2")
            dlg.weight.setValue(17)
            dlg.opacity.setValue(45)
            dlg.accept()
        except BaseException:
            dlg.reject()
            raise

    QTimer.singleShot(0, choose)
    w.customize(0)
    expected = ("marker", "#854bc2", 17.0, 0.45)
    assert dial._pen(v) == dial.preset(0) == expected
    assert panels.pen_values("marker") == prior
    assert dial.preset(2) == dial.SLOTS[2]
    QTimer.singleShot(0, lambda: QApplication.activeModalWidget().reject())
    w.customize(0)
    assert dial.preset(0) == expected
    win.pick("pan")
    assert "手形" in w.center.accessibleName()
    w.toggle_pin()
    w.flip()
    win.new_file()
    w = win.view.wheel
    assert w.left and w.pinned
    w.ring[0].click()
    assert dial._pen(win.view) == expected


def test_drag_button_and_focus_mode(win):
    w = win.view.wheel
    old = w.geometry()
    QTest.mousePress(w.center, Qt.LeftButton)
    QTest.mouseMove(w.center, QPoint(-old.left() + 28, -90))
    QTest.mouseRelease(w.center, Qt.LeftButton)
    assert not w.opened and w.left and w.x() <= 10 and w.y() < old.top()
    win.fullscreen()
    assert w.isVisible()
    w.center.click()
    win.escape()
    assert not w.opened and win._fullscreen


def test_long_press_edits_without_switching_on_cancel(win, qtbot, monkeypatch):
    wheel = win.view.wheel
    wheel.toggle_pin()
    button = wheel.ring[1]
    before = dial._pen(win.view)
    edits = []

    def cancel(dialog):
        edits.append(dialog.values())
        return 0

    monkeypatch.setattr(_FavoriteDialog, "exec", cancel)
    button.hold.setInterval(10)
    QTest.mousePress(button, Qt.LeftButton)
    qtbot.waitUntil(lambda: bool(edits))
    QTest.mouseRelease(button, Qt.LeftButton)
    assert edits == [dial.SLOTS[1]]
    assert dial._pen(win.view) == before
    assert wheel.ring[0].isChecked() and not wheel.ring[1].isChecked()

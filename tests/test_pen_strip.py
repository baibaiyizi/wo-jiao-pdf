"""Hit-test the pinned tool strip, including tools behind its clipping area."""

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from test_dial import win as win  # noqa: PLC0414 - re-export the shared pytest fixture

import dial


def _center(button):
    return button.mapToGlobal(button.rect().center())


def _reachable(win, button):
    return win.childAt(win.mapFromGlobal(_center(button))) is button


def _tap(win, button):
    assert _reachable(win, button)
    QTest.mouseClick(button, Qt.LeftButton, pos=button.rect().center())
    QApplication.processEvents()


def _pin(win):
    wheel = win.view.wheel
    _tap(win, wheel.center)
    _tap(win, wheel.pin)
    assert wheel.pinned and not wheel.opened and wheel.clip.isVisible()
    return wheel


def _drag(win, button, delta):
    assert _reachable(win, button)
    start = _center(button)
    QTest.mousePress(button, Qt.LeftButton, pos=button.rect().center())
    # The target itself moves under the pointer during both scroll and dock.
    for i in range(1, 6):
        QTest.mouseMove(button, button.mapFromGlobal(start + delta * i / 5))
    QTest.mouseRelease(button, Qt.LeftButton, pos=button.mapFromGlobal(start + delta))
    QApplication.processEvents()


def _scroll(win, delta):
    strip = win.view.wheel
    point = strip.clip.mapTo(win, QPoint(strip.clip.width() // 2, 10))
    assert win.childAt(point) in strip.ring + strip.extra
    QTest.wheelEvent(win.windowHandle(), point, QPoint(0, delta))
    QApplication.processEvents()


def _canvas(view):
    assert not view.doc.can_undo and not view.doc.pdf.page_annot_xrefs(0)
    return view.current, view.zoom, view.hbar.value(), view.vbar.value()


def test_drag_browses_and_only_tap_selects(win):
    view = win.view
    wheel = _pin(win)
    ring = wheel.ring
    before = _canvas(view)
    controls = _center(wheel.center), _center(wheel.edit)
    assert not _reachable(win, ring[5])
    _drag(win, ring[3], QPoint(0, -140))
    assert _reachable(win, ring[5]) and not _reachable(win, ring[0])
    assert dial._pen(view) == dial.preset(0) and wheel.quick is None
    assert (_center(wheel.center), _center(wheel.edit)) == controls
    _tap(win, ring[5])
    assert view.tool_name == "rect" and ring[5].isChecked()
    _drag(win, ring[4], QPoint(0, 140))
    assert _reachable(win, ring[0]) and wheel.track.y() == 0
    assert view.tool_name == "rect" and ring[5].isChecked()
    _tap(win, ring[1])
    assert dial._pen(view) == dial.preset(1)
    assert _canvas(view) == before


@pytest.mark.parametrize("layout", ["normal", "split", "short"])
def test_wheel_reaches_every_tool_without_scrolling_document(win, layout):
    view = win.view
    if layout == "split":
        win.toggle_reference()
        win.reading_split.setOrientation(Qt.Horizontal)
        win.reading_split.setSizes([210, 550])
    elif layout == "short":
        view.setFixedSize(340, 160)
    QApplication.processEvents()
    view.set_zoom(2)
    view.vbar.setValue(view.vbar.maximum() // 2)
    wheel = _pin(win)
    assert 0 < view.vbar.value() < view.vbar.maximum()
    if layout == "split":
        assert view.viewport().width() < 248
    assert view.viewport().geometry().contains(wheel.geometry())
    assert len(wheel.extra) == 8
    tools = wheel.ring + wheel.extra
    before = _canvas(view)
    seen = set()
    for _ in tools:
        seen.update(b for b in tools if _reachable(win, b))
        _scroll(win, -120)
        assert _canvas(view) == before
    assert seen == set(tools) and _reachable(win, tools[-1])
    assert _reachable(win, wheel.center) and _reachable(win, wheel.edit)
    assert dial._pen(view) == dial.preset(0)
    _tap(win, tools[-1])
    assert view.tool_name == "ellipse" and tools[-1].isChecked()
    for _ in tools:
        _scroll(win, 120)
        assert _canvas(view) == before
    assert _reachable(win, tools[0]) and not _reachable(win, tools[-1])
    assert view.tool_name == "ellipse"


def test_grip_docks_strip_and_escape_restores_scroll_position(win):
    wheel = _pin(win)
    before = _canvas(win.view)
    _drag(win, wheel.ring[3], QPoint(0, -140))
    offset = wheel.track.y()
    assert offset < 0 and not wheel.left
    _drag(win, wheel.center, QPoint(-win.view.viewport().width() + 90, 0))
    assert wheel.left and wheel.geometry().center().x() < win.view.width() / 2
    assert wheel.track.y() == offset and not wheel.opened
    _tap(win, wheel.center)
    assert wheel.opened and _reachable(win, wheel.pin)
    QTest.keyClick(win.view, Qt.Key_Escape)
    QApplication.processEvents()
    assert not wheel.opened and wheel.pinned and wheel.track.y() == offset
    assert _reachable(win, wheel.ring[5]) and _reachable(win, wheel.edit)
    assert dial._pen(win.view) == dial.preset(0) and _canvas(win.view) == before

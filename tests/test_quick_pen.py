"""Acceptance checks for the non-modal pen controls on a disposable PDF."""

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QInputDevice, QMouseEvent
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication, QSlider, QStyle, QStyleOptionSlider
from test_dial import win as win  # noqa: PLC0414 - re-export the shared pytest fixture

import dial
import panels
import pen_panel


@pytest.fixture(autouse=True)
def private_preferences(win, monkeypatch):
    # Share the same temporary INI as the reader, toolbar and favorites.
    monkeypatch.setattr(pen_panel, "QSettings", dial.QSettings)


def open_panel(win):
    wheel = win.view.wheel
    wheel.center.click()
    assert wheel.opened
    wheel.edit.click()
    QApplication.processEvents()
    assert not wheel.opened and wheel.quick.isVisible()
    assert wheel.quick.window() is win
    assert not QApplication.activeModalWidget() and not QApplication.activePopupWidget()
    return wheel.quick


def test_settings_back_and_close_without_changing_tools(win):
    v = win.view
    previous = dial._pen(v)
    quick = open_panel(win)
    QTest.mouseClick(quick.settings, Qt.LeftButton)
    assert quick.back.isVisible() and not quick.tools["ink"].isVisible()
    QTest.mouseClick(quick.back, Qt.LeftButton)
    assert quick.tools["ink"].isVisible() and quick.settings.isVisible()
    QTest.mouseClick(quick.close_button, Qt.LeftButton)
    assert v.wheel.quick is None and not v.wheel.opened
    assert dial._pen(v) == previous and not v.doc.can_undo


@pytest.mark.parametrize(
    "kind,low,high,custom",
    [
        ("ink", 5, 80, 27),
        ("marker", 20, 320, 146),
        ("eraser", 40, 600, 315),
    ],
)
def test_immediate_tool_width_color_and_eraser_settings(win, kind, low, high, custom):
    original = {k: panels.pen_values(k) for k in ("ink", "marker", "eraser")}
    favorites = [dial.preset(n) for n in range(3)]
    quick = open_panel(win)
    QTest.mouseClick(quick.tools[kind], Qt.LeftButton)
    assert win.view.tool_name == kind and win.buttons[kind].isChecked()
    assert [key for key, button in quick.tools.items() if button.isChecked()] == [kind]
    if kind == "eraser":
        assert not quick.colors["#d73e32"].isVisible()
        for partial in (False, True, False):
            QTest.mouseClick(quick.modes[partial], Qt.LeftButton)
            assert win.view.partial_erase is partial
            assert panels.setting("partial_erase", True) is partial
            assert (
                quick.modes[partial].isChecked()
                and not quick.modes[not partial].isChecked()
            )
    else:
        QTest.mouseClick(quick.colors["#d73e32"], Qt.LeftButton)
        assert win.view.color == panels.pen_values(kind)[0] == "#d73e32"
        assert "#d73e32" in win.color_dot.toolTip()
    slider = quick.slider
    assert quick.findChildren(QSlider) == [slider]
    assert slider.orientation() == Qt.Horizontal
    assert (slider.minimum(), slider.maximum()) == (low, high)
    assert slider.value() == round(original[kind][1] * 10)
    for value in (low, high, custom):
        slider.setValue(value)
        width = value / 10
        assert quick.current.text() == f"{width:g} pt"
        assert win.view.pen_width == panels.pen_values(kind)[1] == width
        assert f"{width:g} pt" in win.color_dot.toolTip()
    assert quick.isVisible()
    quick.close_button.click()
    win.pick("pan")
    win.pick(kind)
    assert dial._pen(win.view) == (kind, *panels.pen_values(kind))
    assert win.view.opacity == original[kind][2]
    assert all(
        panels.pen_values(k) == values for k, values in original.items() if k != kind
    )
    assert [dial.preset(n) for n in range(3)] == favorites
    assert not win.view.doc.can_undo and not win.view.doc.pdf.page_annot_xrefs(0)


def test_tapping_the_handle_keeps_the_exact_size(win):
    quick = open_panel(win)
    slider = quick.slider
    for tool, value in (("ink", 28), ("marker", 113), ("eraser", 213)):
        quick.tools[tool].click()
        for initial in (slider.minimum(), value, slider.maximum()):
            slider.setValue(initial)
            opt = QStyleOptionSlider()
            slider.initStyleOption(opt)
            handle = slider.style().subControlRect(QStyle.CC_Slider, opt, QStyle.SC_SliderHandle, slider)
            QTest.mouseClick(slider, Qt.LeftButton, pos=handle.center())
            assert slider.value() == initial
            assert win.view.pen_width == initial / 10


def test_track_click_live_drag_and_independent_widths(win):
    quick = open_panel(win)
    slider = quick.slider
    # The target extends beyond the thin painted rail.
    edge = QPoint(slider.width() - 2, 6)
    QTest.mouseClick(slider, Qt.LeftButton, pos=edge)
    assert slider.value() == 80 and quick.current.text() == "8 pt"
    assert win.view.pen_width == panels.pen_values("ink")[1] == 8
    before = quick.sample.grab().toImage()
    QTest.mousePress(slider, Qt.LeftButton, pos=edge)
    target = QPoint(slider.width() // 4, slider.height() // 2)
    QTest.mouseMove(slider, target)
    preview = slider.value()
    assert slider.isSliderDown() and 5 < preview < 50
    assert quick.current.text() == f"{preview / 10:g} pt"
    assert quick.sample.grab().toImage() != before
    assert panels.pen_values("ink")[1] == 8
    QTest.mouseRelease(slider, Qt.LeftButton, pos=target)
    assert not slider.isSliderDown()
    assert win.view.pen_width == panels.pen_values("ink")[1] == preview / 10
    for kind, value in (("marker", 111), ("eraser", 404)):
        quick.tools[kind].click()
        slider.setValue(value)
    for kind, value in (("ink", preview), ("marker", 111), ("eraser", 404)):
        quick.tools[kind].click()
        assert slider.value() == value
        assert quick.current.text() == f"{value / 10:g} pt"
        assert win.view.pen_width == panels.pen_values(kind)[1] == value / 10
    assert not win.view.doc.can_undo


def test_escape_closes_adjustments_and_keeps_selected_pen(win):
    quick = open_panel(win)
    quick.tools["marker"].click()
    quick.slider.setValue(200)
    QTest.keyClick(win.view, Qt.Key_Escape)
    assert win.view.wheel.quick is None and not win.view.wheel.opened
    assert win.view.tool_name == "marker" and win.view.pen_width == 20
    assert win.buttons["marker"].isChecked()
    assert not win.view.doc.can_undo


def test_hold_center_and_eraser_open_the_requested_controls(win, qtbot):
    wheel = win.view.wheel
    for button, tool in ((wheel.center, "ink"), (wheel.ring[3], "eraser")):
        if button is not wheel.center:
            wheel.center.click()
        button.hold.setInterval(10)
        QTest.mousePress(button, Qt.LeftButton)
        qtbot.waitUntil(lambda: wheel.quick is not None and wheel.quick.isVisible())
        QTest.mouseRelease(button, Qt.LeftButton)
        assert wheel.quick.tools[tool].isChecked()
        assert not wheel.opened
        wheel.quick.close_button.click()
    assert not win.view.doc.can_undo


def test_keyboard_shortcuts_update_open_controls_and_tab_change_closes_panel(win):
    quick = open_panel(win)
    QTest.keyClick(win.view, Qt.Key_E)
    assert quick.tools["eraser"].isChecked() and quick.modes[True].isVisible()
    QTest.keyClick(win.view, Qt.Key_M)
    assert quick.tools["marker"].isChecked() and quick.colors["#ffd125"].isVisible()
    wheel = win.view.wheel
    win.new_file()
    assert wheel.quick is None


def test_first_stroke_dismisses_panel_and_writes_once(win):
    v = win.view
    quick = open_panel(win)
    quick.colors["#d73e32"].click()
    quick.slider.setValue(30)
    vp = v.viewport()
    start = v.from_pdf(0, (60, 100)).toPoint()
    end = v.from_pdf(0, (180, 130)).toPoint()
    assert win.childAt(vp.mapTo(win, start)) is vp
    QTest.mousePress(vp, Qt.LeftButton, pos=start)
    assert v.wheel.quick is None
    QTest.mouseMove(vp, (start + end) / 2)
    QTest.mouseRelease(vp, Qt.LeftButton, pos=end)
    page = v.doc.pdf[0]
    (stroke,) = page.annots()
    assert stroke.type[1] == "Ink" and stroke.border["width"] == pytest.approx(3)
    assert stroke.colors["stroke"] == pytest.approx([215 / 255, 62 / 255, 50 / 255])
    assert stroke.vertices[0][0] == pytest.approx((60, 100), abs=1)
    assert stroke.vertices[0][-1] == pytest.approx((180, 130), abs=1)
    win.history(False)
    assert not v.doc.pdf.page_annot_xrefs(0) and not v.doc.can_undo


def test_controls_reachable_in_narrow_split(win):
    win.toggle_reference()
    win.reading_split.setOrientation(Qt.Horizontal)
    win.reading_split.setSizes([210, 550])
    QApplication.processEvents()
    quick = open_panel(win)
    assert win.view.viewport().width() < quick.width()
    assert win.rect().contains(quick.geometry())
    for button in (
        *quick.tools.values(),
        *quick.colors.values(),
        quick.slider,
        quick.close_button,
    ):
        assert button.isVisible()
        assert win.childAt(button.mapTo(win, button.rect().center())) is button
    quick.back.click()
    assert not win.view.wheel.quick and win.view.wheel.opened
    assert not win.view.doc.can_undo


def test_windows_promoted_touch_clicks_do_not_mark_page(win):
    v = win.view
    v.finger_ink = True
    wheel = v.wheel
    device = QTest.createTouchDevice(QInputDevice.DeviceType.TouchScreen)
    handle = win.windowHandle()

    def mouse_echo(at):
        # Windows promotes the same contact to mouse events at the original
        # position, which can now lie over a different control or the PDF.
        target = win.childAt(at)
        pos = QPointF(target.mapFrom(win, at))
        screen = QPointF(win.mapToGlobal(at))
        for kind, buttons in (
            (QEvent.MouseButtonPress, Qt.LeftButton),
            (QEvent.MouseButtonRelease, Qt.NoButton),
        ):
            event = QMouseEvent(
                kind, pos, screen, Qt.LeftButton, buttons, Qt.NoModifier, device
            )
            QApplication.sendEvent(target, event)
        QApplication.processEvents()

    def tap(button):
        at = button.mapTo(win, button.rect().center())
        assert win.childAt(at) is button
        QTest.touchEvent(handle, device).press(0, at, handle).commit()
        QTest.touchEvent(handle, device).release(0, at, handle).commit()
        QApplication.processEvents()
        mouse_echo(at)

    tap(wheel.center)
    tap(wheel.edit)
    quick = wheel.quick
    assert quick is not None and quick.isVisible()
    tap(quick.tools["marker"])
    tap(quick.colors["#d73e32"])
    slider = quick.slider
    releases = QSignalSpy(slider.sliderReleased)
    start = slider.mapTo(win, QPoint(1, slider.height() // 2))
    end = slider.mapTo(win, QPoint(slider.width() - 1, slider.height() // 2))
    QTest.touchEvent(handle, device).press(0, start, handle).commit()
    assert slider.isSliderDown() and quick.current.text() == "2 pt"
    QTest.touchEvent(handle, device).move(0, end, handle).commit()
    assert slider.value() == 320 and quick.current.text() == "32 pt"
    assert v.pen_width == panels.pen_values("marker")[1] == 13
    QTest.touchEvent(handle, device).release(0, end, handle).commit()
    mouse_echo(start)
    assert not slider.isSliderDown() and releases.count() == 1
    assert slider.value() == 320 and panels.pen_values("marker")[1] == 32
    tap(quick.close_button)
    assert wheel.quick is None and not wheel.opened
    assert dial._pen(v) == ("marker", "#d73e32", 32, panels.PENS["marker"][4])
    assert not v.doc.can_undo and not v.doc.pdf.page_annot_xrefs(0)

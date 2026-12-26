"""Source-only touch routing check on a private Windows desktop.

The Windows QPA plugin creates an actual native window. Only its QWindow
receives Qt test input. No synthetic system pointer, foreground activation,
input desktop switch, global cursor movement or installed executable is used.
"""

import os
import site
import subprocess
import sys
import traceback
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory


def exercise(name, log):
    import win32api
    import win32con as wc
    import win32service

    desktop = win32service.GetThreadDesktop(win32api.GetCurrentThreadId())
    assert win32service.GetUserObjectInformation(desktop, wc.UOI_NAME) == name
    os.environ["QT_QPA_PLATFORM"] = "windows"
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from PySide6.QtCore import QEvent, QObject, QPoint, QSettings, Qt, QTimer
    from PySide6.QtGui import QInputDevice, QMouseEvent, QTouchEvent
    from PySide6.QtTest import QSignalSpy, QTest
    from PySide6.QtWidgets import QApplication

    import dial
    import panels
    import pen_panel
    import recovery
    import style
    import window

    QApplication.setAttribute(Qt.AA_CompressHighFrequencyEvents, False)
    QApplication.setAttribute(Qt.AA_CompressTabletEvents, False)
    app = QApplication(["TouchRouting"])
    assert app.platformName() == "windows"
    style.install_style(app)
    prefs = QSettings(str(Path.cwd() / "private.ini"), QSettings.IniFormat)
    prefs.setValue("drafts", False)
    for module in (window, panels, dial, pen_panel):
        module.QSettings = lambda: prefs
    window.Recovery = lambda **kw: recovery.Recovery(Path.cwd() / "drafts", **kw)

    main = window.Window()
    main.confirm_close = lambda index: True
    screen = main.screen().availableGeometry()
    main.resize(min(1160, int(0.92 * screen.width())), min(780, int(0.9 * screen.height())))
    main.move(screen.topLeft() + QPoint(12, 12))
    main.show()
    main.new_file()
    QTest.qWait(180)
    handle = main.windowHandle()
    view = main.view
    wheel = view.wheel
    log(
        f"Windows private desktop, client {main.width()}x{main.height()}, DPI scale {handle.devicePixelRatio():g}"
    )
    assert handle.isVisible() and wheel.isVisible()
    device = QTest.createTouchDevice(QInputDevice.DeviceType.TouchScreen)
    events = []

    class Trace(QObject):
        def eventFilter(self, obj, e):
            if e.type() in (QEvent.TouchBegin, QEvent.TouchUpdate, QEvent.TouchEnd, QEvent.TouchCancel):
                label = (
                    "window"
                    if obj is handle
                    else "page"
                    if obj is view.viewport()
                    else "center"
                    if obj is wheel.center
                    else type(obj).__name__
                )
                states = ",".join(f"{p.id()}:{p.state().name[0]}" for p in e.points())
                events.append(f"{label}.{e.type().name[5:]}({states})")
            return False

    trace = Trace()
    app.installEventFilter(trace)
    sequence = QTest.touchEvent(handle, device, False)

    def point(widget):
        # Resolve only the position. Qt's native window and widget hierarchy
        # decide which receiver gets each contact, including additional ones.
        return widget.mapTo(main, widget.rect().center())

    def frame(*contacts):
        for action, finger, pos in contacts:
            getattr(sequence, action)(finger, pos, handle)
        sequence.commit()
        QTest.qWait(25)

    def tap(control, drift=None, palm=False, hold=0):
        drift = drift or QPoint()
        target = point(control)
        rest = view.viewport().mapTo(main, QPoint(100, 180))
        if palm:
            frame(("press", 0, rest))
        # Repeating stationary(0) directly after press(0) replays the
        # Pressed state in PySide6. Keep the contact at its existing position.
        stationary = [("move", 0, rest)] if palm else []
        frame(*stationary, ("press", 1, target))
        if hold:
            QTest.qWait(hold)
        if not drift.isNull():
            frame(*stationary, ("move", 1, target + drift))
        frame(*stationary, ("release", 1, target + drift))
        if palm:
            frame(("release", 0, rest))

    def mouse_echo(pos, source):
        for kind, buttons in (
            (QEvent.MouseButtonPress, Qt.LeftButton),
            (QEvent.MouseButtonRelease, Qt.NoButton),
        ):
            event = QMouseEvent(
                kind, pos, pos, main.mapToGlobal(pos), Qt.LeftButton, buttons, Qt.NoModifier, source, device
            )
            QApplication.sendEvent(handle, event)
            events.append(f"{kind.name}({source.name}, {event.device().type().name})")

    def tap_with_mouse_echo(control, receiver=None, source=Qt.MouseEventNotSynthesized):
        # A Windows tap can deliver TouchEnd, then mouse down/up from the
        # touchscreen at the same window coordinates, even if Qt reports
        # MouseEventNotSynthesized. The palette has already changed shape.
        pos = point(control)
        assert main.childAt(pos) is control, f"Obscured control: {control.accessibleName()}"
        frame(("press", 1, pos))
        if control is wheel.edit:
            # The old settings menu ran a nested event loop inside TouchEnd.
            # Deliver the second press even if the release is still blocked.
            QTimer.singleShot(30, partial(mouse_echo, pos, source))
        sequence.release(1, pos, handle).commit()
        if receiver is not None:
            assert main.childAt(pos) is receiver, "Tap no longer covers the intended second target"
            if receiver is view.viewport():
                assert view.page_at(receiver.mapFrom(main, pos)) == 0, "Require a tap over PDF content"
        if control is wheel.edit:
            QTest.qWait(55)
            assert any(e.startswith("MouseButtonRelease") for e in events), "Missing settings echo"
        else:
            mouse_echo(pos, source)
        QTest.qWait(25)

    failures = []

    def cancel():
        target = point(wheel.center)
        frame(("press", 1, target))
        assert wheel.center.isDown()
        event = QTouchEvent(QEvent.TouchCancel, device, Qt.NoModifier, [])
        QApplication.sendEvent(handle, event)
        QTest.qWait(25)
        assert not wheel.center.isDown() and not wheel.opened, "Cancel did not clear the press"
        frame(("release", 1, target))

    def check(desc, action, expected):
        events.clear()
        zoom = view.zoom
        scroll = view.hbar.value(), view.vbar.value()
        action()
        unchanged = abs(view.zoom - zoom) < 0.0001 and scroll == (view.hbar.value(), view.vbar.value())
        passed = expected() and unchanged and not view.doc.can_undo
        if not passed:
            failures.append(desc)
        log(
            f"{'PASS' if passed else 'FAIL'} {desc} opened={wheel.opened} pinned={wheel.pinned} "
            f"zoom={zoom:.5f}->{view.zoom:.5f} marks={len(view.doc.pdf.page_annot_xrefs(0))}"
        )
        if not passed:
            log("  " + " ".join(events))

    def check_quick(desc, control, expected):
        clicks = QSignalSpy(control.clicked)
        check(
            f"quick settings, {desc}",
            partial(tap_with_mouse_echo, control),
            lambda: clicks.count() == 1 and not wheel.writing and expected(),
        )

    try:
        check("single finger", lambda: tap(wheel.center), lambda: wheel.opened)
        if wheel.opened:
            check(
                "favorite",
                lambda: tap(wheel.ring[1]),
                lambda: not wheel.opened and view.color == "#d73e32",
            )
        check("cancel on center", cancel, lambda: not wheel.opened and not wheel.center.isDown())
        check("250ms press after cancel", lambda: tap(wheel.center, hold=225), lambda: wheel.opened)
        for dx, dy, palm in [(5, 6, False), (0, 0, True), (5, 6, True), (9, -10, True)]:
            if wheel.opened:
                tap(wheel.center)
                assert not wheel.opened, "Second tap did not close the wheel"
            check(
                f"tap dx={dx} dy={dy} palm={palm}",
                partial(tap, wheel.center, QPoint(dx, dy), palm),
                lambda: wheel.opened,
            )
        if not wheel.opened:
            tap(wheel.center)
        check("pin", lambda: tap(wheel.pin), lambda: wheel.pinned and not wheel.opened)
        if wheel.pinned:
            view.finger_ink = True
            check(
                "marker, finger writing on",
                lambda: tap(wheel.ring[2]),
                lambda: view.tool_name == "marker",
            )
            check(
                "eraser, finger writing on",
                lambda: tap(wheel.ring[3]),
                lambda: view.tool_name == "eraser",
            )

            def strip_shows(first):
                return all(main.childAt(point(b)) is b for b in wheel.ring[first : first + 4])

            def swipe_strip(button, dy):
                start = point(button)
                assert main.childAt(start) is button
                fixed = point(wheel.center), point(wheel.edit)
                clicks = [QSignalSpy(b.clicked) for b in (wheel.center, *wheel.ring, wheel.edit)]
                frame(("press", 1, start))
                for step in range(1, 5):
                    end = start + QPoint(0, dy * step // 4)
                    frame(("move", 1, end))
                sequence.release(1, end, handle).commit()
                mouse_echo(start, Qt.MouseEventNotSynthesized)
                QTest.qWait(25)
                assert not any(spy.count() for spy in clicks), "The swipe clicked a tool"
                assert fixed == (point(wheel.center), point(wheel.edit))
                assert wheel.pinned and not wheel.opened and not wheel.writing and wheel.quick is None

            assert strip_shows(0)
            check(
                "swipe strip up three rows",
                partial(swipe_strip, wheel.ring[3], -140),
                lambda: (
                    view.tool_name == "eraser"
                    and strip_shows(3)
                    and wheel.track.y() + wheel.track.height() > wheel.clip.height()
                ),
            )
            check(
                "rectangle on scrolled strip",
                partial(tap_with_mouse_echo, wheel.ring[5]),
                lambda: view.tool_name == "rect" and strip_shows(3),
            )
            check(
                "swipe strip back to top",
                partial(swipe_strip, wheel.ring[4], 140),
                lambda: view.tool_name == "rect" and wheel.track.y() == 0 and strip_shows(0),
            )
            check(
                "red ink after strip swipe",
                partial(tap_with_mouse_echo, wheel.ring[1]),
                lambda: view.tool_name == "ink" and view.color == "#d73e32" and strip_shows(0),
            )
            view.finger_ink = False
            left = wheel.left
            dx = view.viewport().width() - 110
            check(
                "drag to other side",
                lambda: tap(wheel.center, QPoint(dx if left else -dx, 0)),
                lambda: wheel.left != left and not wheel.opened,
            )
            if wheel.left != left:
                main.toggle_reference()
                main.reading_split.setOrientation(Qt.Horizontal)
                main.reading_split.setSizes([212, 740])
                QTest.qWait(90)
                check(
                    "narrow split, other hand",
                    lambda: tap(wheel.center, QPoint(-6, 7)),
                    lambda: wheel.opened,
                )
                if wheel.opened:
                    check(
                        "narrow split, favorite",
                        lambda: tap(wheel.ring[0], QPoint(4, 4)),
                        lambda: (
                            view.tool_name == "ink" and view.color == "#235db4" and not wheel.opened
                        ),
                    )
        if main.reference.view:
            main.toggle_reference()
        prefs.remove("wheel")
        for source in (Qt.MouseEventNotSynthesized, Qt.MouseEventSynthesizedBySystem):
            main.new_file()
            view = main.view
            wheel = view.wheel
            main.pick("ink", False)
            view.set_zoom("width")
            QTest.qWait(90)
            assert not wheel.opened and not wheel.pinned
            check(
                f"open over select, {source.name}",
                lambda: tap_with_mouse_echo(wheel.center, wheel.ring[6], source),
                lambda: wheel.opened and view.tool_name == "ink",
            )
            if not wheel.opened:  # Exercise the page case even on a failing build.
                tap(wheel.center)
            check(
                f"choose pen over page, {source.name}",
                lambda: tap_with_mouse_echo(wheel.ring[1], view.viewport(), source),
                lambda: (
                    not wheel.opened
                    and not wheel.writing
                    and view.tool_name == "ink"
                    and view.color == "#d73e32"
                    and not view.doc.pdf.page_annot_xrefs(0)
                ),
            )

        main.pick("ink", False)
        assert view.color == "#235db4" and view.pen_width == 1.8 and view.partial_erase
        check_quick("open wheel", wheel.center, lambda: wheel.opened)
        check_quick(
            "open panel",
            wheel.edit,
            lambda: not wheel.opened and wheel.quick is not None and wheel.quick.isVisible(),
        )
        quick = wheel.quick
        check_quick(
            "red ink",
            quick.colors["#d73e32"],
            lambda: quick.isVisible() and view.tool_name == "ink" and view.color == "#d73e32",
        )
        slider = quick.slider
        assert slider.orientation() == Qt.Horizontal
        assert (slider.minimum(), slider.maximum()) == (5, 80)

        def touch_width(drag):
            start = point(slider)
            end = start + QPoint(slider.width() // 4, 0) if drag else start
            assert main.childAt(start) is slider and main.childAt(end) is slider
            releases = QSignalSpy(slider.sliderReleased)
            frame(("press", 1, start))
            assert slider.isSliderDown()
            if drag:
                frame(("move", 1, end))
            value = slider.value()
            sequence.release(1, end, handle).commit()
            # The Windows mouse echo at the original contact must not undo a drag.
            mouse_echo(start, Qt.MouseEventNotSynthesized)
            QTest.qWait(25)
            log(f"  width {value / 10:g} pt -> {view.pen_width:g} pt after mouse echo")
            assert releases.count() == 1 and not slider.isSliderDown()
            assert value == slider.value() and view.pen_width == value / 10

        for drag, fraction in ((False, 0.5), (True, 0.75)):
            check(
                f"quick settings, {'drag' if drag else 'tap'} width to {fraction:.0%}",
                partial(touch_width, drag),
                lambda: (
                    quick.isVisible()
                    and view.tool_name == "ink"
                    and view.color == "#d73e32"
                    and abs((slider.value() - 5) / 75 - fraction) < 0.05
                ),
            )
        check_quick(
            "eraser",
            quick.tools["eraser"],
            lambda: quick.isVisible() and view.tool_name == "eraser" and view.partial_erase,
        )
        check_quick(
            "whole stroke",
            quick.modes[False],
            lambda: quick.isVisible() and view.tool_name == "eraser" and not view.partial_erase,
        )
        check_quick(
            "close panel",
            quick.close_button,
            lambda: wheel.quick is None and not wheel.opened and not view.doc.pdf.page_annot_xrefs(0),
        )
        check(
            "toolbar settings",
            lambda: tap(main.color_dot),
            lambda: wheel.quick and wheel.quick.anchor is main.color_dot and wheel.quick.isVisible(),
        )
        if wheel.quick:
            assert wheel.quick.close_button.height() >= 44
            check_quick("toolbar pen", wheel.quick.tools["ink"], lambda: view.tool_name == "ink")
            check_quick("toolbar blue", wheel.quick.colors["#235db4"], lambda: view.color == "#235db4")
            check("toolbar close", lambda: tap(main.color_dot), lambda: wheel.quick is None)
        check("finger mode on", lambda: tap(main.touch_btn), lambda: view.finger_ink)
        check("finger mode off", lambda: tap(main.touch_btn), lambda: not view.finger_ink)
        if failures:
            raise AssertionError(f"{len(failures)} failed: {', '.join(failures)}")
    finally:
        app.removeEventFilter(trace)
        main.close()
        app.processEvents()


def run():
    import win32api
    import win32con as wc
    import win32event
    import win32process
    import win32service

    name = f"InkstoneTouch-{os.getpid()}"
    access = (
        wc.DESKTOP_CREATEWINDOW
        | wc.DESKTOP_CREATEMENU
        | wc.DESKTOP_ENUMERATE
        | wc.DESKTOP_READOBJECTS
        | wc.DESKTOP_WRITEOBJECTS
    )
    desktop = win32service.CreateDesktop(name, 0, access, None)
    try:
        with TemporaryDirectory() as folder:
            info = win32process.STARTUPINFO()
            info.lpDesktop = name
            args = [
                sys._base_executable,
                "-X",
                "utf8",
                str(Path(__file__).resolve()),
                "--child",
                name,
                str(Path(sys.prefix) / "Lib" / "site-packages"),
            ]
            handle, thread, _, _ = win32process.CreateProcess(
                args[0], subprocess.list2cmdline(args), None, None, False, 0, None, folder, info
            )
            thread.Close()
            try:
                if win32event.WaitForSingleObject(handle, 30000) == win32event.WAIT_TIMEOUT:
                    win32api.TerminateProcess(handle, 1)
                    win32event.WaitForSingleObject(handle, 3000)
                    raise TimeoutError("Private touch test timed out")
                result = Path(folder) / "result.txt"
                if result.exists():
                    print(result.read_text("utf8"), end="")
                return win32process.GetExitCodeProcess(handle)
            finally:
                handle.Close()
    finally:
        desktop.CloseDesktop()


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--child":
        site.addsitedir(sys.argv[3])
        with Path("result.txt").open("x", encoding="utf8") as output:
            try:
                exercise(sys.argv[2], lambda line: print(line, file=output, flush=True))
            except Exception:
                traceback.print_exc(file=output)
                raise
    else:
        sys.exit(run())

"""Reading positions, real UI events and round-trip tests for the two reading panes."""

import pymupdf as fitz
import pytest
from PySide6.QtCore import Qt, QEvent, QSettings, QPointF
from PySide6.QtTest import QTest
from PySide6.QtGui import QInputDevice, QPointingDevice, QTabletEvent
from PySide6.QtWidgets import QApplication

import window, panels, dial
from recovery import Recovery


@pytest.fixture
def book(tmp_path, qtbot, monkeypatch):
    prefs = QSettings(str(tmp_path / "reading.ini"), QSettings.IniFormat)
    for module in (window, panels, dial):
        monkeypatch.setattr(module, "QSettings", lambda: prefs)
    sample = tmp_path / "对照.pdf"
    with fitz.open() as d:
        for i in range(8):
            page = d.new_page(width=595, height=842)
            page.insert_text((40, 120), f"Read chapter {i + 1} here", fontsize=20)
            page.insert_text((120, 645), f"Anchor {i + 1}")
        d[0].insert_link(
            dict(
                kind=fitz.LINK_GOTO,
                page=5,
                to=fitz.Point(100, 620),
                **{"from": fitz.Rect(40, 108, 135, 121)},
            )
        )
        d.save(sample)
    w = window.Window()
    w.recovery = Recovery(tmp_path / "recovery")
    if QApplication.platformName() != "offscreen":
        w.setAttribute(Qt.WA_DontShowOnScreen)
    w.resize(1190, 810)
    w.show()
    w.open_file(sample)
    qtbot.waitUntil(lambda: w.view._painted)
    try:
        yield w
    finally:
        w.confirm_close = lambda _: True
        w.close()
        w.deleteLater()
        QApplication.processEvents()


def test_tiles_reuse_one_page_and_invalidate_after_drawing(book, monkeypatch):
    v = book.view
    v.clear_cache()
    original = fitz.Page.get_displaylist
    calls = []

    def build(page, **kwargs):
        calls.append(page.number)
        return original(page, **kwargs)

    monkeypatch.setattr(fitz.Page, "get_displaylist", build)
    key = (0, 2, 0, 0, False)
    before = v._raster(key)[0].copy()
    v._raster((0, 2, 768, 0, False))
    v._raster((0, 3, 0, 0, False))
    assert calls == [0]
    v.doc.annotate(0, "ink", [(45, 50), (180, 65)], (0.1, 0.2, 0.8), 2.5)
    v.changed_page(0)
    assert v._raster(key)[0] != before
    book.history(False)
    assert v._raster(key)[0] == before
    v._raster((1, 2, 0, 0, False))
    assert v._display_page == 1


def test_retrace_restores_exact_location_zoom_and_branch(book):
    w = book
    v = w.view
    assert not w.prev_view.isEnabled()
    v.set_zoom(2.77)
    v.vbar.setValue(1023)
    v.hbar.setValue(260)
    before = v.position()
    v.jump(4)
    v.set_zoom(1.9)
    v.vbar.setValue(v.vbar.value() + 155)
    after = v.position()
    w.prev_view.click()
    assert v.position() == before
    assert not w.prev_view.isEnabled() and w.next_view.isEnabled()
    w.next_view.click()
    assert v.position() == after
    QTest.mouseClick(v.viewport(), Qt.BackButton)
    assert v.position() == before
    v.jump(2)
    assert not w.next_view.isEnabled()
    assert len(v.back) == 1
    v.jump(2)
    assert len(v.back) == 1


def test_follow_link_to_destination_then_return(book):
    v = book.view
    v.set_zoom(2)
    v.jump(0)
    v.set_tool("pan")
    point = v.from_pdf(0, (71, 114)).toPoint()
    QTest.mouseClick(v.viewport(), Qt.LeftButton, pos=point)
    assert v.current == 5
    assert 0 < v.from_pdf(5, (100, 620)).y() < v.viewport().height()
    v.retrace()
    assert v.current == 0 and v.vbar.value() == 0


def test_pin_ink_undo_save_reopen(book):
    w = book
    v = w.view
    w.pin_button.click()
    pane = w.reference
    other = pane.view
    assert other.isVisible() and other.doc is v.doc
    assert other.tool_name == v.tool_name == "ink"
    other.jump(3)
    assert v.current == 0 and other.current == 3
    pt = other.from_pdf(3, (170, 170))
    QTest.mousePress(other.viewport(), Qt.LeftButton, pos=pt.toPoint())
    QTest.mouseRelease(other.viewport(), Qt.LeftButton, pos=other.from_pdf(3, (315, 194)).toPoint())
    assert v.doc.hit(3, (240, 182), 6) and w.undo_button.isEnabled()
    w.history(False)
    assert not v.doc.hit(3, (240, 182), 6)
    assert other.current == 3 and v.current == 0
    w.history(True)
    w.pick("marker", False)
    assert other.color == v.color and other.tool_name == "marker"
    pane.draw.click()
    assert other.tool_name == "pan"
    pane.swap_button.click()
    assert v.current == 3 and other.current == 0
    pane.dismiss.click()
    assert not v.doc.pdf.is_closed and w.save()
    with fitz.open(v.doc.path) as result:
        assert len(result[3].annot_xrefs()) == 1
        assert not list(result[0].annots()) and len(result[0].get_links()) == 1


def test_cross_document_read_only_and_swap_then_close(book):
    w = book
    a = w.view
    a.jump(5)
    w.pin_button.click()
    pane = w.reference
    pane.view.jump(6)
    w.new_file()
    b = w.view
    assert pane.view.current == 6 and pane.view.tool_name == "pan" and not pane.draw.isEnabled()
    pane.view._begin(pane.view.from_pdf(6, (67, 110)), "eraser")
    assert pane.view.drag["tool"] == "pan"
    pane.view.cancel_selection()
    assert not a.doc.dirty
    pane.swap_button.click()
    assert w.view is a and a.current == 6 and pane.owner is b and pane.view.current == 0
    w.show_home()
    assert not pane.isVisible()
    w.tabs.setCurrentIndex(1)
    assert pane.isVisible() and pane.view.doc is b.doc
    w.confirm_close = lambda _: True
    w.close_tab(2)
    assert pane.view is None and b.doc.pdf.is_closed and not a.doc.pdf.is_closed


def test_scroll_zoom_both_directions_with_page_offset(book):
    w = book
    v = w.view
    w.run("reference")
    ref = w.reference.view
    v.jump(1)
    ref.jump(3)
    w.reference.link.click()
    v.jump(4)
    assert ref.current == 6
    v.vbar.setValue(v.vbar.value() + 130)
    assert ref.position().y == pytest.approx(v.position().y, abs=2)
    ref.set_zoom(2.3)
    assert not v.fit
    ref.jump(4)
    assert v.current == 2
    ref.vbar.setValue(ref.vbar.value() + 241)
    assert v.position().y == pytest.approx(ref.position().y, abs=2)
    w.reference.link.click()
    v.jump(5)
    assert ref.current == 4


def test_portrait_compact_and_panel_resize(book, qtbot):
    w = book
    w.resize(825, 630)
    w.open_nav("thumb")
    qtbot.wait(20)
    w.pin_button.click()
    split = w.reading_split
    assert split.orientation() == Qt.Vertical
    for expected in (Qt.Vertical, Qt.Horizontal, Qt.Vertical):
        qtbot.wait(20)
        assert w.width() <= 845 and split.orientation() == expected
        assert min(split.sizes()) > 170
        for b in (w.reference.dismiss, w.reference.turn_button, w.reference.swap_button, w.reference.link):
            assert b.isVisible() and w.reference.rect().contains(b.geometry())
        w.reference.turn_button.click()


def select_word(w):
    v = w.view
    w.pick("select", False)
    r = v.doc.pdf[0].search_for("chapter")[0]
    y = (r.y0 + r.y1) / 2
    a, b = v.from_pdf(0, (r.x0 + 1, y)).toPoint(), v.from_pdf(0, (r.x1 - 1, y)).toPoint()
    QTest.mousePress(v.viewport(), Qt.LeftButton, pos=a)
    QTest.mouseMove(v.viewport(), b)
    QTest.mouseRelease(v.viewport(), Qt.LeftButton, pos=b)
    bar = v.selection_bar
    assert v.selection[2] == "chapter" and bar.isVisible()
    assert v.viewport().rect().contains(bar.geometry())
    assert not bar.geometry().intersects(v.from_rect(0, r).toRect())
    return bar


def test_select_pin_without_modifying_pdf(book):
    v = book.view
    bar = select_word(book)
    bar.buttons["pin"].click()
    other = book.reference.view
    r = other.from_rect(0, other.search_marks[0][0])
    assert other.viewport().rect().contains(r.center().toPoint())
    assert not v.doc.dirty and not list(v.doc.pdf[0].annots())
    assert not bar.isVisible() and v.selection is None
    v.jump(2)
    assert other.current == 0


def test_double_tap_adjust_and_resume_writing(book):
    v = book.view
    vp = v.viewport()
    device = QTest.createTouchDevice(QInputDevice.DeviceType.TouchScreen)

    def send(action, p):
        seq = QTest.touchEvent(vp, device, False)
        getattr(seq, action)(0, p.toPoint(), vp)
        seq.commit()
        QApplication.processEvents()

    pt = v.from_pdf(0, (109, 114))
    for _ in range(2):
        send("press", pt)
        send("release", pt)
    assert v.tool_name == "ink" and v.selection[2] == "chapter"
    end = v._handles()[1]
    target = v.from_pdf(0, v.doc.pdf[0].search_for("here")[0].br)
    send("press", end)
    send("move", target)
    send("release", target)
    assert v.selection[2] == "chapter 1 here" and v.selection_bar.isVisible()
    v.selection_bar.buttons["underline"].click()
    assert not v.selection and v.tool_name == "ink"
    assert [a.type[1] for a in v.doc.pdf[0].annots()] == ["Underline"]
    send("press", pt)
    send("move", pt - QPointF(0, 95))
    send("release", pt - QPointF(0, 95))
    assert v.vbar.value() >= 95 and not v.selection


@pytest.mark.parametrize("pointer", ["mouse", "pen", "finger"])
def test_highlight_action_from_selection_bar(book, pointer):
    v = book.view
    bar = select_word(book)
    b = bar.buttons["highlight"]
    p = b.rect().center()
    if pointer == "mouse":
        QTest.mouseClick(b, Qt.LeftButton)
    elif pointer == "finger":
        device = QTest.createTouchDevice(QInputDevice.DeviceType.TouchScreen)
        QTest.touchEvent(b, device).press(0, p, b).commit()
        QTest.touchEvent(b, device).release(0, p, b).commit()
    else:
        pen = QPointingDevice(
            "pen",
            9233,
            QInputDevice.DeviceType.Stylus,
            QPointingDevice.PointerType.Pen,
            QInputDevice.Capability.Position | QInputDevice.Capability.Pressure,
            1,
            2,
        )
        for event in (QEvent.TabletPress, QEvent.TabletRelease):
            e = QTabletEvent(
                event,
                pen,
                QPointF(p),
                QPointF(b.mapToGlobal(p)),
                0.7,
                0,
                0,
                0,
                0,
                0,
                Qt.NoModifier,
                Qt.LeftButton,
                Qt.LeftButton if event == QEvent.TabletPress else Qt.NoButton,
            )
            QApplication.sendEvent(b, e)
            assert e.isAccepted()
    QApplication.processEvents()
    assert not bar.isVisible() and v.selection is None and not v.drag
    assert [a.type[1] for a in v.doc.pdf[0].annots()] == ["Highlight"]

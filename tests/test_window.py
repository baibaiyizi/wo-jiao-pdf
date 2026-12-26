import pymupdf as fitz
import pytest
from PySide6.QtCore import Qt, QSettings
from PySide6.QtWidgets import QInputDialog, QApplication, QFileDialog
import panels, window, dial
from style import BRAND, ICONS


@pytest.fixture
def win(qtbot, tmp_path, monkeypatch):
    prefs = QSettings(str(tmp_path / "ui.ini"), QSettings.IniFormat)
    for m in (panels, window, dial):
        monkeypatch.setattr(m, "QSettings", lambda: prefs)
    w = window.Window()
    w.setAttribute(Qt.WA_DontShowOnScreen)
    w.show()
    w.example()
    qtbot.waitUntil(lambda: w.view._painted, timeout=4000)
    try:
        yield w
    finally:
        w.confirm_close = lambda i: True
        w.close()
        w.deleteLater()
        QApplication.processEvents()


def test_reader_toolbar_nav(win, qtbot, tmp_path, monkeypatch):
    v = win.view
    assert win.windowTitle().endswith(BRAND)
    assert not win.file_button.icon().isNull()
    assert v.doc.dirty

    def draw(k, a, b):
        win.pick(k)
        vp = v.viewport()
        i = v.current
        qtbot.mousePress(vp, Qt.LeftButton, pos=v.from_pdf(i, a).toPoint())
        qtbot.mouseMove(vp, pos=v.from_pdf(i, b).toPoint())
        qtbot.mouseRelease(vp, Qt.LeftButton, pos=v.from_pdf(i, b).toPoint())

    draw("ink", (90, 75), (360, 160))
    assert v.doc.can_undo
    assert v.doc.hit(0, (225, 117), 7)
    win.history(False)
    assert not v.doc.hit(0, (225, 117), 7)
    win.history(True)
    assert v.doc.hit(0, (225, 117), 7)
    draw("rect", (90, 192), (300, 227))
    draw("highlight", (45, 141), (110, 141))
    win.open_nav("notes")
    qtbot.waitUntil(lambda: not win.panel.timer.isActive())
    assert len(win.panel.items) == 3
    win.panel.go_note(win.panel.notes.item(1))
    assert v.selected[0] == 0
    win.open_nav("thumb")
    qtbot.waitUntil(lambda: len(win.panel.thumbmodel.cache) > 0)
    assert win.panel.thumbs.visualRect(win.panel.thumbmodel.index(0)).height() > 150
    win.open_nav("outline")
    assert win.panel.tree.topLevelItemCount() == 2
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("Test Bookmark", True))
    win.run("bookmark")
    assert win.panel.tree.topLevelItemCount() == 3
    win.open_nav("search")
    win.panel.query.setText(BRAND)
    qtbot.waitUntil(lambda: len(win.panel.items) == 2)
    win.panel.next_result()
    assert v.current == 1
    draw("ink", (60, 85), (115, 110))
    qtbot.wait(100)
    assert list(v.doc.pdf[1].annots())
    assert v.current == 1 and win.panel.results.currentRow() == 1
    win.close_nav()
    assert v.current == 1
    win.run("spread")
    assert v.spread
    win.run("night")
    assert v.night
    win.run("spread")
    win.step(-1)
    assert v.current == 0
    path = tmp_path / "批注.pdf"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(path), ""))
    assert win.save()
    assert not v.doc.dirty
    win.close_tab(1)
    assert not win.view
    assert win.windowTitle() == BRAND
    win.open_file(path)
    assert win.view.doc.pdf.get_toc()[-1][1] == "Test Bookmark"
    assert len(list(win.view.doc.pdf[0].annots())) == 3


def test_dial_and_focus(win, qtbot):
    v = win.view
    wheel = v.wheel
    wheel.center.click()
    assert wheel.opened and wheel.ring[1].isVisible()
    wheel.ring[1].click()
    assert v.color == "#d73e32" and not wheel.opened
    v.set_tool("marker", "#abcd25", 17, 0.4)
    dial.store_preset(0, v)
    win.pick("ink")
    wheel.center.click()
    wheel.ring[0].click()
    assert (v.tool_name, v.color, v.pen_width, v.opacity) == ("marker", "#abcd25", 17, 0.4)
    win.fullscreen()
    assert v.wheel.isVisible() and not win.toolbar.isVisible()
    wheel.center.click()
    win.escape()
    assert not wheel.opened and win._fullscreen
    win.escape()
    assert win.toolbar.isVisible()
    win.set_dial_visible(False)
    win.new_file()
    assert win.view.wheel.isHidden() and v.wheel.isHidden()
    win.set_dial_visible(True)
    assert not v.wheel.isHidden() and win.view.wheel.isVisible()


def test_measure_and_compare(win, monkeypatch):
    import measure, compare

    events = []
    monkeypatch.setattr(measure, "measure", lambda parent, doc, i, points: events.append(points))
    monkeypatch.setattr(compare, "compare", lambda parent, doc, i: events.append(doc))
    v = win.view
    win.run("measure")
    a, b = (120, 80), (46, 152)
    v._begin(v.from_pdf(0, a), v.tool_name)
    v._finish(v.from_pdf(0, b))
    assert events[0][0] == pytest.approx(a) and events[0][1] == pytest.approx(b)
    win.run("compare")
    assert events[-1] is v.doc


def test_ink_only_repaints_affected_tiles(win):
    v = win.view
    v.set_zoom(2.0)
    v.jump(0)
    left = (0, 2.0, 0, 0, False)
    right = (0, 2.0, 768, 0, False)
    v._raster(left)
    far_tile = v._raster(right)[0]
    v._begin(v.from_pdf(0, (65, 30)), "ink", 0.4)
    v._move(v.from_pdf(0, (75, 40)), 0.65)
    v._finish(v.from_pdf(0, (100, 55)))
    assert left not in v._tiles and v._tiles[right][0] is far_tile


def test_thousand_page_round_trip(win, qtbot, tmp_path):
    path = tmp_path / "千页文档.pdf"
    with fitz.open() as pdf:
        for number in range(1000):
            page = pdf.new_page(width=612 if number % 3 == 0 else 595, height=842)
            if number % 10 == 9:
                page.set_rotation(90)
            if number in (0, 532, 999):
                page.insert_text((100, 120), f"chapter {number + 1}")
        pdf.save(path)
    win.open_file(path)
    v = win.view
    v.jump(999)
    qtbot.waitUntil(lambda: v._measured == 1000, timeout=8000)
    assert v.current == 999
    v.set_zoom("page")
    center = v.page_rect(999).center()
    before = v.to_pdf(999, center)
    v.set_zoom(v.zoom * 2, center)
    assert abs(v.to_pdf(999, center) - before) < 2
    v._begin(v.from_pdf(999, (290, 410)), "ink", 0.6)
    v._finish(v.from_pdf(999, (320, 440)))
    assert v.doc.hit(999, (305, 425))
    win.open_nav("search")
    win.panel.query.setText("chapter 533")
    qtbot.waitUntil(lambda: v.current == 532, timeout=8000)
    assert win.save()
    with fitz.open(path) as check:
        assert len(check) == 1000 and check[999].rotation == 90
        assert check.page_annot_xrefs(999)
        assert not check.page_annot_xrefs(532)
    assert v._cache_bytes <= 74 * 1024**2


def test_tabs_keep_page(win, qtbot, tmp_path, monkeypatch):
    path = tmp_path / "中文&文档.pdf"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(path), ""))
    assert win.save()
    win.view.jump(1)
    win.new_file()
    assert win.tabs.count() == 3
    win.open_file(path)
    assert win.tabs.count() == 3 and win.view.current == 1
    win.close_tab(1)
    win.open_file(path)
    assert win.view.current == 1
    win.touch_btn.click()
    assert win.view.finger_ink
    win.tabs.setCurrentIndex(0)
    win.next_tab()
    assert win.view
    win.showNormal()
    win.resize(820, 575)
    win.open_nav("search")
    qtbot.wait(50)
    assert win.width() <= 840
    win.close_nav()


def test_search_and_coordinate_transform(win, qtbot, tmp_path):
    v = win.view
    v.jump(0)
    for r in (0, 90, 180, 270):
        with v.doc.change("rotate"):
            v.doc.pdf[0].set_rotation(r)
        v.reload()
        v.set_zoom("page")
        for x, y in ((8, 10), (234, 611), (543, 32)):
            p = v.to_pdf(0, v.from_pdf(0, (x, y)))
            assert abs(p.x - x) < 0.001 and abs(p.y - y) < 0.001
        center = v.page_rect(0).center()
        point = v.to_pdf(0, center)
        v.set_zoom(v.zoom * 1.5, center)
        after = v.to_pdf(0, center)
        assert abs(point - after) < 2
    win.open_nav("search")
    win.panel.query.setText("页面")
    qtbot.waitUntil(lambda: len(win.panel.items) > 0)
    assert win.panel.results.count() > 0
    win.panel.query.clear()
    qtbot.wait(350)
    assert not v.search_marks


def test_user_choices_and_dialogs(win, qtbot, tmp_path, monkeypatch):
    assert all(sym in ICONS for label, group in panels.LIBRARY for k, sym, text in group)
    library = panels.Library(win)
    library.setAttribute(Qt.WA_DontShowOnScreen)
    library.show()
    library.search.setText("OCR")
    library.first_match()
    assert library.choice == "ocr"
    win.pick("select")
    v = win.view
    v.selection = (0, [fitz.Rect(33, 22, 100, 40)], "hello")
    win.pick("underline")
    assert len(list(v.doc.pdf[0].annots())) == 1
    win.pick("eraser")
    v._begin(v.from_pdf(0, (50, 38)), "eraser")
    v._finish(v.from_pdf(0, (90, 38)))
    assert len(list(v.doc.pdf[0].annots())) == 1
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: ("", ""))
    assert not win.save()
    assert v.doc.dirty

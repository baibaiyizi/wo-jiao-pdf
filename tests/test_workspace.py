"""Window-level acceptance tests. No live document, printer or office application is used."""

from pathlib import Path
from unittest.mock import Mock

import pymupdf
import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

import diagnostics
import panels
import pen_panel
import window
from test_dial import win as win


@pytest.fixture(autouse=True)
def isolate(win, monkeypatch):
    for module in (pen_panel, diagnostics):
        monkeypatch.setattr(module, "QSettings", window.QSettings)


def test_toolbar_geometry(win, qtbot):
    win.open_nav("thumb")
    win.resize(1620, 580)
    qtbot.waitUntil(lambda: win.panel.isVisible())
    # Exercise the exact breakpoints regardless of the splitter's saved width.
    for width in (384, 413, 414, 453, 454, 505, 506, 580, 624, 755, 870, 1000, 1170, 384):
        win.toolbar.setFixedWidth(width)
        win.foot.setFixedWidth(width)
        QApplication.processEvents()
        assert win.toolbar.width() == win.foot.width() == width
        for b in (win.color_dot, win.touch_btn, win.morepens, win.undo_button, win.buttons["ink"]):
            assert b.isVisible() and win.toolbar.rect().contains(b.geometry())
            assert b.width() >= 36
        assert win.prev_view.isVisible() == win.next_view.isVisible()
        for widget in (win.toolbar, win.foot):
            rects = []
            layout = widget.layout()
            for i in range(layout.count()):
                item = layout.itemAt(i).widget()
                if item and item.isVisible() and item.width():
                    assert widget.rect().contains(item.geometry()), item
                    assert all(not r.intersects(item.geometry()) for r in rects), (
                        width,
                        widget.width(),
                        item.objectName(),
                        item.geometry(),
                        rects,
                    )
                    rects.append(item.geometry())


def test_quick_pen_works_without_wheel_and_switches_cleanly(win, qtbot):
    win.set_dial_visible(False)
    wheel = win.view.wheel
    qtbot.mouseClick(win.color_dot, Qt.LeftButton)
    quick = wheel.quick
    assert quick.anchor is win.color_dot and not quick.settings.isVisible()
    assert quick.close_button.height() >= 44
    assert win.rect().contains(quick.geometry())
    quick.tools["marker"].click()
    quick.slider.setValue(120)
    assert win.view.pen_width == 12 and win.color_dot.text().strip() == "12 pt"
    assert not wheel.isVisible()
    win.new_file()
    assert wheel.quick is None
    win.buttons["ink"].click()
    assert win.view.wheel.quick.anchor is win.color_dot
    win.escape()
    assert win.view.wheel.quick is None
    win.run("finger")
    assert win.touch_btn.text() == "手指书写" and win.view.finger_ink
    win.run("finger")
    assert win.touch_btn.text() == "手指翻页" and not win.view.finger_ink


def test_home_save_never_prompts_to_open_or_writes_a_hidden_tab(win, monkeypatch):
    win.show_home()
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *_: pytest.fail("unexpected open"))
    monkeypatch.setattr(win, "save", lambda *_: pytest.fail("unexpected write"))
    win.run("save")
    win.run("as")
    assert "切换" in win.toast.text()
    win.close_all()
    win.run("save")
    assert "没有" in win.toast.text()


def test_failed_open_and_invalid_inline_leave_active_document_alone(win, monkeypatch, tmp_path):
    current = win.view
    missing = str(tmp_path / "missing.pdf")
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *_: ([missing], ""))
    monkeypatch.setattr(QMessageBox, "warning", lambda *_: None)
    assert not win.open_dialog()
    assert win.view is current
    win.new_file()
    monkeypatch.setattr(win, "apply_inline", lambda: False)
    assert win.open_file(missing) is None
    win.new_file()
    win.example()
    win.show_home()
    assert win.tabs.count() == 3 and win.tabs.currentIndex() == 2 and not win.home_button.isChecked()
    monkeypatch.setattr(win, "apply_inline", lambda: True)


def test_document_shortcuts_wrap_in_both_directions(win, qtbot):
    win.new_file()
    win.new_file()
    win.view.setFocus()
    qtbot.keyClick(win.view, Qt.Key_Tab, Qt.ControlModifier)
    assert win.tabs.currentIndex() == 1
    qtbot.keyClick(win.view, Qt.Key_Tab, Qt.ControlModifier | Qt.ShiftModifier)
    assert win.tabs.currentIndex() == 3
    win.show_home()
    win.next_tab(-1)
    assert win.tabs.currentIndex() == 3


def test_tool_search_aliases_scroll_and_no_results(win, qtbot):
    lib = panels.Library(win)
    qtbot.addWidget(lib)
    lib.show()
    qtbot.wait(25)
    lib.scroll.setValue(lib.scroll.maximum())
    for term, key in (
        ("改字", "edit_text"),
        ("粗细", "adjust"),
        ("手写", "ink"),
        ("擦除", "eraser"),
        ("手指翻页", "finger"),
        ("检索", "search"),
        ("o cr", "ocr"),
    ):
        lib.search.setText(term)
        assert not lib.empty.isVisible() and not lib.scroll.value()
        visible = [b.objectName() for _, items in lib.groups for b in items if b.isVisible()]
        assert visible[0] == key
    lib.search.setText("No-such-tool")
    lib.first_match()
    assert lib.choice is None and lib.empty.isVisible()
    lib.search.setText("钢笔设置")
    qtbot.keyClick(lib.search, Qt.Key_Return)
    assert lib.choice == "adjust"


def test_all_tool_buttons_dispatch_to_their_intended_command(win, monkeypatch, qtbot):
    import compare
    import editing
    import page_tools
    import paper

    lib = panels.Library(win)
    qtbot.addWidget(lib)
    commands = []
    for _, items in lib.groups:
        for button in items:
            lib.choice = None
            button.click()
            assert lib.choice == button.objectName()
            commands.append(lib.choice)
    assert len(commands) == len(set(commands))
    called = []
    for target, attr, key in (
        (compare, "compare", "compare"),
        (editing, "ocr", "ocr"),
        (paper, "insert_paper", "paper"),
        (window, "file_info", "metadata"),
        (page_tools, "print_pdf", "print"),
        (win, "save", "as"),
        (win, "fullscreen", "fullscreen"),
        (win, "toggle_reference", "reference"),
        (win, "show_home", "files"),
        (win.home, "choose_folder", "folder"),
        (win.home, "search", "search_files"),
        (paper, "new_notebook", "notebook"),
        (win, "adjust_pen", "adjust"),
    ):
        monkeypatch.setattr(target, attr, lambda *args, k=key: called.append(k))
    monkeypatch.setattr(win, "open_nav", lambda k: called.append(k))
    monkeypatch.setattr(page_tools, "export_pdf", lambda a, b, c, k: called.append("export:" + k))
    monkeypatch.setattr(page_tools, "organize", lambda a, b, c, k, **kw: called.append("page:" + k))
    for key in commands:
        called.clear()
        win.run(key)
        if key in panels.PENS:
            assert win.view.tool_name == key
        elif key in ("night", "spread", "finger"):
            assert getattr(win.view, "finger_ink" if key == "finger" else key)
        elif key in (
            "manage",
            "merge",
            "insert",
            "blank",
            "extract",
            "split",
            "crop",
            "rotate",
            "numbers",
            "watermark",
        ):
            assert called == ["page:" + ("right" if key == "rotate" else key)]
        elif key in ("docx", "xlsx", "pptx", "images", "textout", "compress", "encrypt", "flatten"):
            assert called == ["export:" + ("text" if key == "textout" else key)]
        else:
            assert called == [key]


def test_conflict_cancel_then_save_copy_and_reopen(win, monkeypatch, tmp_path, qtbot):
    win.recovery.enabled = True
    original, copy = tmp_path / "original.pdf", tmp_path / "copy.pdf"
    doc = win.view.doc
    doc.save(original)
    doc.annotate(0, "ink", [(50, 92), (108, 120)], (0.1, 0.4, 0.8), 2)
    with pymupdf.open() as external:
        external.new_page().insert_text((100, 100), "independent edit")
        outside = external.tobytes()
    original.write_bytes(outside)

    def click(label):
        dialog = QApplication.activeModalWidget()
        buttons = dialog.buttons()
        next(b for b in buttons if b.text() == label).click()

    QTimer.singleShot(30, lambda: click("取消"))
    assert not win.save() and doc.dirty
    drafts = win.recovery.directory
    assert len(list(drafts.glob("*.draft"))) == 1 and original.read_bytes() == outside
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(copy), ""))
    QTimer.singleShot(30, lambda: click("另存为副本"))
    assert win.save() and not doc.dirty
    assert Path(doc.path) == copy and original.read_bytes() == outside
    assert not list(drafts.glob("*.draft"))
    with pymupdf.open(copy) as pdf:
        assert pdf.page_annot_xrefs(0)


def test_recovery_failure_is_nonfatal_and_local_log_omits_private_data(win, monkeypatch):
    private = "MySecretFile.pdf"
    monkeypatch.setattr(win.recovery, "pending", Mock(side_effect=PermissionError(private)))
    for i in range(23):
        win.check_recovery()
    assert "草稿" in win.toast.text()
    events = window.QSettings().value(diagnostics.ERRORS, [], type=list)
    assert len(events) == 20 and "PermissionError" in events[0]
    assert not any(private in s or str(Path.cwd()) in s for s in events)

    def clear():
        dialog = QApplication.activeModalWidget()
        next(b for b in dialog.buttons() if b.text() == "清空记录").click()

    QTimer.singleShot(25, clear)
    diagnostics.show_diagnostics(win)
    assert not window.QSettings().contains(diagnostics.ERRORS)

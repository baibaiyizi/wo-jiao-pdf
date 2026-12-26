"""Exercise the real dashboard against an isolated local folder and settings."""

from pathlib import Path
import pytest
import pymupdf as fitz
from PySide6.QtCore import Qt, QSettings, QTimer
from PySide6.QtWidgets import QApplication, QInputDialog, QFileDialog, QMessageBox
import window, panels, dial, file_home
from file_ops import safe_name, move_path, copy_path
from recovery import Recovery


@pytest.fixture
def appwin(qtbot, tmp_path, monkeypatch):
    s = QSettings(str(tmp_path / "preferences.ini"), QSettings.IniFormat)
    for module in (window, panels, dial):
        monkeypatch.setattr(module, "QSettings", lambda: s)
    w = window.Window()
    w.recovery = Recovery(tmp_path / "recovery")
    w.setAttribute(Qt.WA_DontShowOnScreen)
    w.show()
    qtbot.wait(40)
    try:
        yield w
    finally:
        w.confirm_close = lambda i: True
        w.close()
        w.deleteLater()
        QApplication.processEvents()


def sample(path, text="example", pages=2):
    with fitz.open() as pdf:
        for n in range(pages):
            pdf.new_page().insert_text((50, 40), text + " " + str(n))
        pdf.save(path)
    return path


def test_menu_anchors_and_preview_button(appwin, tmp_path, monkeypatch, qtbot):
    w = appwin
    home = w.home
    path = sample(tmp_path / "菜单.pdf")
    w.resize(1200, 820)
    home.browse(tmp_path)
    home.select_paths([path])
    qtbot.waitUntil(lambda: home.preview.isVisible())
    home.eye.click()
    assert not home.eye.isChecked() and home.preview.isHidden()
    home.eye.click()
    assert home.eye.isChecked() and home.preview.isVisible()

    opened = []

    def record(button, menu, *, align_right=False):
        opened.append((button, align_right))

    for module in (file_home, window):
        monkeypatch.setattr(module, "popup", record)

    def check(button, right=False):
        button.click()
        assert opened == [(button, right)]
        opened.clear()

    check(w.top_actions[-1], True)
    check(w.file_button)
    check(home.options, True)
    check(home.buttons["more"])
    check(home.new)
    w.open_file(str(path))
    check(w.new_button)
    check(w.top_actions[-1], True)
    check(w.top_actions[2], True)


def test_edit_from_file_manager_and_tools_search(appwin, tmp_path):
    path = sample(tmp_path / "正文.pdf")
    home = appwin.home
    home.browse(tmp_path)
    home.select_paths([path])
    home.perform("edit_text")
    assert Path(appwin.view.doc.path) == path
    assert appwin.view.tool_name == "edit_text" and appwin.edit_button.isChecked()
    appwin.escape()
    assert appwin.view.tool_name == "select"
    tools = panels.Library(appwin)
    for term in ("修改PDF文字", "编辑文字", "修改原文"):
        tools.search.setText(term)
        found = [b.text() for _, group in tools.groups for b in group if not b.isHidden()]
        assert "编辑原文" in found
    tools.deleteLater()


def test_folders_filter_preview_and_star(appwin, tmp_path, qtbot, monkeypatch):
    w = appwin
    home = w.home
    pdf = sample(tmp_path / "电子文档 01.PDF")
    other = sample(tmp_path / "会议记录.pdf", pages=5)
    (tmp_path / "other.txt").write_text("leave this alone")
    (tmp_path / "子目录").mkdir()
    home.browse(tmp_path)
    assert home.mode == "local" and len(home.rows) == 3
    home.query.setText("电子 01")
    assert len(home.filtered) == 1
    item = home.files.topLevelItem(0)
    qtbot.mouseClick(home.files.viewport(), Qt.LeftButton, pos=home.files.visualItemRect(item).center())
    qtbot.waitUntil(
        lambda: home.preview.image.pixmap() is not None and not home.preview.image.pixmap().isNull()
    )
    assert home.preview.page.text().split() == ["1", "/", "2"]
    home.preview.next.click()
    assert home.preview.index == 1
    home.buttons["star"].click()
    home.pin.click()
    home.show_mode("favorites")
    assert {r.path for r in home.filtered} == {pdf, tmp_path}
    home.select_paths([pdf])
    qtbot.wait(180)
    home.preview.next.click()
    home.preview.enter.click()
    assert Path(w.view.doc.path) == pdf and w.view.current == 1
    w.show_home()
    home.show_mode("opened")
    assert [r.view for r in home.filtered] == [w.stack.widget(1)]
    home.show_mode("local")
    home.order.setCurrentIndex(5)
    assert home.filtered[1].path == other
    home.browse(tmp_path / "子目录")
    home.travel(-1)
    assert home.folder == tmp_path
    home.travel(1)
    assert home.folder == tmp_path / "子目录"
    home.parent_folder()
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **kw: ("新目录", True))
    home.mkdir.click()
    assert (tmp_path / "新目录").is_dir()
    qtbot.waitUntil(lambda: any(r.path == tmp_path / "新目录" for r in home.filtered))
    assert (tmp_path / "other.txt").read_text() == "leave this alone"


def test_dirty_open_rename_move_save_and_bookmark(appwin, tmp_path, monkeypatch):
    w = appwin
    home = w.home
    path = sample(tmp_path / "原件.pdf")
    v = w.open_file(path)
    v.jump(1)
    w.keep_position(v)
    v.doc.annotate(1, "ink", [(10, 10), (50, 90)], (0, 0, 1), 2)
    v.changed_page(1)
    w.locate_tab(path)
    home.toggle_star([path])
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **kw: ("已改名", True))
    home.perform("rename")
    renamed = tmp_path / "已改名.pdf"
    assert renamed.exists() and not path.exists()
    assert Path(v.doc.path) == renamed and v.doc.dirty
    assert home.selected()[0].path == renamed
    assert "已改名.pdf" in w.tabs.tabText(1)
    dst = tmp_path / "目标"
    dst.mkdir()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **kw: str(dst))
    home.perform("move")
    target = dst / renamed.name
    assert target.exists() and not renamed.exists()
    assert w.recent() == [str(target)] and home.favorites() == [target]
    assert home.prefs.value("locations")[str(target)] == 1
    assert w.open_file(target) is v and w.stack.count() == 2
    assert w.save() and not v.doc.dirty
    with fitz.open(target) as saved:
        assert len(saved.page_annot_xrefs(1)) == 1
    w.close_tab(1)
    w.reopen_closed()
    assert w.view.current == 1 and w.view.doc.path == str(target)


def test_conflicts_and_changed_file(appwin, tmp_path, monkeypatch):
    first = sample(tmp_path / "original.pdf")
    second = sample(tmp_path / "exists.pdf", text="different")
    contents = second.read_bytes()
    with pytest.raises(FileExistsError):
        move_path(first, second)
    assert first.exists() and second.read_bytes() == contents
    assert copy_path(first, tmp_path).name == "original - 副本.pdf"
    assert copy_path(first, tmp_path).name == "original - 副本 (2).pdf"
    v = appwin.open_file(first)
    first.write_bytes(contents)
    with pytest.raises(OSError):
        move_path(first, tmp_path / "moved.pdf", v.doc)
    assert first.exists() and v.doc.path == str(first)
    assert not (tmp_path / "moved.pdf").exists()


@pytest.mark.parametrize("invalid", ["..", "NUL", "CON.pdf", "a/b", "a\\b", "C:1", "?", "a.", ".pdf", ""])
def test_file_name(invalid):
    with pytest.raises(ValueError):
        safe_name(invalid, pdf=True)


def test_multiselect_copy_and_merge(appwin, tmp_path, monkeypatch, qtbot):
    h = appwin.home
    paths = [sample(tmp_path / "A.pdf", "part A", 1), sample(tmp_path / "B.pdf", "part B", 2)]
    out = tmp_path / "combined.pdf"
    copies = tmp_path / "copies"
    copies.mkdir()
    h.browse(tmp_path)
    h.multi.click()
    for i in (1, 2):
        item = h.files.topLevelItem(i)
        qtbot.mouseClick(h.files.viewport(), Qt.LeftButton, pos=h.files.visualItemRect(item).center())
    assert len(h.selected()) == 2 and h.buttons["merge"].isVisible()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **kw: str(copies))
    h.buttons["copy"].click()
    assert all((copies / p.name).read_bytes() == p.read_bytes() for p in paths)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(out), ""))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: pytest.fail(str(a)))
    QTimer.singleShot(40, lambda: QApplication.activeModalWidget().accept())
    h.buttons["merge"].click()
    assert appwin.view.doc.path == str(out)
    with fitz.open(out) as pdf:
        assert len(pdf) == 3 and "part A" in pdf[0].get_text() and "part B" in pdf[2].get_text()


def test_history_not_deletion_and_recycle_gate(appwin, tmp_path, monkeypatch):
    h = appwin.home
    p = sample(tmp_path / "保留.pdf")
    appwin.open_file(p)
    appwin.show_home()
    h.select_paths([p])
    calls = []
    monkeypatch.setattr(file_home, "trash", calls.append)
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.Yes)
    h.perform("trash")
    assert not calls and p.exists()
    h.perform("forget")
    assert p.exists() and appwin.recent() == []
    appwin.close_tab(1)
    h.browse(tmp_path)
    h.select_paths([p])
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.No)
    h.perform("trash")
    assert not calls
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.Yes)
    h.perform("trash")
    assert calls == [p] and p.exists()


def test_cross_file_landing_resume_and_dirty_drafts(appwin, tmp_path, qtbot, monkeypatch):
    p = sample(tmp_path / "reports.pdf", pages=12)
    w = appwin
    w.open_hit(str(p), 8, "example")
    qtbot.waitUntil(lambda: w.panel.results.currentRow() == 8)
    assert w.view.current == 8
    w.close_nav()
    v = w.view
    v.doc.annotate(0, "ink", [(1, 1), (10, 10)], (1, 0, 0), 1)
    v.changed_page(0)
    w.sync_drafts()
    assert len(list(w.recovery.directory.glob("*.draft"))) == 1
    w.history(False)
    assert not list(w.recovery.directory.glob("*.draft"))
    w.history(True)
    w.sync_drafts()
    assert w.save()
    assert not list(w.recovery.directory.glob("*.draft"))
    w.home.prefs.setValue("last_session", [str(p), str(tmp_path / "gone.pdf")])
    w.close_all()
    w.restore_session()
    assert w.view.doc.path == str(p) and w.stack.count() == 2


def test_local_search_real_dialog_to_reader(appwin, qtbot, monkeypatch, tmp_path):
    import folder_search

    w = appwin
    target = sample(tmp_path / "会议.pdf", pages=6)
    sample(tmp_path / "other.pdf", "not requested")
    w.home.browse(tmp_path)

    def use_results(dialog):
        dialog.show()
        dialog.query.setText("example")
        dialog.run.click()
        qtbot.waitUntil(lambda: not dialog.timer.isActive())
        assert dialog.results.topLevelItemCount() == 6
        dialog.choose(dialog.results.topLevelItem(4))
        return dialog.result()

    monkeypatch.setattr(folder_search.SearchDialog, "exec", use_results)
    w.home.find.click()
    qtbot.waitUntil(lambda: w.panel.results.currentRow() == 4)
    assert Path(w.view.doc.path) == target and w.view.current == 4
    assert w.view.search_focus[0] == 4


def test_notebook_and_lasso_from_toolbar(appwin, qtbot, monkeypatch):
    import paper
    from PySide6.QtWidgets import QDialog

    w = appwin

    def choose(dlg):
        next(b for b in dlg.patterns.buttons() if b.text() == "横线").click()
        dlg.count.setValue(2)
        return QDialog.Accepted

    monkeypatch.setattr(paper._PaperDialog, "exec", choose)
    w.home.shortcuts[0].click()
    v = w.view
    assert v.doc.dirty and len(v.dims) == 2
    w.run("paper")
    assert len(v.dims) == 4 and v.current == 1
    w.history(False)
    assert len(v.dims) == 2
    v.jump(0)
    v.doc.annotate(0, "ink", [(60, 60), (100, 90)], (0, 0.2, 0.6), 3)
    v.changed_page(0)
    w.buttons["lasso"].click()
    assert v.tool_name == "lasso"
    pts = [(30, 30), (160, 30), (160, 120), (30, 120), (30, 30)]
    v._begin(v.from_pdf(0, pts[0]), "lasso")
    for pt in pts[1:]:
        v._move(v.from_pdf(0, pt))
    v._finish(v.from_pdf(0, pts[0]))
    assert v.ink_selection
    qtbot.keyClick(v, Qt.Key_C, Qt.ControlModifier)
    v.jump(1)
    qtbot.keyClick(v, Qt.Key_V, Qt.ControlModifier)
    assert v.doc.pdf.page_annot_xrefs(1)


def test_recovery_dialog_and_save_all(appwin, tmp_path, monkeypatch):
    from document import Document

    w = appwin
    p = sample(tmp_path / "original.pdf")
    original = p.read_bytes()
    doc = Document(p)
    doc.annotate(0, "ink", [(40, 90), (125, 90)], (0.2, 0.2, 0.8), 4)
    previous = Recovery(w.recovery.directory)
    assert previous.sync(doc)
    previous.release(doc)
    doc.close()

    def restore():
        dlg = QApplication.activeModalWidget()
        dlg.defaultButton().click()

    QTimer.singleShot(35, restore)
    w.check_recovery()
    assert w.view.doc.dirty and w.view.doc.path is None
    target = tmp_path / "rescued.pdf"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **kw: (str(target), ""))
    w.save_all()
    assert not w.view.doc.dirty and p.read_bytes() == original
    assert not list(w.recovery.directory.glob("*.draft"))
    with fitz.open(target) as restored:
        assert restored.page_annot_xrefs(0)


def test_star_column_and_watcher(appwin, tmp_path, qtbot):
    w = appwin
    h = w.home
    h.browse(tmp_path)
    p = sample(tmp_path / "新文件.pdf")
    qtbot.waitUntil(lambda: any(r.path == p for r in h.rows), timeout=4000)
    item = h.files.topLevelItem(0)
    point = h.files.visualItemRect(item).center()
    point.setX(h.files.columnViewportPosition(4) + 18)
    qtbot.mouseClick(h.files.viewport(), Qt.LeftButton, pos=point)
    assert h.favorites() == [p]
    qtbot.keyClick(h.files, Qt.Key_D, Qt.ControlModifier)
    assert (tmp_path / "新文件 - 副本.pdf").is_file()
    h.show_mode("favorites")
    assert len(h.rows) == 1

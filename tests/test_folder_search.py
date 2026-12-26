import os

import pymupdf as fitz
from PySide6.QtCore import Qt

import folder_search as search


def make_pdf(path, *texts, **options):
    with fitz.open() as pdf:
        for text in texts:
            page = pdf.new_page()
            if text:
                page.insert_text((40, 70), text, fontname="helv" if text.isascii() else "china-s")
        pdf.save(path, **options)
    return path


def collect(source, term, recursive=False):
    progress = search.Progress()
    hits = [hit for hit in search.scan(source, recursive, term, progress) if hit]
    return hits, progress


def test_scope_unicode_and_snippets(tmp_path):
    first = make_pdf(tmp_path / "论文.PDF", "", "摘要：中文检索，中文排版。", "Chapter 8")
    sub = tmp_path / "资料"
    sub.mkdir()
    other = make_pdf(sub / first.name, "中文目录")
    (sub / "说明.txt").write_text("中文", encoding="utf8")
    hits, stats = collect(tmp_path, "中文")
    assert hits == [(first, 1, "摘要：中文检索，中文排版。")]
    assert stats == search.Progress(files=1, pages=3, matches=1)
    hits, stats = collect(tmp_path, "中文", recursive=True)
    assert {h[0] for h in hits} == {first, other}
    assert stats.matches == 2
    assert collect([other, other], "中文")[0] == [(other, 0, "中文目录")]
    assert collect([first], "chapter")[0] == [(first, 2, "Chapter 8")]


def test_skips_unreadable_and_locked_documents(tmp_path):
    broken = tmp_path / "invalid.pdf"
    broken.write_bytes(b"not a PDF file")
    options = dict(encryption=fitz.PDF_ENCRYPT_AES_256, owner_pw="owner")
    restricted = make_pdf(tmp_path / "restricted.pdf", "match", **options)
    locked = make_pdf(tmp_path / "locked.pdf", "match", user_pw="password", **options)
    readable = make_pdf(tmp_path / "ok.pdf", "match")
    hits, stats = collect([broken, restricted, locked, tmp_path / "missing.pdf", readable], "match")
    assert hits == [(readable, 0, "match")]
    assert stats == search.Progress(files=5, pages=1, matches=1, unreadable=2, encrypted=2)
    assert "加密" in stats.summary() and "无法读取" in stats.summary()
    assert collect(tmp_path / "missing_folder", "any")[1].unreadable == 1


def test_does_not_traverse_directory_links(tmp_path):
    folder = tmp_path / "scope"
    folder.mkdir()
    outside = tmp_path / "other"
    outside.mkdir()
    make_pdf(outside / "outside.pdf", "outside")
    link = folder / "junction"
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(outside), str(link))
    else:
        link.symlink_to(outside, target_is_directory=True)
    try:
        for source in (folder, link, [link / "outside.pdf"]):
            hits, progress = collect(source, "outside", recursive=True)
            assert not hits
            assert progress.links == 1 and progress.files == 0
    finally:
        if link.is_junction():
            link.rmdir()
        else:
            link.unlink()


def test_stop_and_close_release_active_file(qtbot, tmp_path, monkeypatch):
    file = make_pdf(tmp_path / "book.pdf", *(["test"] * 12))
    original = fitz.open
    opened = []

    def track(*args, **kwargs):
        doc = original(*args, **kwargs)
        opened.append(doc)
        return doc

    monkeypatch.setattr(fitz, "open", track)
    dlg = search.SearchDialog(None, tmp_path)
    qtbot.addWidget(dlg)
    dlg.query.setText("test")
    for attempt in range(2):
        dlg.run.click()
        assert dlg.timer.isActive() and not dlg.query.isEnabled()
        assert next(dlg.steps) == (file, 0, "test")
        assert not opened[-1].is_closed
        if attempt == 0:
            dlg.run.click()
            assert "已停止" in dlg.status.text()
            assert dlg.query.isEnabled()
        else:
            dlg.reject()
        assert not dlg.timer.isActive() and opened[-1].is_closed


def test_keyboard_search_and_double_click_open(qtbot, tmp_path, monkeypatch):
    file = make_pdf(tmp_path / "中文.pdf", "序言", "第二页正文")
    calls = []

    def interact(dlg):
        dlg.show()
        assert not dlg.recursive.isVisible()
        dlg.query.setText(" 正文 ")
        qtbot.keyClick(dlg.query, Qt.Key_Return)
        qtbot.waitUntil(lambda: not dlg.timer.isActive())
        assert "已完成" in dlg.status.text()
        row = dlg.results.topLevelItem(0)
        assert [row.text(n) for n in range(3)] == ["中文.pdf", "2", "第二页正文"]
        dlg.query.setText("尚未提交的新条件")
        point = dlg.results.visualItemRect(row).center()
        qtbot.mouseClick(dlg.results.viewport(), Qt.LeftButton, pos=point)
        qtbot.mouseDClick(dlg.results.viewport(), Qt.LeftButton, pos=point)
        assert not dlg.isVisible()
        return dlg.result()

    monkeypatch.setattr(search.SearchDialog, "exec", interact)
    search.search_files(None, [file], lambda *args: calls.append(args))
    assert calls == [(str(file), 1, "正文")]

"""Exercise annotation review with real PDF objects and an isolated desktop shell."""

import base64
import io
import re
from time import perf_counter

import pymupdf as fitz
import pytest
from PIL import Image, ImageChops
from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QFileDialog

import dial
import panels
import review
import window


def _ink(page, y, color=(0, 0, 1), comment=""):
    a = page.add_ink_annot([[(36, y), (60, y + 4), (92, y)]])
    a.set_colors(stroke=color)
    a.set_info(content=comment, title="林")
    a.set_border(width=2)
    a.update()


def sample(path, strokes=4, **options):
    with fitz.open() as pdf:
        p = pdf.new_page()
        p.insert_text((45, 80), "视觉设计的原则", fontname="china-s")
        a = p.add_highlight_annot(p.search_for("视觉设计"))
        a.set_info(title="Ann", content="重点练习")
        a.update()
        p.add_freetext_annot((40, 67, 140, 88), "Secret", text_color=(1, 0, 0))
        p.add_text_annot((45, 70), "回顾第一章")
        for i in range(strokes):
            _ink(p, 120 + 5 * (i % 100))
        _ink(p, 120, color=(1, 0, 0))
        _ink(p, 126, comment="留作业")
        p.set_rotation(90)
        pdf.new_page()
        p = pdf.new_page()
        p.insert_text((40, 80), "Read this passage")
        p.add_underline_annot(p.search_for("passage"))
        p.add_text_annot((40, 72), "<script>unsafe()</script>")
        pdf.save(path, **options)


@pytest.fixture
def shell(qtbot, tmp_path, monkeypatch):
    prefs = QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat)
    for module in (window, panels, dial):
        monkeypatch.setattr(module, "QSettings", lambda: prefs)
    w = window.Window()
    w.setAttribute(Qt.WA_DontShowOnScreen)
    w.resize(1000, 740)
    w.show()
    path = tmp_path / "回顾.pdf"
    sample(path)
    w.open_file(path)
    w.open_nav("notes")
    qtbot.waitUntil(lambda: not w.panel.timer.isActive())
    try:
        yield w
    finally:
        w.confirm_close = lambda _: True
        w.close()
        w.deleteLater()


def choose(box, value):
    i = box.findData(value)
    assert i != -1
    box.setCurrentIndex(i)


def test_filters_narrow_panel_and_jump(shell, qtbot):
    p = shell.panel
    r = p.review
    shell.split.setSizes([210, 730])
    assert len(p.items) == 11 and r.list.count() == 8
    assert all(b.width() >= 70 for b in (r.page, r.kind, r.color))
    choose(r.page, 0)
    choose(r.kind, "Highlight")
    choose(r.color, "#FFFF00")
    for key in ("ann", "重点", "视觉"):
        r.query.setText(key)
        assert len(r.groups) == 1 and r.groups[0][0].kind == "Highlight"
    n = r.groups[0][0]
    assert n.excerpt == "摘录  视觉设计"
    assert "Secret" not in n.text
    r.query.setText("不存在")
    assert r.list.count() == 0 and not p.bottom.isEnabled()
    r.clear.click()
    assert len(r.groups) == 8
    choose(r.kind, "FreeText")
    assert r.groups[0][0].color == "#FF0000"
    r.reset()
    choose(r.page, 2)
    r.query.setText("passage")
    assert r.list.count() == 2
    qtbot.mouseClick(r.list.viewport(), Qt.LeftButton, pos=r.list.visualItemRect(r.list.item(0)).center())
    assert shell.view.current == 2 and shell.view.selected == (2, r.groups[0][0].xref)
    assert "passage" in r.body.toPlainText()
    choose(r.page, -1)
    shell.view.jump(0)
    qtbot.waitUntil(lambda: not r.groups)
    r.clear.click()
    assert r.list.count() == 8


def test_grouped_ink_and_filtered_html(shell, qtbot, tmp_path, monkeypatch):
    r = shell.panel.review
    choose(r.kind, "Ink")
    choose(r.color, "#0000FF")
    assert [len(group) for group in r.groups] == [4, 1]
    assert "5 条" in shell.panel.bottom.text()
    report = tmp_path / "result.html"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(report), ""))
    shell.panel.bottom.click()
    html = report.read_text(encoding="utf8")
    assert html.count("<article>") == 2
    assert "手写 4 笔" in html and "留作业" in html and "#0000FF" in html
    assert "Secret" not in html and "重点" not in html and "#FF0000" not in html
    payload = re.findall('base64,([^"]+)', html)
    assert len(payload) == 2
    picture = QImage.fromData(base64.b64decode(payload[0]))
    assert not picture.isNull() and picture.height() > picture.width()
    # Color-managed builds can convert RGB primaries to a different profile.
    colors = [picture.pixelColor(x, y) for x in range(picture.width()) for y in range(picture.height())]
    assert any(c.blue() - c.red() > 70 for c in colors)
    assert not any(c.red() - c.blue() > 70 for c in colors)
    r.list.setCurrentRow(0)
    assert r.preview.isVisible() and not r.preview.pixmap().isNull()
    shell.panel.edit_note(r.list.item(0))
    assert r.list.count() == 5 and not r.combine.isChecked()
    assert shell.view.selected[1] == r.groups[0][0].xref
    assert not shell.view.doc.dirty


def test_markdown_and_safe_report(shell, tmp_path, monkeypatch):
    r = shell.panel.review
    path = tmp_path / "result.md"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(path), ""))
    r.query.setText("ann")
    shell.panel.bottom.click()
    output = path.read_text(encoding="utf8")
    assert "重点练习" in output and "视觉设计" in output and "第 1 页" in output
    assert "手写" not in output and "Secret" not in output
    path = tmp_path / "result.html"
    r.query.setText("unsafe")
    shell.panel.bottom.click()
    output = path.read_text(encoding="utf8")
    assert "<script>" not in output and "&lt;script&gt;" in output
    assert "第 3 页" in output and "第 1 页" not in output


def test_refresh_only_changed_page_and_clear_on_detach(shell, qtbot, monkeypatch):
    p = shell.panel
    r = p.review
    choose(r.kind, "Text")
    called = []
    read = review._read_page

    def track(page, can_copy):
        called.append(page.number)
        yield from read(page, can_copy)

    monkeypatch.setattr(review, "_read_page", track)
    doc = shell.view.doc
    doc.annotate(1, "note", [(30, 50)], (0, 1, 0), 1, 1, text="新任务")
    shell.view.changed_page(1)
    assert not p.bottom.isEnabled()
    qtbot.waitUntil(lambda: not p.timer.isActive() and not p.delay.isActive())
    assert called == [1] and r.kind.currentData() == "Text"
    assert len(r.groups) == 3
    r.query.setText("新任务")
    assert r.groups[0][0].page == 1
    shell.close_nav()
    assert not r.pages and not r.groups and not r.records and not r.query.text()
    shell.open_nav("notes")
    qtbot.waitUntil(lambda: not p.timer.isActive())
    assert r.kind.currentIndex() == 0 and len(p.items) == 12


def test_delete_last_match_never_broadens_export(shell, qtbot):
    p = shell.panel
    r = p.review
    choose(r.kind, "Underline")
    n = r.groups[0][0]
    shell.view.doc.remove_annot(n.page, n.xref)
    shell.view.changed_page(n.page)
    qtbot.waitUntil(lambda: not p.delay.isActive() and not p.timer.isActive())
    assert not r.groups and not p.bottom.isEnabled()
    assert r.kind.currentData() == "Underline"
    r.clear.click()
    assert len(r.groups) == 7 and p.bottom.isEnabled()


def test_read_permission_and_empty_document(shell, qtbot, tmp_path, monkeypatch):
    path = tmp_path / "limited.pdf"
    sample(path, encryption=fitz.PDF_ENCRYPT_AES_256, owner_pw="owner", permissions=fitz.PDF_PERM_PRINT)
    shell.open_file(path)
    shell.open_nav("notes")
    qtbot.waitUntil(lambda: not shell.panel.timer.isActive())
    r = shell.panel.review
    assert not shell.view.doc.allowed(fitz.PDF_PERM_COPY)
    assert not any(n.excerpt for n in r.records)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: pytest.fail("Export not permitted"))
    shell.panel.bottom.click()
    shell.new_file()
    shell.open_nav("notes")
    qtbot.waitUntil(lambda: not shell.panel.timer.isActive())
    assert not r.records and r.empty.isVisible() and not shell.panel.bottom.isEnabled()


def test_many_strokes_yield_and_filter_without_rescan(shell, qtbot, tmp_path, monkeypatch):
    path = tmp_path / "many.pdf"
    sample(path, strokes=1200)
    shell.open_file(path)
    start = perf_counter()
    shell.open_nav("notes")
    p = shell.panel
    p.scan()
    assert p.timer.isActive()
    qtbot.waitUntil(lambda: not p.timer.isActive(), timeout=10000)
    elapsed = perf_counter() - start
    r = p.review
    assert len(p.items) == 1207 and r.list.count() == 8
    start = perf_counter()
    r.query.setText("重点")
    assert r.list.count() == 1 and not p.timer.isActive()
    print(f"1207 annotations to 8 rows in {elapsed:.3f}s, filtered in {perf_counter() - start:.4f}s")
    r.reset()
    choose(r.kind, "Ink")
    choose(r.color, "#0000FF")
    target = tmp_path / "many.html"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(target), ""))
    start = perf_counter()
    p.bottom.click()
    print(f"1201 matching ink annotations exported in {perf_counter() - start:.3f}s")
    html = target.read_text(encoding="utf8")
    assert "手写 1200 笔" in html and "Secret" not in html and "#FF0000" not in html
    payload = re.findall('base64,([^"]+)', html)
    assert len(payload) == 2
    with Image.open(io.BytesIO(base64.b64decode(payload[0]))) as img:
        red, _, blue = img.convert("RGB").split()
        assert ImageChops.subtract(red, blue).getextrema()[1] < 30
        assert ImageChops.subtract(blue, red).getextrema()[1] > 70
    p.restart()
    p.scan()
    assert p.timer.isActive()
    shell.view.doc.annotate(0, "note", [(25, 25)], (1, 0, 0), 1, 1, text="修改中")
    shell.view.changed_page(0)
    qtbot.waitUntil(lambda: not p.delay.isActive() and not p.timer.isActive(), timeout=10000)
    assert len(p.items) == 1208
    assert any(n.comment == "修改中" for n in r.records)

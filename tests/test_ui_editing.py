"""Drive the real desktop window, its modal dialogs and the PDF viewport."""

import os
from contextlib import contextmanager
from zipfile import ZipFile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf as fitz
import pytest
from PySide6.QtCore import QPoint, QSettings, Qt, QTimer
from PySide6.QtGui import QInputDevice, QInputMethodEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QInputDialog,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressDialog,
    QTabWidget,
)

import panels
import window


@pytest.fixture
def editor(qapp, qtbot, tmp_path, monkeypatch):
    prefs = QSettings(str(tmp_path / "session.ini"), QSettings.Format.IniFormat)
    for module in (panels, window):
        monkeypatch.setattr(module, "QSettings", lambda: prefs)
    path = tmp_path / "原件.pdf"
    with fitz.open() as document:
        page = document.new_page(width=612, height=792)
        page.insert_text((55, 65), "Original title", fontsize=18)
        page.insert_text((55, 112), "Internal number 1234", fontsize=14)
        page.insert_text((340, 112), "Keep this line", fontsize=14)
        document.new_page().insert_text((55, 65), "Second page")
        document.save(path)
    shell = window.Window()
    # Touch injection requires an exposed QWindow, including on the offscreen plugin.
    shell.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, qapp.platformName() != "offscreen")
    shell.resize(1150, 850)
    shell.show()
    shell.open_file(str(path))
    qtbot.waitUntil(lambda: shell.view is not None and shell.view.viewport().width() > 500)
    QApplication.processEvents()
    assert shell.recent() == [str(path)]
    try:
        yield shell
    finally:
        # A failed assertion must not leave an interactive unsaved-file prompt.
        if shell.inline:
            shell.inline.discard()
        shell.confirm_close = lambda _index: True
        shell.close()
        shell.deleteLater()
        QApplication.processEvents()


@contextmanager
def _modal(*actions):
    """Drive blocking dialogs from their own event loops, even under pytest-qt."""
    remaining = list(actions)
    errors = []
    timer = QTimer()

    def visit():
        dialog = QApplication.activeModalWidget()
        if not isinstance(dialog, QDialog) or isinstance(dialog, QProgressDialog):
            return
        try:
            assert remaining, f"Unexpected modal dialog: {dialog.windowTitle()}"
            callback = remaining.pop(0)
            callback(dialog)
        except BaseException as exc:
            errors.append(exc)
            dialog.reject()

    timer.timeout.connect(visit)
    timer.start(5)
    try:
        yield
    finally:
        timer.stop()
    if errors:
        raise errors[0]
    assert not remaining, "Expected dialog was never opened"


def _drag(shell, action, start, end=None):
    shell.run(action)
    pane = shell.view
    assert pane.tool_name == action
    viewport = pane.viewport()
    a = pane.from_pdf(0, start).toPoint()
    b = pane.from_pdf(0, end or start).toPoint()
    assert viewport.rect().contains(a) and viewport.rect().contains(b)
    QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=a)
    if end:
        QTest.mouseMove(viewport, (a + b) / 2)
        QTest.mouseMove(viewport, b)
    QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=b)
    QApplication.processEvents()


def _confirm(dialog, button=QMessageBox.StandardButton.Ok):
    assert isinstance(dialog, QMessageBox), dialog.windowTitle()
    QTest.mouseClick(dialog.button(button), Qt.MouseButton.LeftButton)


def _save_as(shell, monkeypatch, path):
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(path), ""))
    with _modal():
        shell.run("as")
    assert path.is_file()
    assert not shell.view.doc.dirty


def test_toolbar_edit_original_and_save(editor, tmp_path):
    button = editor.edit_button
    view = editor.view
    assert button.isVisible() and button.isEnabled() and button.text().strip() == "编辑原文"
    QTest.mouseClick(button, Qt.LeftButton)
    assert view.tool_name == "edit_text" and button.isChecked()
    assert button.text().strip() == "结束编辑"

    QTest.mouseClick(view.viewport(), Qt.LeftButton, pos=view.from_pdf(0, (80, 61)).toPoint())
    area = editor.inline
    assert isinstance(area, QPlainTextEdit) and area.parentWidget() is view.viewport()
    assert area.isVisible() and not QApplication.activeModalWidget()
    assert area.toPlainText() == "Original title" and area.textCursor().position() == 3
    QTest.keyClick(area, Qt.Key_A, Qt.ControlModifier)
    assert area.textCursor().selectedText() == "Original title"
    area.insertPlainText("修订后的标题")
    QTest.keyClick(area, Qt.Key_Return)
    assert editor.inline is None
    assert view.doc.dirty and view.doc.can_undo
    assert view.tool_name == "edit_text" and button.isChecked()
    QTest.mouseClick(button, Qt.LeftButton)
    assert view.tool_name == "select" and not button.isChecked()
    with _modal():
        QTest.mouseClick(editor.top_actions[0], Qt.LeftButton)
    assert not view.doc.dirty
    with fitz.open(tmp_path / "原件.pdf") as saved:
        assert saved[0].search_for("修订后的标题") and not saved[0].search_for("Original title")
        assert saved[0].search_for("Internal number 1234")
        assert not saved.page_annot_xrefs(0)
        assert saved[1].get_text().strip() == "Second page"


def test_inline_touch_ime_and_ctrl_s(editor, tmp_path):
    view = editor.view
    view.doc.pdf[0].insert_text((55, 160), "待审核稿", fontname="china-s", fontsize=16)
    view.invalidate(0)
    editor.edit_button.click()
    device = QTest.createTouchDevice(QInputDevice.DeviceType.TouchScreen)
    p = view.from_pdf(0, (86, 154)).toPoint()
    screen = view.viewport()
    QTest.touchEvent(screen, device).press(0, p, screen).commit()
    QTest.touchEvent(screen, device).release(0, p, screen).commit()
    QApplication.processEvents()
    area = editor.inline
    assert area.isVisible() and area.textCursor().position() == 2
    QTest.keyClick(area, Qt.Key_Delete)
    ime = QInputMethodEvent()
    ime.setCommitString("定")
    QApplication.sendEvent(area, ime)
    assert area.toPlainText() == "待审定稿"
    QTest.keyClick(area, Qt.Key_Z, Qt.ControlModifier)
    assert area.toPlainText() != "待审定稿"
    QTest.keyClick(area, Qt.Key_Y, Qt.ControlModifier)
    assert area.toPlainText() == "待审定稿"
    with _modal():
        QTest.keyClick(area, Qt.Key_S, Qt.ControlModifier)
    assert editor.inline is None and not view.doc.dirty
    with fitz.open(tmp_path / "原件.pdf") as saved:
        assert saved[0].search_for("待审定稿") and not saved[0].search_for("待审核稿")
        assert not saved.page_annot_xrefs(0)


def test_invalid_text_stays_editable_and_blocks_save_and_tab_change(editor, tmp_path):
    source = tmp_path / "原件.pdf"
    before = source.read_bytes()
    view = editor.view
    page = view.doc.pdf[0]
    _drag(editor, "edit_text", (80, 61))
    area = editor.inline
    area.setPlainText("修订" * 150)
    assert not area.submit.isEnabled() and area.hint.isVisible() and "容不下" in area.hint.text()
    assert not editor.save()
    assert not editor.close()
    editor.tabs.setCurrentIndex(0)
    assert editor.view is view and editor.tabs.currentIndex() == 1
    assert not view.doc.dirty and page.search_for("Original title")
    assert editor.inline is area and area.toPlainText() == "修订" * 150
    assert source.read_bytes() == before
    area.setPlainText("修订")
    assert area.submit.isEnabled()
    editor.tabs.setCurrentIndex(0)
    assert editor.inline is None and view.doc.dirty and view.doc.pdf[0].search_for("修订")
    assert source.read_bytes() == before


def test_inline_tracks_zoom_and_click_another_line(editor):
    view = editor.view
    _drag(editor, "edit_text", (80, 61))
    area = editor.inline
    QTest.keyClicks(area, "x")
    original_height = area.height()
    view.set_zoom(view.zoom * 1.2, view.from_pdf(0, (80, 61)))
    QApplication.processEvents()
    assert area.height() > original_height and area.textCursor().position() == 4
    assert area.geometry().contains(view.from_pdf(0, (80, 61)).toPoint())
    assert view.viewport().rect().contains(area.tools.geometry())
    QTest.mouseClick(view.viewport(), Qt.LeftButton, pos=view.from_pdf(0, (70, 110)).toPoint())
    assert editor.inline is not area and editor.inline.toPlainText() == "Internal number 1234"
    assert view.doc.pdf[0].search_for("Orixginal title")
    QTest.mouseClick(editor.inline.cancel, Qt.LeftButton)
    assert editor.inline is None
    with _modal():
        QTest.mouseClick(view.viewport(), Qt.LeftButton, pos=view.from_pdf(0, (180, 172)).toPoint())
    assert editor.inline is None


def test_inline_partial_warns_before_shrinking(editor):
    view = editor.view
    rect = view.doc.pdf[0].search_for("23")[0]
    y = (rect.y0 + rect.y1) / 2
    _drag(editor, "edit_text", (rect.x0 + 1, y), (rect.x1 - 1, y))
    area = editor.inline
    assert area.textCursor().selectedText() == "23"
    QTest.keyClicks(area, "789")
    assert area.hint.isVisible() and "缩小" in area.hint.text()
    assert 6 < area.actual < area.points.value()
    QTest.keyClick(area, Qt.Key_Return)
    assert view.doc.pdf[0].search_for("17894")


def test_toolbar_replaces_only_dragged_characters(editor, tmp_path, monkeypatch):
    source = tmp_path / "原件.pdf"
    original = source.read_bytes()
    view = editor.view
    rect = view.doc.pdf[0].search_for("23")[0]
    right = view.doc.pdf[0].search_for("4")[0]
    y = (rect.y0 + rect.y1) / 2
    _drag(editor, "select", (rect.x0 + 1, y), (rect.x1 - 1, y))
    assert view.selection[2] == "23"

    QTest.mouseClick(editor.edit_button, Qt.LeftButton)
    area = editor.inline
    assert area.toPlainText() == area.textCursor().selectedText() == "23"
    QTest.keyClicks(area, "89")
    QTest.mouseClick(area.submit, Qt.LeftButton)
    assert view.selection is None and view.doc.dirty
    assert view.doc.pdf[0].search_for("89")
    QTest.mouseClick(editor.undo_button, Qt.LeftButton)
    assert view.doc.pdf[0].search_for("1234") and not view.doc.dirty
    QTest.mouseClick(editor.redo_button, Qt.LeftButton)
    target = tmp_path / "局部修订.pdf"
    _save_as(editor, monkeypatch, target)
    with fitz.open(target) as saved:
        page = saved[0]
        assert page.search_for("Internal number 1") and not page.search_for("23")
        assert page.search_for("89")[0].x0 == pytest.approx(rect.x0, abs=0.1)
        assert page.search_for("4")[0].x0 == pytest.approx(right.x0, abs=0.1)
        assert page.search_for("Keep this line") and not saved.page_annot_xrefs(0)
    assert source.read_bytes() == original


def test_cancel_original_edit_keeps_document_clean(editor, tmp_path):
    source = tmp_path / "原件.pdf"
    original = source.read_bytes()
    view = editor.view
    before = view.doc.pdf[0].get_pixmap().samples

    QTest.mouseClick(editor.edit_button, Qt.LeftButton)
    QTest.mouseClick(view.viewport(), Qt.LeftButton, pos=view.from_pdf(0, (80, 61)).toPoint())
    area = editor.inline
    assert area.toPlainText() == "Original title"
    area.setPlainText("不应保存")
    QTest.keyClick(area, Qt.Key_Escape)
    assert editor.inline is None
    assert view.tool_name == "edit_text" and editor.edit_button.isChecked()
    assert not view.doc.dirty and not view.doc.can_undo
    assert view.doc.pdf[0].get_pixmap().samples == before
    assert view.doc.pdf[0].search_for("Original title")
    assert source.read_bytes() == original


@pytest.mark.parametrize("select_first", [False, True])
def test_toolbar_respects_pdf_modify_permission(editor, tmp_path, select_first):
    source = tmp_path / "限制修改.pdf"
    with fitz.open() as pdf:
        pdf.new_page().insert_text((55, 65), "Restricted content", fontsize=18)
        pdf.save(
            source,
            encryption=fitz.PDF_ENCRYPT_AES_256,
            owner_pw="owner",
            permissions=fitz.PDF_PERM_COPY | fitz.PDF_PERM_PRINT,
        )
    original = source.read_bytes()
    with _modal():
        view = editor.open_file(str(source))
    QApplication.processEvents()
    assert not view.doc.allowed(fitz.PDF_PERM_MODIFY)
    if select_first:
        _drag(editor, "select", (56, 60), (132, 60))
        assert view.selection
    previous = view.tool_name

    def permission_notice(dialog):
        assert isinstance(dialog, QMessageBox)
        assert "编辑权限" in dialog.text()
        _confirm(dialog)

    with _modal(permission_notice):
        QTest.mouseClick(editor.edit_button, Qt.LeftButton)
    assert view.tool_name == previous and not editor.edit_button.isChecked()
    assert bool(view.selection) == select_first
    assert not view.doc.dirty and not view.doc.can_undo
    assert view.doc.pdf[0].search_for("Restricted content")
    assert source.read_bytes() == original


def test_content_redact_save_and_export(editor, tmp_path, monkeypatch):
    source = tmp_path / "原件.pdf"
    initial = source.read_bytes()

    _drag(editor, "edit_text", (80, 61))
    area = editor.inline
    assert area.toPlainText() == "Original title"
    area.setPlainText("研究结果 Summary")
    QTest.mouseClick(area.submit, Qt.MouseButton.LeftButton)
    assert editor.view.tool_name == "edit_text"
    assert editor.edit_button.isChecked()
    editor.edit_button.click()
    assert editor.view.tool_name == "select"
    assert editor.undo_button.isEnabled()
    assert editor.view.doc.pdf[0].search_for("研究结果")
    with _modal(lambda dialog: _confirm(dialog, QMessageBox.StandardButton.Cancel)):
        _drag(editor, "redact", (45, 86), (230, 125))
    assert editor.view.doc.pdf[0].search_for("1234")
    with _modal(_confirm):
        _drag(editor, "redact", (230, 125), (45, 86))
    assert not editor.view.doc.pdf[0].search_for("1234")
    QTest.mouseClick(editor.undo_button, Qt.MouseButton.LeftButton)
    assert editor.view.doc.pdf[0].search_for("1234")
    QTest.mouseClick(editor.redo_button, Qt.MouseButton.LeftButton)
    assert not editor.view.doc.pdf[0].search_for("1234")
    saved = tmp_path / "审阅副本.pdf"
    _save_as(editor, monkeypatch, saved)
    with fitz.open(saved) as result:
        assert len(result) == 2
        assert result[0].search_for("研究结果")
        assert not result[0].search_for("Original title")
        assert result[0].search_for("Keep this line")
        assert not result[0].search_for("1234")
        assert result[0].get_pixmap().pixel(100, 100) == (0, 0, 0)
        assert result[1].get_text().strip() == "Second page"
    for action, ext in (("textout", "txt"), ("docx", "docx")):
        output = tmp_path / f"导出.{ext}"
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(output), ""))
        with _modal(lambda d: d.accept(), _confirm):
            editor.run(action)
        if ext == "docx":
            with ZipFile(output) as archive:
                exported = archive.read("word/document.xml").decode("utf-8")
        else:
            exported = output.read_text("utf-8")
        assert "Summary" in exported and "1234" not in exported and "Second page" in exported
    assert source.read_bytes() == initial


def test_form_signature_and_flatten(editor, tmp_path, monkeypatch):
    def field(dialog):
        dialog.findChild(QLineEdit).setText("ReviewedBy")
        dialog.accept()

    def enter(dialog):
        assert isinstance(dialog, QInputDialog)
        dialog.setTextValue("Alice")
        dialog.accept()

    with _modal(field):
        _drag(editor, "edit_form", (50, 155), (220, 190))
    with _modal(enter):
        _drag(editor, "edit_form", (118, 171))

    def checkbox(dialog):
        dialog.findChild(QLineEdit).setText("Approved")
        dialog.findChild(QComboBox).setCurrentIndex(2)
        dialog.accept()

    with _modal(checkbox):
        _drag(editor, "edit_form", (240, 155), (269, 184))
    with _modal():
        _drag(editor, "edit_form", (253, 168))

    def signature(dialog):
        from editing import _SignaturePad

        assert dialog.findChild(QTabWidget).currentIndex() == 0
        pad = dialog.findChild(_SignaturePad)
        QTest.mousePress(pad, Qt.MouseButton.LeftButton, pos=QPoint(32, 100))
        QTest.mouseMove(pad, QPoint(60, 30))
        QTest.mouseMove(pad, QPoint(91, 100))
        QTest.mouseRelease(pad, Qt.MouseButton.LeftButton, pos=QPoint(91, 100))
        dialog.accept()

    with _modal(signature):
        _drag(editor, "sign", (60, 230), (196, 290))

    filled = tmp_path / "已填写.pdf"
    _save_as(editor, monkeypatch, filled)
    with fitz.open(filled) as result:
        widgets = {w.field_name: w.field_value for w in result[0].widgets()}
        assert widgets == {"ReviewedBy": "Alice", "Approved": "Yes"}
        assert result[0].get_images()
        assert min(result[0].get_pixmap(clip=fitz.Rect(60, 230, 196, 290)).samples) < 100
    flattened = tmp_path / "固定表单.pdf"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(flattened), ""))
    with _modal(lambda d: d.accept(), _confirm):
        editor.run("flatten")
    with fitz.open(flattened) as result:
        assert not list(result[0].widgets())
        assert result[0].search_for("Alice")
        assert result[0].get_images()
    with fitz.open(filled) as result:
        assert len(list(result[0].widgets())) == 2


def test_scan_requires_drag_and_confirmation(editor, tmp_path):
    from PIL import Image, ImageDraw

    source = tmp_path / "扫描件.png"
    img = Image.new("RGB", (480, 120), "white")
    ImageDraw.Draw(img).text((45, 42), "Original scan", fill="black")
    img.save(source)
    v = editor.view
    v.doc.pdf[0].insert_image(fitz.Rect(45, 160, 525, 280), filename=str(source))
    v.invalidate(0)
    before = v.doc.pdf[0].get_pixmap().samples

    def scan_notice(dialog):
        assert dialog.windowTitle() == "扫描件文字" and "框出" in dialog.text()
        _confirm(dialog)

    with _modal(scan_notice):
        _drag(editor, "edit_text", (104, 207))
    assert v.doc.pdf[0].get_pixmap().samples == before

    def confirm(dialog):
        assert dialog.windowTitle() == "替换扫描件文字"
        assert dialog.submit.text() == "替换所选区域"
        dialog.findChild(QPlainTextEdit).setPlainText("扫描稿修订")
        dialog.submit.click()

    with _modal(confirm):
        _drag(editor, "edit_text", (80, 192), (280, 252))
    assert v.doc.pdf[0].search_for("扫描稿修订")
    assert v.doc.pdf[0].search_for("Original title")
    editor.undo_button.click()
    assert v.doc.pdf[0].get_pixmap().samples == before


def test_insert_scan_recognize_and_reopen(editor, tmp_path, monkeypatch):
    from PIL import Image, ImageDraw, ImageFont

    source = tmp_path / "扫描页.png"
    img = Image.new("RGB", (1400, 400), "white")
    ImageDraw.Draw(img).text(
        (50, 120), "Archival OCR preview", fill="black", font=ImageFont.truetype("arial.ttf", 100)
    )
    img.save(source)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(source), ""))
    with _modal():
        _drag(editor, "edit_image", (55, 155), (545, 295))
    page = editor.view.doc.pdf[0]
    assert page.get_images()
    assert not page.search_for("Archival")
    before = page.get_pixmap().samples
    with _modal(lambda d: d.accept(), _confirm):
        editor.run("ocr")
    assert editor.view.doc.pdf[0].search_for("Archival")
    assert editor.view.doc.pdf[0].get_pixmap().samples == before
    target = tmp_path / "OCR.pdf"
    _save_as(editor, monkeypatch, target)
    with fitz.open(target) as result:
        assert result[0].get_text().count("Original title") == 1
        assert result[0].search_for("Archival")
        assert result[0].get_pixmap().samples == before


def test_internal_link_navigation(editor, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QSpinBox

    def set_page(dialog):
        dialog.findChild(QComboBox).setCurrentIndex(1)
        dialog.findChild(QSpinBox).setValue(2)
        dialog.accept()

    with _modal(set_page):
        _drag(editor, "add_link", (48, 38), (196, 75))
    with _modal():
        _drag(editor, "select", (98, 60))
    assert editor.view.current == 1
    target = tmp_path / "跳转.pdf"
    _save_as(editor, monkeypatch, target)
    with fitz.open(target) as result:
        links = result[0].get_links()
        assert len(links) == 1 and links[0]["kind"] == fitz.LINK_GOTO
        assert links[0]["page"] == 1

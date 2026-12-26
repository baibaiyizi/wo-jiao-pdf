"""Integration coverage with generated documents; no external files are read."""

import io

import pymupdf as fitz
import pytest
from pypdf import PdfReader
from PIL import Image, ImageDraw, ImageFont
from PySide6.QtCore import QPointF, QTimer
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QTabWidget,
)

import editing as edit
from document import Document
from gestures import text_lines, text_range


@pytest.fixture
def doc():
    d = Document()
    yield d
    d.close()


def _dialog(callback):
    def commit():
        editor = QApplication.activeModalWidget()
        assert isinstance(editor, QDialog)
        try:
            callback(editor)
        except BaseException:
            editor.reject()
            raise
        editor.accept()

    QTimer.singleShot(0, commit)


def test_replace_chinese_and_latin_and_undo(doc, qapp, tmp_path):
    page = doc.pdf[0]
    page.insert_text((40, 60), "Original text", fontsize=12)
    page.insert_text((40, 73), "Same baseline neighbor", fontsize=12)
    page.draw_rect(fitz.Rect(24, 21, 184, 95), color=(0.5, 0, 0))
    page.insert_image(fitz.Rect(300, 50, 430, 180), stream=_color_image("blue"))

    selection = edit._find_text(page, fitz.Rect(65, 58, 65, 58))
    assert selection.text == "Original text"
    assert edit._check_fit(selection, fitz.Font(selection.font), "新标题 English", 15) == 15
    assert edit.replace_text(doc, 0, selection, "新标题 English", points=15, color=0x205080)
    assert doc.can_undo and doc.pdf[0].search_for("新标题")
    doc.undo()
    assert doc.pdf[0].search_for("Original text")
    doc.redo()
    target = tmp_path / "text.pdf"
    doc.save(target)
    with fitz.open(target) as result:
        page = result[0]
        assert page.search_for("English") and page.search_for("新标题")
        assert not page.search_for("Original text")
        assert page.search_for("Same baseline neighbor")
        assert len(page.get_drawings()) == 1
        assert page.get_images()
        spans = [s for b in page.get_text("dict")["blocks"] for l in b.get("lines", []) for s in l["spans"]]
        changed = [s for s in spans if "English" in s["text"] or "新标题" in s["text"]]
        assert changed and all(s["size"] == pytest.approx(15) and s["color"] == 0x205080 for s in changed)
        assert next(s for s in spans if "neighbor" in s["text"])["color"] == 0


def test_exact_text_region_and_unchanged(doc):
    page = doc.pdf[0]
    page.insert_text((40, 60), "AAA 123 BBB", fontsize=12)
    rect = page.search_for("123")[0]
    selection = edit._find_text(page, rect)
    assert selection.text == "123"
    original = page.read_contents()
    assert not edit.replace_text(doc, 0, selection, selection.text)
    assert page.read_contents() == original
    assert not doc.can_undo
    assert edit.replace_text(doc, 0, selection, "")
    assert "AAA" in page.get_text() and "BBB" in page.get_text() and "123" not in page.get_text()
    assert doc.undo() and doc.pdf[0].search_for("AAA 123 BBB")


def test_insert_text_and_link_rotated(doc, qapp):
    page = doc.pdf[0]
    page.set_rotation(90)
    _dialog(lambda d: d.findChild(QPlainTextEdit).setPlainText("研究附录\nNext page"))
    assert edit.insert_text(None, doc, 0, fitz.Rect(30, 30, 170, 80))
    assert page.search_for("研究附录")
    _dialog(lambda d: d.findChild(QLineEdit).setText("https://example.com/ink"))
    rect = fitz.Rect(30, 30, 125, 70)
    assert edit.add_link(None, doc, 0, rect)
    page = doc.pdf.reload_page(page)
    link = page.get_links()[0]
    assert link["uri"] == "https://example.com/ink"
    assert (link["from"] * page.derotation_matrix) == rect
    _dialog(lambda d: d.findChild(QComboBox).setCurrentIndex(2))
    assert edit.add_link(None, doc, 0, fitz.Rect(55, 42, 55, 42))
    page = doc.pdf.reload_page(page)
    assert not page.get_links()


def test_redact_removes_content_and_preserves_surroundings(doc, qapp, monkeypatch, tmp_path):
    page = doc.pdf[0]
    page.insert_text((40, 55), "CONFIDENTIAL", fontsize=12)
    page.insert_text((300, 90), "Public")
    page.add_text_annot((45, 54), "Private note")
    page.insert_image(fitz.Rect(30, 80, 90, 140), stream=_color_image("red"))
    edit._create_widget(page, fitz.Rect(65, 60, 132, 82), "private", fitz.PDF_WIDGET_TYPE_TEXT, "Secret")
    page.insert_link(
        {"kind": fitz.LINK_URI, "from": fitz.Rect(60, 45, 132, 70), "uri": "https://example.com"}
    )
    page = doc.pdf.reload_page(page)
    rect = fitz.Rect(25, 25, 190, 150)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: QMessageBox.StandardButton.Cancel)
    assert not edit.redact(None, doc, 0, rect)
    assert page.search_for("CONFIDENTIAL")
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: QMessageBox.StandardButton.Ok)
    assert edit.redact(None, doc, 0, rect)
    path = tmp_path / "redacted.pdf"
    doc.save(path)
    with fitz.open(path) as result:
        page = result[0]
        assert not list(page.annots()) and not list(page.widgets()) and not page.get_links()
        assert page.get_text().strip() == "Public"
        assert page.get_pixmap().pixel(42, 100) == (0, 0, 0)
        assert all("Secret" not in result.xref_object(n) for n in range(1, result.xref_length()))


def test_does_not_apply_outstanding_redactions(doc):
    page = doc.pdf[0]
    page.insert_text((45, 65), "Text")
    page.add_redact_annot(fitz.Rect(45, 40, 90, 65))
    with pytest.raises(ValueError, match="待应用"):
        edit._redact_page(page, fitz.Rect(400, 400, 460, 460))
    assert page.search_for("Text")


@pytest.mark.parametrize("nested", [False, True])
def test_refuse_redaction_that_would_leave_actualtext(doc, nested):
    page = doc.pdf[0]
    with fitz.open() as source:
        original = source.new_page() if nested else page
        original.insert_text((40, 60), "REMOVE", fontsize=12)
        xref = original.get_contents()[0]
        data = original.parent.xref_stream(xref)
        original.parent.update_stream(xref, b"/Span << /ActualText(SECRET) >> BDC\n" + data + b"\nEMC")
        if nested:
            page.show_pdf_page(page.rect, source, 0)
    hit = page.search_for("SECRET")[0]
    visible = page.get_pixmap().samples
    with pytest.raises(ValueError, match="替代文字"):
        edit._redact_page(page, hit)
    assert page.get_pixmap().samples == visible
    assert page.search_for("SECRET")


def test_fill_and_save_form(doc, qapp, monkeypatch, tmp_path):
    page = doc.pdf[0]
    _dialog(lambda d: d.findChildren(QLineEdit)[0].setText("Name"))
    assert edit.edit_form(None, doc, 0, fitz.Rect(25, 50, 190, 75))
    edit._create_widget(page, fitz.Rect(30, 100, 52, 122), "Review", fitz.PDF_WIDGET_TYPE_CHECKBOX, False)
    edit._create_widget(
        page, fitz.Rect(25, 150, 190, 175), "Color", fitz.PDF_WIDGET_TYPE_COMBOBOX, "Blue", ["Blue", "Red"]
    )
    monkeypatch.setattr(edit.QInputDialog, "getText", lambda *args: ("测试 Alice", True))
    monkeypatch.setattr(edit.QInputDialog, "getItem", lambda *args: ("Red", True))
    assert edit.edit_form(None, doc, 0, fitz.Rect(44, 61, 44, 61))
    assert edit.edit_form(None, doc, 0, fitz.Rect(42, 110, 42, 110))
    assert edit.edit_form(None, doc, 0, fitz.Rect(52, 160, 52, 160))
    path = tmp_path / "forms.pdf"
    doc.save(path)
    with fitz.open(path) as result:
        assert {w.field_name: w.field_value for w in result[0].widgets()} == {
            "Name": "测试 Alice",
            "Review": "Yes",
            "Color": "Red",
        }


def _color_image(name):
    im = QImage(80, 80, QImage.Format.Format_RGB32)
    im.fill(QColor(name))
    return edit._image_bytes(im)


def test_image_insert_replace_delete(doc, qapp, monkeypatch):
    monkeypatch.setattr(edit, "_load_image", lambda *_: QImage.fromData(_color_image("red")))
    assert edit.edit_image(None, doc, 0, fitz.Rect(110, 60, 180, 130))
    assert doc.pdf[0].get_pixmap().pixel(150, 96) == (255, 0, 0)
    monkeypatch.setattr(edit, "_load_image", lambda *_: QImage.fromData(_color_image("blue")))
    _dialog(lambda d: None)
    assert edit.edit_image(None, doc, 0, fitz.Rect(150, 96, 150, 96))
    assert doc.pdf[0].get_pixmap().pixel(150, 96) == (0, 0, 255)
    _dialog(lambda d: d.findChild(QComboBox).setCurrentIndex(1))
    assert edit.edit_image(None, doc, 0, fitz.Rect(150, 96, 150, 96))
    assert doc.pdf[0].get_pixmap().pixel(150, 96) == (255, 255, 255)


def test_signature_draw_and_type(doc, qapp):
    def draw(dialog):
        pad = dialog.findChild(edit._SignaturePad)
        pad._draw(QPointF(30, 60))
        pad._draw(QPointF(181, 93))
        assert pad.result() and pad.result().width() > 400

    _dialog(draw)
    assert edit.sign(None, doc, 0, fitz.Rect(20, 10, 220, 120))

    def type_name(dialog):
        dialog.findChild(QTabWidget).setCurrentIndex(1)
        dialog.findChild(QLineEdit).setText("李明")

    _dialog(type_name)
    assert edit.sign(None, doc, 0, fitz.Rect(100, 140, 200, 210))
    assert len(doc.pdf[0].get_images()) == 2
    assert not list(doc.pdf[0].widgets())


def _insert_scan(page, rotation):
    scan = Image.new("RGB", (1600, 800), "white")
    draw = ImageDraw.Draw(scan)
    draw.text(
        (60, 100), "Inkstone document preview", font=ImageFont.truetype("arial.ttf", 80), fill="black"
    )
    draw.text((60, 300), "文献阅读与手写笔记", font=ImageFont.truetype("msyh.ttc", 84), fill="black")
    stream = io.BytesIO()
    scan.save(stream, "PNG")
    page.set_rotation(rotation)
    dest = fitz.Rect(0, 0, 580, 290) * page.derotation_matrix
    page.insert_image(dest, stream=stream.getvalue(), rotate=rotation)


@pytest.mark.parametrize("rotation", [0, 90])
def test_ocr_preserves_pixels_and_existing_text(rotation, doc, qapp, tmp_path, monkeypatch):
    page = doc.pdf[0]
    _insert_scan(page, rotation)
    page.insert_text((350, 420), "HEADER")
    page.add_text_annot((16, 25), "Annotation")
    visible = page.get_pixmap().samples
    _dialog(lambda d: None)
    monkeypatch.setattr(QMessageBox, "information", lambda *args: None)
    assert edit.ocr(None, doc, 0)
    assert page.get_pixmap().samples == visible
    out = tmp_path / "searchable.pdf"
    doc.save(out)
    with fitz.open(out) as result:
        page = result[0]
        assert page.get_text().count("HEADER") == 1
        assert page.search_for("Inkstone") and "手写笔记" in page.get_text().replace("\n", "")
        rect = page.search_for("Inkstone")[0] * page.rotation_matrix
        assert rect.y0 == pytest.approx(42, abs=6)
        assert page.get_pixmap().samples == visible
        assert next(page.annots()).info["content"] == "Annotation"
        assert edit._ocr_layer(page, "chi_sim+eng") is None


def test_redact_ocr_removes_search_copy_and_original_pixels_only_in_region(doc, tmp_path):
    page = doc.pdf[0]
    _insert_scan(page, 90)
    doc.pdf.set_metadata({"title": "Inkstone title"})
    doc.pdf.embfile_add("notes.txt", b"Inkstone attachment")
    doc.pdf.set_toc([[1, "Inkstone bookmark", 1]])
    with doc.change("OCR"):
        edit._apply_layer(page, edit._ocr_layer(page, "chi_sim+eng"))
    hit = page.search_for("Inkstone")[0]
    a, b = (hit.x0 + 1, hit.y0 + 1), (hit.x1 - 1, hit.y1 - 1)
    assert text_range(text_lines(page), a, b)[1] == "Inkstone"
    area = (hit * page.rotation_matrix + (-8, -5, 6, 7)) * page.derotation_matrix
    with doc.change("遮盖"):
        edit._redact_page(page, area)
    assert not page.search_for("Inkstone")
    path = tmp_path / "redacted-scan.pdf"
    doc.save(path)
    with fitz.open(path) as result:
        page = result[0]
        assert not page.search_for("Inkstone") and page.search_for("document")
        assert "Inkstone" not in text_range(text_lines(page), a, b)[1]
        assert "Inkstone" not in PdfReader(io.BytesIO(path.read_bytes())).pages[0].extract_text()
        # Inspect the PDF's underlying scan, independent of the black overlay.
        images = page.get_images(full=True)
        assert len(images) == 1
        scan = fitz.Pixmap(result, images[0][0])
        assert scan.is_unicolor is False
        crop = Image.frombytes("RGB", (scan.width, scan.height), scan.samples).crop((65, 130, 320, 160))
        assert crop.getextrema() == ((255, 255),) * 3
        assert result.metadata["title"] == "Inkstone title"
        assert result.embfile_get("notes.txt") == b"Inkstone attachment"
        assert result.get_toc() == [[1, "Inkstone bookmark", 1]]
    assert doc.undo() and doc.pdf[0].search_for("Inkstone")


def test_repeated_edits_with_mixed_fonts(doc):
    page = doc.pdf[0]
    original = "中文 English 文字123 三 a"
    edit._write_text(page, fitz.Point(20, 45), original, "helv", 14, (0, 0, 0))
    for n in range(3):
        selection = edit._find_text(page, fitz.Rect(21, 41, 21, 41))
        assert selection.text == original
        original = f"修改后的数字 {n}"
        assert edit.replace_text(doc, 0, selection, original, face="helv", points=14, color=0)
        assert page.get_text().strip() == original


def test_text_edit_keeps_link_annotation_and_widget(doc, tmp_path):
    page = doc.pdf[0]
    page.insert_text((35, 65), "Read source here")
    page.insert_link(
        {"kind": fitz.LINK_URI, "uri": "https://example.com", "from": fitz.Rect(35, 48, 110, 68)}
    )
    page.add_highlight_annot(page.search_for("source"))
    page.add_freetext_annot(fitz.Rect(55, 45, 150, 75), "Check reference")
    edit._create_widget(page, fitz.Rect(85, 45, 170, 75), "reviewer", fitz.PDF_WIDGET_TYPE_TEXT, "Alice")
    page = doc.pdf.reload_page(page)
    sel = edit._find_text(page, fitz.Rect(45, 60, 45, 60))
    assert edit.replace_text(doc, 0, sel, "Updated title", face="helv", points=11, color=0)
    target = tmp_path / "link.pdf"
    doc.save(target)
    with fitz.open(target) as result:
        page = result[0]
        assert page.get_links()[0]["uri"] == "https://example.com"
        assert page.search_for("Updated title")
        assert len(list(page.annots())) == 2
        assert any(a.info["content"] == "Check reference" for a in page.annots())
        assert next(page.widgets()).field_value == "Alice"


def test_overlap_rejects_text_edit_and_restores_original(doc):
    page = doc.pdf[0]
    page.insert_text((40, 60), "Test text", fontsize=12)
    page.insert_text((45, 59), "PAGE SEAL", fontsize=17)
    visible = page.get_pixmap().samples
    selection = edit._find_text(page, fitz.Rect(43, 56, 43, 56))
    assert selection.text == "Test text" and selection.overlap
    with pytest.raises(ValueError, match="重叠"):
        edit.replace_text(doc, 0, selection, "Changed")
    page = doc.pdf[0]
    assert page.get_pixmap().samples == visible
    assert page.search_for("Test text") and page.search_for("PAGE SEAL")
    assert not doc.can_undo

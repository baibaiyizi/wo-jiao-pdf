"""Generated scans only. Verify the PDF image itself as well as rendered output."""

import io
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf as fitz
import pytest
from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfReader
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QDoubleSpinBox, QLabel, QPlainTextEdit

import editing
import scan_edit as scan
from document import Document


BOX = fitz.Rect(36, 44, 182, 92)


@pytest.fixture
def doc():
    d = Document()
    pic = Image.new("RGB", (595, 842), (210, 225, 234))
    ImageDraw.Draw(pic).rectangle((48, 50, 148, 82), fill=(161, 0, 51))
    blob = io.BytesIO()
    pic.save(blob, "PNG")
    p = d.pdf[0]
    p.insert_image(p.rect, stream=blob.getvalue())
    del p
    yield d
    d.close()


def _dialog(fn):
    def handle():
        dlg = QApplication.activeModalWidget()
        try:
            fn(dlg)
        except BaseException:
            dlg.reject()
            raise
    QTimer.singleShot(0, handle)


def test_cancel_preflight_and_red_border(doc, qapp):
    def cancel(dlg):
        preview = next(w for w in dlg.findChildren(QLabel) if not w.pixmap().isNull())
        pix = preview.pixmap().toImage()
        assert any(pix.pixelColor(x, pix.height() // 2).red() > 195
                   and pix.pixelColor(x, pix.height() // 2).green() < 60
                   for x in range(pix.width()))
        assert dlg.submit.text() == "替换所选区域"
        assert not dlg.submit.isEnabled()
        editor = dlg.findChild(QPlainTextEdit)
        editor.setPlainText("替换文本")
        assert dlg.submit.isEnabled()
        dlg.findChild(QDoubleSpinBox).setValue(160)
        assert not dlg.submit.isEnabled()
        dlg.reject()

    before = doc.pdf[0].get_pixmap().samples
    original = doc.pdf[0].get_contents()
    _dialog(cancel)
    assert not scan.edit_scan(None, doc, 0, BOX)
    assert not doc.can_undo and doc.pdf[0].get_pixmap().samples == before
    assert doc.pdf[0].get_contents() == original


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_replace_visible_and_hidden_preserve_rest(doc, qapp, tmp_path, rotation):
    p = doc.pdf[0]
    p.set_rotation(rotation)
    p.insert_text((54, 68), "Old", render_mode=3)
    p.insert_text((34, 138), "Public")
    p.insert_text((200, 71), "Retain", render_mode=3)
    p.draw_line((30, 103), (230, 103), color=(.1, .2, .3))
    p.add_text_annot((239, 214), "Keep")
    p.insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(15, 160, 72, 190),
                   "uri": "https://example.com"})
    editing._create_widget(p, fitz.Rect(300, 190, 440, 240), "field", fitz.PDF_WIDGET_TYPE_TEXT, "Other")
    doc.pdf.reload_page(p)

    def submit(dlg):
        editor = dlg.findChild(QPlainTextEdit)
        assert editor.toPlainText() == "Old"
        editor.setPlainText("新文")
        dlg.findChild(QDoubleSpinBox).setValue(10)
        assert dlg.submit.isEnabled()
        dlg.submit.click()

    _dialog(submit)
    assert scan.edit_scan(None, doc, 0, BOX)
    path = tmp_path / "替换.pdf"
    doc.save(path)
    with fitz.open(path) as pdf:
        page = pdf[0]
        assert page.search_for("新文")[0] in BOX
        assert page.search_for("Public") and page.search_for("Retain")
        assert not page.search_for("Old")
        assert len(page.get_links()) == 1
        assert next(page.annots()).info["content"] == "Keep"
        assert next(page.widgets()).field_value == "Other"
        assert any(line["items"][0][0] == "l" for line in page.get_drawings())
        images = page.get_images()
        assert len(images) == 1
        pixels = fitz.Pixmap(pdf, images[0][0])
        assert pixels.pixel(66, 70) == (255, 255, 255)
        assert pixels.pixel(185, 70) == (210, 225, 234)
        assert not any(b"4f6c64" in (pdf.xref_stream(i) or b"").lower()
                       for i in range(1, pdf.xref_length()))
    assert "Old" not in PdfReader(path).pages[0].extract_text()
    assert doc.undo() and not doc.can_undo
    assert doc.pdf[0].search_for("Old") and not doc.pdf[0].search_for("新文")
    assert doc.redo() and doc.pdf[0].search_for("新文")


@pytest.mark.parametrize("kind", [
    "text", "partial_ocr", "vector", "note", "link", "widget", "pending",
    "extra_image", "shared", "actualtext", "tiny", "empty",
])
def test_unsafe_targets_are_rejected_before_dialog(doc, monkeypatch, kind):
    p = doc.pdf[0]
    if kind == "text":
        p.insert_text((60, 66), "Visible")
    elif kind == "partial_ocr":
        p.insert_text((178, 60), "Old", render_mode=3)
    elif kind == "vector":
        p.draw_line((35, 65), (183, 65))
    elif kind == "note":
        p.add_text_annot((52, 55), "Note")
    elif kind == "link":
        p.insert_link({"kind": fitz.LINK_URI, "from": BOX, "uri": "https://example.com"})
        doc.pdf.reload_page(p)
    elif kind == "widget":
        editing._create_widget(p, BOX, "Field", fitz.PDF_WIDGET_TYPE_TEXT, "Keep")
    elif kind == "pending":
        p.add_redact_annot((290, 200, 340, 230))
    elif kind == "extra_image":
        p.insert_image(BOX, xref=p.get_images()[0][0])
    elif kind == "shared":
        xref = p.get_images()[0][0]
        doc.pdf.new_page().insert_image(BOX, xref=xref)
    elif kind == "actualtext":
        x = p.get_contents()[0]
        doc.pdf.update_stream(x, b"/Span << /ActualText(SECRET) >> BDC\n" + doc.pdf.xref_stream(x) + b"\nEMC")
    elif kind == "empty":
        doc.pdf.new_page(pno=0)
    rect = fitz.Rect(45, 55, 45, 55) if kind == "tiny" else BOX
    before = doc.pdf[0].get_pixmap().samples
    monkeypatch.setattr(scan, "_ask", lambda *args: pytest.fail("Unsafe target reached dialog"))
    with pytest.raises(ValueError):
        scan.edit_scan(None, doc, 0, rect)
    assert not doc.can_undo and doc.pdf[0].get_pixmap().samples == before


def test_permission_guard_and_rollback(doc, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(doc, "allowed", lambda permission: False)
        with pytest.raises(PermissionError):
            scan.edit_scan(None, doc, 0, BOX)
    monkeypatch.setattr(scan, "_ask", lambda *args: ("Text", 10))
    write = scan._write

    def stray(page, box, text, size):
        write(page, box, text, size)
        page.draw_rect((304, 502, 460, 520), fill=(1, 0, 0))

    monkeypatch.setattr(scan, "_write", stray)
    before = doc.pdf[0].get_pixmap().samples
    with pytest.raises(ValueError, match="选区外"):
        scan.edit_scan(None, doc, 0, BOX)
    assert not doc.can_undo and doc.pdf[0].get_pixmap().samples == before


def test_real_ocr_layer_on_scanned_page(qapp, monkeypatch, tmp_path):
    doc = Document()
    p = doc.pdf[0]
    picture = Image.new("RGB", (1600, 800), "white")
    ImageDraw.Draw(picture).text((60, 100), "Inkstone document preview",
                                 font=ImageFont.truetype("arial.ttf", 80), fill="black")
    stream = io.BytesIO()
    picture.save(stream, "PNG")
    p.insert_image((0, 0, 580, 290), stream=stream.getvalue())
    editing._apply_layer(p, editing._ocr_layer(p, "eng"))
    rect = p.search_for("Inkstone")[0] + (-6, -4, 4, 7)

    def answer(parent, page, box, old):
        assert old == "Inkstone"
        return "Edited", 10

    monkeypatch.setattr(scan, "_ask", answer)
    assert scan.edit_scan(None, doc, 0, rect)
    path = tmp_path / "scan.pdf"
    doc.save(path)
    text = PdfReader(path).pages[0].extract_text()
    assert "Edited" in text and "document" in text and "Inkstone" not in text
    doc.close()


@pytest.mark.parametrize("mode", ["RGB", "L"])
def test_jpeg_without_ocr_preserves_surrounding_pixels(qapp, mode):
    doc = Document()
    pic = Image.new(mode, (1240, 1775), "white")
    draw = ImageDraw.Draw(pic)
    font = ImageFont.truetype("arial.ttf", 24)
    draw.text((180, 80), "Replace", font=font, fill="black")
    draw.text((230, 540), "Preserve", font=font, fill="black")
    blob = io.BytesIO()
    pic.save(blob, "JPEG")
    p = doc.pdf[0]
    xref = p.insert_image(p.rect, stream=blob.getvalue())
    original = fitz.Pixmap(doc.pdf, xref)

    def submit(dlg):
        editor = dlg.findChild(QPlainTextEdit)
        assert not editor.toPlainText()
        editor.setPlainText("Corrected")
        dlg.submit.click()

    _dialog(submit)
    assert scan.edit_scan(None, doc, 0, fitz.Rect(60, 28, 220, 68))
    assert doc.pdf[0].search_for("Corrected")
    new = fitz.Pixmap(doc.pdf, doc.pdf[0].get_images()[0][0])
    outside = (230, 520, 430, 608)
    assert Image.frombytes(mode, pic.size, original.samples).crop(outside).tobytes() == (
        Image.frombytes(mode, pic.size, new.samples).crop(outside).tobytes()
    )
    doc.close()

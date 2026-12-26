"""Synthetic documents exercise page manipulation, conversions and Qt integration."""

import os

import pymupdf as fitz
import pytest
from PIL import Image
from docx import Document as Word
from openpyxl import load_workbook, Workbook
from pptx import Presentation
from PySide6.QtCore import QTimer
from PySide6.QtPrintSupport import QPrinter
from PySide6.QtWidgets import QFileDialog, QMessageBox

import page_tools as tools
from document import Document


@pytest.fixture
def doc():
    session = Document()
    for i in range(4):
        p = session.pdf.new_page() if i else session.pdf[0]
        p.insert_text((44, 80), f"Page-{i + 1}")
    session.pdf[1].add_ink_annot([[(30, 120), (100, 90), (185, 160)]])
    session.pdf.set_toc([[1, "Second", 2]])
    yield session
    session.close()


def labels(pdf):
    return [p.get_text().splitlines()[0] for p in pdf]


def test_page_numbers():
    assert tools.page_range("1-2，4, 6 至 7", 7) == [0, 1, 3, 5, 6]
    assert tools.page_text([0, 1, 3, 5, 6]) == "1-2, 4, 6-7"
    assert tools.page_range(" ", 2) == [0, 1]
    for value in ("0", "-1,2", "1,2,1", "4-2", "1-", "1,7", "3,,2"):
        with pytest.raises(ValueError):
            tools.page_range(value, 6)


def test_move_delete_copy_undo(doc, monkeypatch):
    with doc.change("move"):
        assert tools.reorder(doc.pdf, [1, 3], 0) == [0, 1]
    assert labels(doc.pdf) == ["Page-2", "Page-4", "Page-1", "Page-3"]
    assert doc.pdf.get_toc()[0][2] == 1
    assert list(doc.pdf[0].annots())
    doc.undo()
    assert labels(doc.pdf) == ["Page-1", "Page-2", "Page-3", "Page-4"]
    assert tools._rearrange(None, doc, [0, 1], "duplicate") == 2
    assert labels(doc.pdf) == ["Page-1", "Page-2", "Page-1", "Page-2", "Page-3", "Page-4"]
    assert list(doc.pdf[3].annots())
    tools._rearrange(None, doc, [0, 3], "left")
    assert [doc.pdf[i].rotation for i in range(4)] == [270, 0, 0, 270]
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    tools._rearrange(None, doc, [1, 3], "delete")
    assert labels(doc.pdf) == ["Page-1", "Page-1", "Page-3", "Page-4"]
    with pytest.raises(ValueError):
        tools._rearrange(None, doc, [0, 1, 2, 3], "delete")


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_crop_and_imprint(doc, rotation):
    p = doc.pdf[0]
    p.set_rotation(rotation)
    old = p.rect
    tools.crop(doc.pdf, [0], [1, 2, 3, 4])
    assert doc.pdf[0].rect.width == pytest.approx(old.width - 4 * tools.MM, abs=0.01)
    assert doc.pdf[0].rect.height == pytest.approx(old.height - 6 * tools.MM, abs=0.01)
    tools.crop(doc.pdf, [0], None)
    assert doc.pdf[0].rect == old
    with pytest.raises(ValueError):
        tools.crop(doc.pdf, [0], [500, 0, 200, 0])
    tools.imprint(doc.pdf, [0, 2], "{页码} / {总页数}", 12, 1, "底部居中", start=5)
    tools.imprint(doc.pdf, [0, 2], "内部资料", 40, 0.4, "居中倾斜")
    assert "5 / 2" in doc.pdf[0].get_text()
    assert "6 / 2" in doc.pdf[2].get_text()
    assert "内部资料" in doc.pdf[0].get_text()
    assert not doc.pdf[1].search_for("内部资料")
    box = doc.pdf[0].search_for("5 / 2")[0] * doc.pdf[0].rotation_matrix
    assert box.y1 > old.height - 30


def test_create_merge_insert_split(tmp_path, doc):
    jpg, png = tmp_path / "一.jpg", tmp_path / "二.png"
    Image.new("RGB", (300, 200), "red").save(jpg)
    Image.new("RGBA", (200, 300), "blue").save(png)
    src = tmp_path / "src.pdf"
    tools.pdf_copy(doc.pdf, [1, 3], src)
    out = tmp_path / "combined.pdf"
    with fitz.open() as pdf:
        assert tools.insert_files(pdf, [jpg, src, png], 0) == 4
        assert pdf[0].rect.width > pdf[0].rect.height
        assert pdf[3].rect.width < pdf[3].rect.height
        assert pdf[1].get_text().strip() == "Page-2"
        assert list(pdf[1].annots())
        tools._write_pdf(pdf, out)
    with fitz.open(out) as pdf:
        paths = tools.split(pdf, [0, 1, 3], tmp_path, "选页", 2)
    with fitz.open(paths[0]) as first, fitz.open(paths[1]) as last:
        assert first.page_count == 2 and last.page_count == 1
        assert list(first[1].annots())
        assert last[0].get_images()
    old = src.read_bytes()
    with pytest.raises(FileExistsError):
        tools.pdf_copy(doc.pdf, [0], src)
    assert src.read_bytes() == old
    with pytest.raises(ValueError):
        tools._source_check(src, [src])


def test_copy_password_compress_flatten(tmp_path, doc):
    widget = fitz.Widget()
    widget.field_name = "input"
    widget.field_type = fitz.PDF_WIDGET_TYPE_TEXT
    widget.field_value = "field value"
    widget.rect = fitz.Rect(144, 222, 300, 256)
    doc.pdf[0].add_widget(widget)
    pages = list(range(4))
    target = tmp_path / "encrypted.pdf"
    tools.pdf_copy(doc.pdf, pages, target, "encrypt", password="secret")
    with fitz.open(target) as pdf:
        assert pdf.needs_pass and not pdf.authenticate("test")
        assert pdf.authenticate("secret")
        tools.pdf_copy(pdf, pages, tmp_path / "plain.pdf", "encrypt")
    with fitz.open(tmp_path / "plain.pdf") as pdf:
        assert not pdf.needs_pass and pdf.page_count == 4
        assert list(pdf[1].annots())
    tools.pdf_copy(doc.pdf, pages, tmp_path / "flat.pdf", "flatten")
    with fitz.open(tmp_path / "flat.pdf") as pdf:
        assert list(pdf[1].annots()) == []
        assert list(pdf[0].widgets()) == []
        assert "field value" in pdf[0].get_text()
        assert pdf[1].get_drawings()
    assert list(doc.pdf[1].annots()) and list(doc.pdf[0].widgets())
    tmp = tmp_path / "hires.jpg"
    Image.new("RGB", (1600, 1600), "green").save(tmp)
    doc.pdf[0].insert_image(fitz.Rect(10, 20, 210, 220), filename=str(tmp))
    tools.pdf_copy(doc.pdf, pages, tmp_path / "compressed.pdf", "compress", dpi=96)
    with fitz.open(tmp_path / "compressed.pdf") as pdf:
        assert labels(pdf) == labels(doc.pdf)
        assert pdf[0].get_images()[0][2] < 1600


def test_to_images_word(doc, tmp_path):
    img = tmp_path / "figure.png"
    Image.new("RGB", (30, 20), "green").save(img)
    doc.pdf[0].insert_image(fitz.Rect(20, 20, 50, 40), filename=str(img))
    doc.pdf[1].insert_text((50, 200), "研究方法", fontname="china-s")
    dest = tmp_path / "内容.docx"
    tools.to_word(doc.pdf, [0, 1], dest)
    word = Word(dest)
    assert len(word.inline_shapes) == 1
    text = "".join(p.text for p in word.paragraphs)
    assert "Page-1" in text and "研究方法" in text and "Page-3" not in text
    for ext in ("jpg", "png"):
        imgs = tools.to_images(doc.pdf, [0, 3], tmp_path, "图像", 72, ext)
        with Image.open(imgs[0]) as im:
            assert im.size == (595, 842)
        assert len(imgs) == 2
        with pytest.raises(FileExistsError):
            tools.to_images(doc.pdf, [1, 3], tmp_path, "图像", 72, ext)
        assert not (tmp_path / f"图像-002.{ext}").exists()


def test_table_export_safe_values(doc, tmp_path):
    target = tmp_path / "data.xlsx"
    p = doc.pdf[2]
    for i in range(4):
        p.draw_line((50, 130 + 30 * i), (380, 130 + 30 * i))
        p.draw_line((50 + i * 110, 130), (50 + i * 110, 220))
    for y, row in enumerate(
        [("Sample", "Value", "Note"), ("001", "=SUM(1,2)", "ok"), ("002", "+formula", "ok")]
    ):
        for x, value in enumerate(row):
            p.insert_text((54 + 110 * x, 149 + y * 30), value, fontsize=11)
    tools.to_excel(doc.pdf, [2], target)
    book = load_workbook(target)
    assert book.sheetnames == ["第3页-表1"]
    assert book.active["A2"].value == "001"
    assert book.active["B2"].value == "=SUM(1,2)"
    assert book.active["B2"].data_type == "s"
    assert book.active["B3"].value == "+formula"
    book.close()
    with pytest.raises(ValueError):
        tools.to_excel(doc.pdf, [0], tmp_path / "empty.xlsx")
    assert not (tmp_path / "empty.xlsx").exists()


def test_slides_preview(doc, tmp_path):
    target = tmp_path / "slides.pptx"
    doc.pdf[1].set_rotation(90)
    tools.to_slides(doc.pdf, [0, 1], target, dpi=96)
    deck = Presentation(target)
    assert len(deck.slides) == 2
    assert deck.slide_width < deck.slide_height
    for slide in deck.slides:
        photo = slide.shapes[0]
        assert photo.image.size[0] > 700
        assert 0 <= photo.left <= deck.slide_width - photo.width
        assert 0 <= photo.top <= deck.slide_height - photo.height


def test_dialog_actions(qapp, doc, tmp_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "information", lambda *args: None)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: pytest.fail(str(args[-1])))
    updates = []
    grid = tools.Organizer(None, doc, 1, updates.append)
    grid.show()
    qapp.processEvents()
    grid.next_thumb()
    assert grid.grid.selection() == [1]
    grid.move_pages([1, 3], 0)
    assert grid.grid.selection() == [0, 1]
    assert updates == [0]
    grid.run_action("right")
    assert doc.pdf[0].rotation == 90
    grid.undo_change()
    assert doc.pdf[0].rotation == 0
    grid.close()
    grid.deleteLater()
    QTimer.singleShot(0, lambda: qapp.activeModalWidget().accept())
    assert tools.organize(None, doc, 2, "blank") == 3
    assert doc.pdf.page_count == 5
    dest = tmp_path / "notes.txt"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(dest), "txt"))
    QTimer.singleShot(0, lambda: qapp.activeModalWidget().accept())
    tools.export_pdf(None, doc, 0, "text")
    assert "Page-3" in dest.read_text(encoding="utf-8")


def test_printer(qapp, doc, tmp_path):
    printer = QPrinter(QPrinter.PrinterMode.HighResolution)
    printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
    target = tmp_path / "print.pdf"
    printer.setOutputFileName(str(target))
    done = []
    tools._paint_pages(doc.pdf, printer, [1, 3], done.append)
    assert done == [0, 1]
    with fitz.open(target) as check:
        assert check.page_count == 2
        assert check[0].get_images()


@pytest.mark.skipif(os.environ.get("INK_OFFICE_TEST") != "1", reason="Requires local Microsoft Word")
def test_word_to_pdf(qapp, tmp_path):
    source = tmp_path / "测试 file's.docx"
    doc = Word()
    doc.add_paragraph("Conversion test")
    doc.save(source)
    expected = source.read_bytes()
    tools.office_pdf(None, source, tmp_path / "converted.pdf")
    assert source.read_bytes() == expected
    with fitz.open(tmp_path / "converted.pdf") as pdf:
        assert "Conversion test" in pdf[0].get_text()


@pytest.mark.skipif(os.environ.get("INK_OFFICE_TEST") != "1", reason="Requires Microsoft Office")
@pytest.mark.parametrize("kind", ["xlsx", "pptx"])
def test_sheet_and_slides(qapp, tmp_path, kind):
    source = tmp_path / ("example." + kind)
    if kind == "xlsx":
        book = Workbook()
        book.active["A1"] = "Conversion"
        book.active.column_dimensions["A"].width = 18
        book.save(source)
        book.close()
    else:
        deck = Presentation()
        deck.slides.add_slide(deck.slide_layouts[0]).shapes.title.text = "Conversion"
        deck.save(source)
    before = source.read_bytes()
    dest = tmp_path / "converted.pdf"
    tools.office_pdf(None, source, dest)
    assert source.read_bytes() == before
    with fitz.open(dest) as converted:
        assert "Conversion" in converted[0].get_text()

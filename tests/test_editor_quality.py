"""Check native PDF edits, independent of any editor widget."""

from contextlib import closing
from io import BytesIO

import pymupdf as fitz
import pytest
from pypdf import PdfReader

from document import Document
from editing import _check_fit, _find_text, _write_text


def _change(doc, old, new):
    page = doc.pdf[0]
    regions = page.search_for(old)
    assert regions
    selected = _find_text(page, regions)
    assert selected.text == old
    assert len(selected.char_boxes) == len(old)
    assert selected.source_font
    with doc.change("编辑原文"):
        _write_text(page, selected.origin, new, selected.font, selected.size,
                    fitz.sRGB_to_pdf(selected.color), selected)
    return selected


@pytest.mark.parametrize("size,rotation", [(9, 0), (12, 90), (20, 270)])
def test_full_line_repeated_edits_keep_reading_order_and_size(tmp_path, size, rotation):
    target = tmp_path / "edited.pdf"
    with closing(Document()) as doc:
        page = doc.pdf[0]
        writer = fitz.TextWriter(page.rect)
        writer.append((110, 150), "中文年度工作报告", fontsize=size, font=fitz.Font("china-s"))
        writer.write_text(page)
        page.insert_text((110, 210), "Next paragraph")
        page.set_cropbox((24, 38, 530, 780))
        page.set_rotation(rotation)
        first = _change(doc, "中文年度工作报告", "年度报告 2026")
        _change(doc, "年度报告 2026", "Updated annual report")
        doc.save(target)
    with fitz.open(target) as result:
        page = result[0]
        assert page.get_text().strip().splitlines() == ["Updated annual report", "Next paragraph"]
        span = page.get_texttrace()[0]
        assert span["size"] == pytest.approx(size, abs=0.01)
        assert tuple(span["chars"][0][2]) == pytest.approx(tuple(first.origin), abs=0.01)
    assert PdfReader(BytesIO(target.read_bytes())).pages[0].extract_text().startswith("Updated annual report")


def test_shorter_word_keeps_natural_glyph_width_and_original_neighbours():
    with closing(Document()) as doc:
        page = doc.pdf[0]
        page.insert_text((50, 110), "Changing office text", fontsize=12, fontname="tiro")
        right = tuple(page.search_for("text")[0])
        _change(doc, "office", "tax")
        word = page.search_for("tax")[0]
        assert word.width == pytest.approx(fitz.Font("tiro").text_length("tax", fontsize=12), abs=0.02)
        assert tuple(page.search_for("text")[0]) == pytest.approx(right, abs=0.01)


def test_no_silent_tiny_text_or_unrequested_line_break():
    with closing(Document()) as doc:
        page = doc.pdf[0]
        page.insert_text((50, 110), "中文测试文件", fontsize=12, fontname="china-s")
        pixels = page.get_pixmap().samples
        with pytest.raises(ValueError, match="容不下"):
            _change(doc, "测试", "输入过长的中文文本")
        with pytest.raises(ValueError, match="行数"):
            _change(doc, "测试", "下一\n行")
        assert doc.pdf[0].get_pixmap().samples == pixels
        assert not doc.can_undo
        _change(doc, "测试", "")
        assert "测试" not in doc.pdf[0].get_text()
        assert doc.undo() and doc.pdf[0].search_for("中文测试文件")


def test_scaled_export_does_not_scale_replacement_twice():
    with closing(Document()) as doc:
        page = doc.pdf[0]
        page.insert_text((140, 150), "文档测试报告", fontname="china-s", fontsize=28)
        xref = page.get_contents()[0]
        data = doc.pdf.xref_stream(xref)
        doc.pdf.update_stream(xref, b"0.5 0 0 0.5 10 15 cm\n" + data)
        original = tuple(page.search_for("报告")[0])
        _change(doc, "测试", "审核")
        assert page.search_for("文档审核报告")
        assert page.search_for("审核")[0].width == pytest.approx(28, abs=0.05)
        assert tuple(page.search_for("报告")[0]) == pytest.approx(original, abs=0.02)


def test_original_spacing_marker_and_noneditable_nested_content():
    with closing(Document()) as doc:
        page = doc.pdf[0]
        page.insert_text((30, 60), "abc")
        page.insert_text((51, 60), "def")
        _change(doc, "abc def", "Revised")
        assert page.get_text().strip() == "Revised"
    with closing(Document()) as doc, fitz.open() as source:
        source.new_page().insert_text((30, 60), "Inside a form")
        page = doc.pdf[0]
        page.show_pdf_page(page.rect, source, 0)
        before = page.get_pixmap().samples
        with pytest.raises(ValueError, match="保留原文"):
            _change(doc, "Inside a form", "Changed")
        assert doc.pdf[0].get_pixmap().samples == before
        assert not doc.can_undo


def test_fit_size_remains_explicit_for_small_source_type():
    with closing(Document()) as doc:
        page = doc.pdf[0]
        page.insert_text((50, 60), "Small footnote", fontsize=5)
        selection = _find_text(page, page.search_for("Small footnote"))
        assert _check_fit(selection, fitz.Font(selection.font), "New footnote", 5) == 5


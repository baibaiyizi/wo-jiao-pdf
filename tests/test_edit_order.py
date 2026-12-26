"""Partial replacements must follow the PDF's native content order."""

from contextlib import closing
from io import BytesIO

import pymupdf as fitz
import pytest
from pypdf import PdfReader

import editing
from document import Document
from gestures import text_lines, text_range
from guide import example_document


def _change(doc, old, new, *, first_only=False):
    page = doc.pdf[0]
    regions = page.search_for(old)
    assert regions
    s = editing._find_text(page, regions[:1] if first_only else regions)
    assert s.text == old
    with doc.change("编辑原文"):
        editing._write_text(page, s.origin, new, s.font, s.size, fitz.sRGB_to_pdf(s.color), s)


def _check_order(path, sentence, next_text):
    with fitz.open(path) as result:
        page = result[0]
        assert page.search_for(sentence)
        raw = page.get_text()
        assert raw.index(sentence) < raw.index(next_text)
        hits = page.search_for(sentence)
        a = hits[0].x0 + 1, (hits[0].y0 + hits[0].y1) / 2
        b = hits[-1].x1 - 1, (hits[-1].y0 + hits[-1].y1) / 2
        assert text_range(text_lines(page), a, b)[1] == sentence
    independent = PdfReader(BytesIO(path.read_bytes())).pages[0].extract_text()
    assert independent.index(sentence) < independent.index(next_text)


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_word_within_sentence_preserves_order_geometry_and_annotations(tmp_path, rotation):
    path = tmp_path / "revised.pdf"
    with closing(Document()) as doc:
        page = doc.pdf[0]
        page.insert_text((95, 150), "Alpha beta omega", fontsize=14)
        page.insert_text((95, 215), "Next line", fontsize=14)
        untouched = page.get_contents()[-1]
        page.draw_rect((90, 116, 335, 164), color=(0.1, 0.5, 0.2))
        page.set_cropbox((40, 60, 520, 788))
        page.set_rotation(rotation)
        page.add_highlight_annot(page.search_for("beta"))
        page.add_text_annot((320, 120), "Review")
        page.insert_link({"kind": fitz.LINK_URI, "from": page.search_for("beta")[0],
                          "uri": "https://example.org"})
        page = doc.pdf.reload_page(page)
        omega = tuple(page.search_for("omega")[0])
        _change(doc, "beta", "find")
        assert untouched in doc.pdf[0].get_contents()
        assert doc.pdf[0].search_for("Alpha find omega")
        assert doc.undo() and doc.pdf[0].search_for("Alpha beta omega")
        assert doc.redo() and doc.pdf[0].search_for("Alpha find omega")
        doc.save(path)
    _check_order(path, "Alpha find omega", "Next line")
    with fitz.open(path) as result:
        page = result[0]
        assert not page.search_for("beta")
        assert tuple(page.search_for("omega")[0]) == pytest.approx(omega, abs=0.01)
        assert page.rotation == rotation
        assert len(list(page.annots())) == 2
        assert page.get_links()[0]["uri"] == "https://example.org"
        assert len(page.get_drawings()) >= 1 and not page.get_images()


def test_guide_repeated_chinese_replacement_and_reopen(tmp_path):
    path = tmp_path / "practice.pdf"
    with closing(example_document()) as doc:
        _change(doc, "页面", "纸张", first_only=True)
        doc.save(path)
    _check_order(path, "在纸张上留下你的想法", "用笔圈出")
    with closing(Document(path)) as doc:
        _change(doc, "纸张", "第一张纸")
        assert doc.pdf[0].search_for("在第一张纸上留下你的想法")
        _change(doc, "第一张纸", "文档")
        doc.save()
    _check_order(path, "在文档上留下你的想法", "用笔圈出")


def test_embedded_fonts_and_mixed_language_runs(tmp_path):
    path = tmp_path / "embedded.pdf"
    with closing(Document()) as doc:
        page = doc.pdf[0]
        writer = fitz.TextWriter(page.rect)
        writer.append((50, 120), "Change mixed 中文 names", font=fitz.Font("helv"), fontsize=14)
        writer.write_text(page)
        page.insert_text((50, 175), "Next paragraph")
        assert len(page.get_fonts()) >= 3
        _change(doc, "mixed 中文", "组合 Adobe")
        doc.save(path)
    _check_order(path, "Change 组合 Adobe names", "Next paragraph")
    with closing(Document(path)) as doc:
        _change(doc, "组合 Adobe", "文档 Review")
        doc.save()
    _check_order(path, "Change 文档 Review names", "Next paragraph")


def test_shared_stream_stays_unchanged_on_second_page(tmp_path):
    path = tmp_path / "shared.pdf"
    with closing(Document()) as doc:
        doc.pdf[0].insert_text((40, 60), "Report 1234 approved")
        doc.pdf[0].insert_text((40, 85), "Form complete")
        doc.pdf.fullcopy_page(0)
        first, second = doc.pdf[0], doc.pdf[1]
        second.set_contents(first.get_contents()[0])
        _change(doc, "1234", "5678")
        doc.save(path)
    _check_order(path, "Report 5678 approved", "Form complete")
    with fitz.open(path) as result:
        assert result[1].get_text().strip() == "Report 1234 approved"


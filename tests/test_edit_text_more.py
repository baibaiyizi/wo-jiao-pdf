"""End-to-end replacement tests using only generated PDFs."""

from contextlib import closing

import pymupdf as fitz
import pytest

import editing
from document import Document
from guide import example_document


def _replace(doc, regions, old, new):
    selection = editing._find_text(doc.pdf[0], regions)
    assert selection.text == old
    assert editing.replace_text(doc, 0, selection, new)
    return selection


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_cropped_rotated_text_baseline_and_repeated_edits(rotation, tmp_path):
    target = tmp_path / "cropped.pdf"
    with closing(Document()) as doc:
        page = doc.pdf[0]
        page.insert_text((120, 160), "Original title", fontname="tiit", fontsize=15)
        page.set_cropbox((45, 55, 500, 760))
        page.set_rotation(rotation)
        title = page.search_for("Original title")[0]
        original = _replace(doc, title, "Original title", "New title")
        assert original.font == original.source_font == "Times-Italic"
        assert original.size == pytest.approx(15)
        assert tuple(page.search_for("New title")[0].tl) == pytest.approx(tuple(title.tl), abs=0.02)
        edited = _replace(doc, page.search_for("New title"), "New title", "Final text")
        assert edited.font == original.font and edited.origin == original.origin
        doc.save(target)
    with fitz.open(target) as result:
        page = result[0]
        assert page.rotation == rotation
        assert page.get_text().strip() == "Final text"
        assert tuple(page.search_for("Final text")[0].tl) == pytest.approx(tuple(title.tl), abs=0.02)
        assert page.get_text("dict")["blocks"][0]["lines"][0]["spans"][0]["font"] == "Times-Italic"


def test_partial_guide_replacement_shrinks_before_next_character():
    with closing(example_document()) as doc:
        page = doc.pdf[0]
        after = page.search_for("上留下")[0]
        selection = _replace(doc, page.search_for("页面")[0], "页面", "第一个页面")
        size = editing._check_fit(selection, fitz.Font(selection.font), "第一个页面", selection.size)
        assert size == pytest.approx(10.8) and size < selection.size
        new = editing._find_text(page, page.search_for("第一个页面"))
        assert new.size == pytest.approx(size)
        assert page.search_for("第一个页面")[0].x1 <= after.x0 + 0.05
        assert page.search_for("上留下")[0] == after
        assert doc.undo() and doc.pdf[0].search_for("在页面上留下你的想法")
        assert doc.redo() and doc.pdf[0].search_for("第一个页面")


def test_separate_line_boxes_keep_adjacent_text_and_indents():
    with closing(Document()) as doc:
        page = doc.pdf[0]
        page.insert_text((50, 65), "LEFT Start", fontsize=12)
        page.insert_text((70, 106), "End RIGHT", fontsize=12)
        boxes = page.search_for("Start") + page.search_for("End")
        _replace(doc, boxes, "Start\nEnd", "First\nTwo")
        assert page.search_for("LEFT") and page.search_for("RIGHT")
        for word, old in zip(("First", "Two"), boxes):
            new = page.search_for(word)[0]
            assert tuple(new.tl) == pytest.approx(tuple(old.tl), abs=0.03)


def test_select_narrow_glyph_and_preserve_both_neighbours():
    with closing(Document()) as doc:
        page = doc.pdf[0]
        page.insert_text((60, 90), "AiB", fontsize=12)
        box = page.search_for("i")[0]
        assert box.width < 4
        _replace(doc, box, "i", "l")
        assert page.search_for("A") and page.search_for("B") and page.search_for("l")
        assert not page.search_for("i")


def test_missing_glyph_does_not_replace_original():
    with closing(Document()) as doc:
        page = doc.pdf[0]
        page.insert_text((50, 60), "Title", fontsize=14)
        pixels = page.get_pixmap().samples
        with pytest.raises(ValueError, match="已撤回"):
            _replace(doc, page.search_for("Title"), "Title", "新标题\U00031350")
        assert doc.pdf[0].get_pixmap().samples == pixels
        assert doc.pdf[0].search_for("Title") and not doc.can_undo


def test_image_only_and_invisible_layer_are_never_edited():
    with closing(Document()) as doc:
        page = doc.pdf[0]
        img = fitz.Pixmap(fitz.csRGB, (0, 0, 250, 130), False)
        img.clear_with(230)
        page.insert_image((0, 0, 250, 130), pixmap=img)
        original = page.get_pixmap().samples
        assert editing._find_text(page, fitz.Rect(25, 25, 85, 80)) is None
        page.insert_text((30, 58), "Hidden", render_mode=3)
        with pytest.raises(editing.ScanTextError, match="扫描图像"):
            editing._find_text(page, page.search_for("Hidden"))
        assert page.get_pixmap().samples == original
        assert not doc.can_undo and page.search_for("Hidden")

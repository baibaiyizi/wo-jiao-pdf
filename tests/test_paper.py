import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf as fitz
import pytest
from PySide6.QtWidgets import QDialog

from document import Document
from paper import _PaperDialog, insert_paper, new_notebook


@pytest.mark.parametrize("pattern", ["空白", "横线", "方格", "点阵"])
@pytest.mark.parametrize("size", ["A4", "A5", "Letter"])
@pytest.mark.parametrize("landscape", [False, True])
def test_template_preview_and_printable_pages(qapp, monkeypatch, tmp_path, pattern, size, landscape):
    def accept(dlg):
        next(b for b in dlg.patterns.buttons() if b.text() == pattern).click()
        assert dlg.spacing.isEnabled() == (pattern != "空白")
        dlg.size_box.setCurrentText(size)
        dlg.orientation.setCurrentIndex(int(landscape))
        dlg.spacing.setValue(6)
        dlg.count.setValue(3)
        assert "3 页" in dlg.summary.text()
        pix = dlg.preview.pixmap()
        assert (pix.width() > pix.height()) == landscape
        return QDialog.Accepted

    monkeypatch.setattr(_PaperDialog, "exec", accept)
    doc = new_notebook(None)
    assert doc.path is None and doc.dirty and not doc.can_undo
    assert len(doc.pdf) == 3
    doc.annotate(1, "ink", [(40, 90), (120, 100)], (0.1, 0.2, 0.8), 3)
    assert not doc.pdf.page_annot_xrefs(0)
    path = tmp_path / "笔记本.pdf"
    doc.save(path)
    doc.close()
    with fitz.open(path) as pdf:
        expected = fitz.paper_size(size)
        if landscape:
            expected = expected[::-1]
        for i, page in enumerate(pdf):
            assert (page.rect.width, page.rect.height) == expected
            assert len(pdf.page_annot_xrefs(i)) == (1 if i == 1 else 0)
            if i == 1:
                # get_drawings() includes the annotation's appearance.
                page.delete_annot(next(page.annots()))
            assert not page.get_images()
            lines = page.get_drawings()
            if pattern == "空白":
                assert not lines
                continue
            (shape,) = lines
            segments = shape["items"]
            assert (segments[1][1].y - segments[0][1].y) == pytest.approx(6 * 72 / 25.4, abs=0.001)
            assert any(p.x == q.x for _, p, q in segments) == (pattern == "方格")
            assert (".01" in shape["dashes"]) == (pattern == "点阵")
            # Check actual background pixels with annotations explicitly hidden.
            pix = page.get_pixmap(annots=False)
            start = segments[0][1]
            assert pix.pixel(int(start.x), int(start.y)) != (255, 255, 255)
            solid = pix.pixel(int(start.x + 6), int(start.y)) != (255, 255, 255)
            assert solid == (pattern != "点阵")


def test_live_preview_reacts_to_pattern_and_spacing(qapp):
    dlg = _PaperDialog(None)
    try:
        lined = dlg.preview.pixmap().toImage()
        dlg.patterns.button(2).click()
        grid = dlg.preview.pixmap().toImage()
        assert lined != grid
        dlg.spacing.setValue(10)
        assert grid != dlg.preview.pixmap().toImage()
        dlg.patterns.button(2).click()
        assert dlg.spacing.value() == 10
    finally:
        dlg.deleteLater()


def test_insert_after_current_is_one_undo_step(qapp, monkeypatch):
    doc = Document()
    doc.pdf[0].insert_text((20, 30), "First")
    doc.pdf.new_page(width=595, height=420).insert_text((20, 30), "Second")
    doc.pdf.new_page().insert_text((20, 30), "Third")

    def accept(dlg):
        assert dlg.size_box.currentText() == "A5" and dlg.orientation.currentText() == "横向"
        dlg.patterns.button(3).click()
        dlg.count.setValue(4)
        return QDialog.Accepted

    monkeypatch.setattr(_PaperDialog, "exec", accept)
    assert insert_paper(None, doc, 1) == 2
    assert [p.get_text().strip() for p in doc.pdf] == ["First", "Second", "", "", "", "", "Third"]
    assert all(doc.pdf[i].get_drawings() for i in range(2, 6))
    assert doc.undo() and len(doc.pdf) == 3 and not doc.can_undo
    assert doc.redo() and len(doc.pdf) == 7
    doc.close()


def test_cancel_and_permission_checks(qapp, monkeypatch):
    doc = Document()
    monkeypatch.setattr(_PaperDialog, "exec", lambda dlg: QDialog.Rejected)
    assert new_notebook(None) is None
    assert insert_paper(None, doc, 0) is None
    monkeypatch.setattr(_PaperDialog, "exec", lambda dlg: QDialog.Accepted)
    monkeypatch.setattr(doc, "allowed", lambda flag: False)
    with pytest.raises(PermissionError):
        insert_paper(None, doc, 0)
    assert len(doc.pdf) == 1 and not doc.can_undo
    doc.close()

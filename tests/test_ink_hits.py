"""Geometry, ordering and work bounds for annotation hit testing."""

from contextlib import closing
import pymupdf as fitz
import pytest

from document import Document, iter_annotations


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_hits_respect_crop_rotation_hidden_and_locked(rotation):
    with closing(Document()) as doc:
        p = doc.pdf[0]
        p.set_cropbox((24, 56, 549, 802))
        p.set_rotation(rotation)
        bottom = p.add_ink_annot([[(180, 190), (220, 190)]])
        top = p.add_ink_annot([[(180, 190), (220, 190)]])
        top.set_flags(fitz.PDF_ANNOT_IS_LOCKED)
        ghost = p.add_ink_annot([[(180, 190), (220, 190)]])
        ghost.set_flags(fitz.PDF_ANNOT_IS_NO_VIEW)
        p.add_text_annot((280, 300), "sticky note")
        p.insert_link(
            {"kind": fitz.LINK_URI, "uri": "https://example.org", "from": fitz.Rect(40, 40, 60, 60)}
        )
        assert [(a.xref, a.type) for a in iter_annotations(p)] == [(a.xref, a.type) for a in p.annots()]
        assert doc.hit(0, (200, 190), 3) == top.xref
        assert doc.erase(0, (200, 190), 4)
        assert {a.xref for a in iter_annotations(p, fitz.Rect(190, 180, 210, 200))} == {
            top.xref,
            ghost.xref,
        }
        assert doc.undo()
        assert bottom.xref in [a.xref for a in iter_annotations(doc.pdf[0])]
        assert doc.hit(0, (212, 191)) == top.xref
        assert not doc.hit(0, (211, 240), 2)


def test_sparse_hits_do_not_load_each_stroke(monkeypatch):
    with closing(Document()) as doc:
        p = doc.pdf[0]
        for i in range(260):
            x, y = 18 + 26 * (i % 20), 20 + 17 * (i // 20)
            p.add_ink_annot([[(x, y), (x + 8, y + 4)]])
        original = fitz.Page.load_annot
        calls = []

        def track(page, ref):
            calls.append(ref)
            return original(page, ref)

        monkeypatch.setattr(fitz.Page, "load_annot", track)
        assert not doc.hit(0, (80, 780))
        assert not doc.erase_path(0, [(35, 700), (350, 701)], 5)
        assert doc.hit(0, (22, 22))
        assert len(calls) < 5

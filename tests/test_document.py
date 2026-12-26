import os
import time

import pymupdf as fitz
import pytest
from pypdf import PdfReader

from document import Document, ExternalChangeError, PasswordRequired

BLUE = (0.1, 0.3, 0.9)


def source_pdf(path, **kwargs):
    with fitz.open() as pdf:
        pdf.new_page().insert_text((20, 40), "Case Alpha")
        pdf.new_page().insert_text((20, 40), "Case Beta")
        pdf.save(path, **kwargs)
    return path


def ink(d, page=0):
    return d.annotate(page, "ink", [(20, 120), (180, 120)], BLUE, 2)


def assert_annotations(pdf, page=0):
    p = pdf[page]
    annots = list(p.annots())
    assert len(annots) == 13
    assert [a.type[1] for a in annots] == [
        "Ink",
        "Line",
        "Line",
        "Square",
        "Circle",
        "Highlight",
        "Underline",
        "StrikeOut",
        "Text",
        "FreeText",
        "Stamp",
        "PolyLine",
        "Polygon",
    ]
    assert annots[2].line_ends[1] == fitz.PDF_ANNOT_LE_CLOSED_ARROW
    assert annots[8].info["content"] == "图中数字？"
    assert annots[9].get_text().strip() == "阅读笔记测试"
    assert annots[10].get_text().strip() == "已审阅"
    assert annots[0].vertices[0][-1] == pytest.approx((220, 125))
    assert p.get_pixmap().samples


def test_standard_annotations_round_trip(tmp_path):
    d = Document()
    assert d.path is None and d.dirty and len(d.pdf) == 1
    for n, kind in enumerate(("ink", "line", "arrow", "rect", "ellipse")):
        d.annotate(0, kind, [(20, 100 + n * 40), (220, 125 + n * 40)], BLUE, 2)
    for i, kind in enumerate(("highlight", "underline", "strikeout")):
        r = fitz.Rect(20, 340 + i * 30, 120, 355 + i * 30)
        d.annotate(0, kind, [r], BLUE, 1, opacity=0.7)
    d.annotate(0, "note", [(45, 460)], BLUE, 1, text="图中数字？")
    d.annotate(0, "text", [(45, 520)], BLUE, 14, text="阅读笔记测试")
    d.annotate(0, "stamp", [(45, 560)], BLUE, 2, text="已审阅")
    for i, kind in enumerate(("polyline", "polygon")):
        y = 650 + 60 * i
        d.annotate(0, kind, [(20, y), (70, y + 20), (50, y + 40)], BLUE, 2)
    assert_annotations(d.pdf)
    path = tmp_path / "书写与批注.pdf"
    d.save(path)
    assert d.path == str(path.resolve()) and not d.dirty
    d.close()
    with fitz.open(path) as pdf:
        assert_annotations(pdf)
    # Independent reader checks native PDF subtypes and contents.
    objects = [a.get_object() for a in PdfReader(path).pages[0]["/Annots"]]
    assert [a["/Contents"] for a in objects if a["/Subtype"] == "/Stamp"] == ["已审阅"]
    assert [a["/Contents"] for a in objects if a["/Subtype"] == "/FreeText"] == ["阅读笔记测试"]
    assert any("/InkList" in a and "/N" in a["/AP"] for a in objects)


def test_save_undo_redo_branch(tmp_path):
    path = source_pdf(tmp_path / "a.pdf")
    other = tmp_path / "b.pdf"
    d = Document(path)
    assert not d.dirty and not d.can_undo and not d.can_redo
    x = ink(d)
    d.save()
    assert not d.dirty
    d.remove_annot(0, x)
    assert not d.hit(0, (20, 120))
    d.save(other)
    assert not d.dirty and d.path == str(other.resolve())
    assert d.undo() and d.hit(0, (20, 120)) == x and d.dirty
    assert d.redo() and not d.dirty
    assert d.undo() and d.undo()
    y = ink(d, 1)
    assert d.dirty and not d.can_redo
    assert d.hit(1, (100, 120)) == y
    d.save()
    with fitz.open(path) as first, fitz.open(other) as second:
        assert len(first.page_annot_xrefs(0)) == 1 and not first.page_annot_xrefs(1)
        assert len(second.page_annot_xrefs(1)) == 1 and not second.page_annot_xrefs(0)
    d.close()


def test_structure_transactions(tmp_path):
    d = Document(source_pdf(tmp_path / "a.pdf"))
    x = ink(d)
    src = fitz.open()
    src.new_page().insert_text((20, 40), "New page")
    with d.change("增加页面"):
        d.pdf.insert_pdf(src)
        d.pdf.new_page()
        with d.change("标题"):
            d.pdf.set_metadata({"title": "结构修改"})
            d.pdf.set_toc([[1, "书签", 1]])
    src.close()
    with d.change("重排页面"):
        d.pdf.select([2, 0, 1])
    assert d.pdf[0].get_text().strip() == "New page" and len(d.pdf) == 3
    assert d.hit(1, (60, 120)) == x
    d.undo()
    assert len(d.pdf) == 4 and d.pdf.metadata["title"] == "结构修改"
    assert d.pdf.get_toc() == [[1, "书签", 1]]
    d.undo()
    assert len(d.pdf) == 2 and not d.pdf.metadata["title"]
    assert d.hit(0, (60, 120)) == x
    d.undo()
    assert not d.hit(0, (60, 120))
    assert d.redo() and d.redo() and d.redo()
    assert d.pdf[0].get_text().strip() == "New page" and len(d.pdf) == 3
    assert d.hit(1, (60, 120)) == x
    d.close()


def test_error_rolls_back_and_keeps_redo(tmp_path):
    d = Document(source_pdf(tmp_path / "doc.pdf"))
    ink(d)
    d.undo()
    with pytest.raises(RuntimeError, match="synthetic"):
        with d.change("测试"):
            ink(d, 1)
            d.pdf.new_page()
            raise RuntimeError("synthetic")
    assert len(d.pdf) == 2 and not d.dirty
    assert d.can_redo and not d.can_undo and not d.hit(1, (60, 120))
    assert d.redo() and d.hit(0, (60, 120))
    with pytest.raises(ValueError):
        d.annotate(0, "unknown", [(0, 0)], BLUE, 2)
    assert d.undo() and not d.dirty
    d.close()


def test_atomic_write_and_external_change(tmp_path, monkeypatch):
    path = source_pdf(tmp_path / "source.pdf")
    original = path.read_bytes()
    d = Document(path)
    ink(d)
    with monkeypatch.context() as patch:

        def fail(*args):
            raise OSError("file locked")

        patch.setattr(os, "replace", fail)
        with pytest.raises(OSError, match="file locked"):
            d.save()
    assert d.dirty and path.read_bytes() == original
    assert list(tmp_path.iterdir()) == [path]
    path.write_bytes(original + b"\n% external\n")
    with pytest.raises(ExternalChangeError):
        d.save()
    assert path.read_bytes() == original + b"\n% external\n"
    d.save(tmp_path / "other.pdf")
    assert not d.dirty
    d.close()


def test_replace_rechecks_destination_after_transient_lock(tmp_path, monkeypatch):
    path = source_pdf(tmp_path / "file.pdf")
    d = Document(path)
    ink(d)
    replace = os.replace

    def locked(tmp, target):
        path.write_bytes(b"another program changed this file")
        monkeypatch.setattr(os, "replace", replace)
        exc = PermissionError("sharing violation")
        exc.winerror = 32
        raise exc

    monkeypatch.setattr(os, "replace", locked)
    with pytest.raises(ExternalChangeError):
        d.save()
    assert path.read_bytes() == b"another program changed this file"
    d.close()


def test_redaction_on_disk_and_undo_in_memory(tmp_path):
    path = source_pdf(tmp_path / "redacted.pdf")
    d = Document(path)
    with d.change("遮盖"):
        p = d.pdf[0]
        p.add_redact_annot(fitz.Rect(0, 0, 200, 80))
        p.apply_redactions()
    d.save()
    with fitz.open(path) as check:
        assert not check[0].get_text().strip()
        for i in range(1, check.xref_length()):
            stream = check.xref_stream(i)
            if stream:
                assert b"Alpha" not in stream and b"416c706861" not in stream.lower()
    assert d.undo() and "Alpha" in d.pdf[0].get_text()
    d.close()


def test_password_restrictions_and_save(tmp_path):
    path = source_pdf(
        tmp_path / "限制.pdf",
        encryption=fitz.PDF_ENCRYPT_AES_256,
        owner_pw="owner",
        user_pw="viewer",
        permissions=fitz.PDF_PERM_ANNOTATE,
    )
    for pw in ("", "wrong"):
        with pytest.raises(PasswordRequired):
            Document(path, password=pw)
    d = Document(path, "viewer")
    assert not d.allowed(fitz.PDF_PERM_MODIFY) and d.allowed(fitz.PDF_PERM_ANNOTATE)
    with pytest.raises(PermissionError):
        with d.change("编辑正文"):
            d.pdf.new_page()
    ink(d)
    d.save()
    d.close()
    with pytest.raises(PasswordRequired):
        Document(path)
    d = Document(path, "viewer")
    assert d.hit(0, (80, 120)) and "Alpha" in d.pdf[0].get_text()
    assert not d.allowed(fitz.PDF_PERM_MODIFY)
    d.close()
    d = Document(path, "owner")
    assert d.allowed(fitz.PDF_PERM_MODIFY)
    with d.change("增加一页"):
        d.pdf.new_page()
    d.undo()
    assert len(d.pdf) == 2
    d.close()


def test_pressure_and_partial_erase(tmp_path):
    d = Document()
    x = d.annotate(0, "ink", [(30, 50), (120, 50), (210, 50)], BLUE, 8, pressures=[0.1, 0.1, 1.0])
    d.save(tmp_path / "pressure.pdf")
    p = d.pdf[0]
    assert b"3.520 w" in p.load_annot(x)._getAP()
    assert b"10.000 w" in p.load_annot(x)._getAP()
    assert d.erase_path(0, [(90, 20), (90, 80)], 8, partial=True)
    assert not d.hit(0, (90, 50))
    assert d.hit(0, (50, 50)) and d.hit(0, (150, 50))
    assert d.undo() and not d.dirty and d.hit(0, (90, 50)) == x
    assert d.redo()
    d.save()
    with fitz.open(d.path) as check:
        p = check[0]
        a = next(p.annots())
        assert len(a.vertices) == 2 and b"10.000 w" in a._getAP()
        assert p.get_pixmap().pixel(90, 50) == (255, 255, 255)
    d.close()


def test_eraser_gesture_is_single_undo_step():
    d = Document()
    for y in (30, 60, 90):
        d.annotate(0, "ink", [(30, y), (230, y)], BLUE, 3)
    assert d.erase_path(0, [(100, 10), (100, 115)], 4)
    assert not d.pdf.page_annot_xrefs(0)
    assert d.undo() and len(d.pdf.page_annot_xrefs(0)) == 3
    assert not d.erase(0, (200, 300), 3) and d.can_redo
    d.close()


@pytest.mark.parametrize("partial", [False, True])
def test_eraser_never_removes_a_non_ink_annotation(partial):
    d = Document()
    mark = d.annotate(0, "highlight", [fitz.Rect(45, 112, 160, 130)], BLUE, 1)
    stroke = ink(d)
    assert d.erase(0, (65, 120), 6, partial)
    assert d.hit(0, (65, 120), 1) == mark
    assert not d.erase(0, (65, 120), 2, partial)
    assert d.undo() and d.hit(0, (65, 120)) == stroke
    d.close()


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_moving_and_editing_after_rotation(rotation, tmp_path):
    d = Document()
    with d.change("旋转"):
        d.pdf[0].set_rotation(rotation)
    x = ink(d)
    d.move_annot(0, x, 40, 70)
    d.edit_annot(0, x, width=4, color=(0.9, 0.2, 0.1), opacity=0.5)
    d.annotate(0, "highlight", [fitz.Rect(60, 300, 140, 320)], BLUE, 1)
    assert d.hit(0, (90, 310))
    assert not d.hit(0, (20, 120))
    assert d.hit(0, (120, 190)) == x
    origin = fitz.Point(50, 430) * d.pdf[0].derotation_matrix
    text = d.annotate(0, "text", [origin], BLUE, 14, text="旋转页面")
    stamp = d.annotate(0, "stamp", [origin + (40, 40)], BLUE, 3, text="已审阅")
    d.save(tmp_path / f"rotated-{rotation}.pdf")
    with fitz.open(d.path) as check:
        p = check[0]
        a = p.load_annot(x)
        assert a.vertices[0][0] == pytest.approx((60, 190))
        assert a.colors["stroke"] == pytest.approx([0.9, 0.2, 0.1])
        assert a.border["width"] == 4 and a.opacity == pytest.approx(0.5)
        pixel = fitz.Point(120, 190) * p.rotation_matrix
        assert p.get_pixmap().pixel(int(pixel.x), int(pixel.y)) != (255, 255, 255)
        for ref in (text, stamp):
            line = p.load_annot(ref).get_text("dict")["blocks"][0]["lines"][0]
            assert line["dir"] == pytest.approx((1, 0))
    d.close()


def test_edit_stamp_text_and_note(tmp_path):
    d = Document()
    for i, kind in enumerate(["stamp", "text", "note"]):
        x = d.annotate(0, kind, [(60, 100 * i + 50)], BLUE, 13, text="草稿")
        d.edit_annot(0, x, text="已测试", color=(0.8, 0.1, 0.4))
        d.move_annot(0, x, 20, 20)
    d.save(tmp_path / "edit.pdf")
    with fitz.open(d.path) as pdf:
        p = pdf[0]
        for a in p.annots():
            assert a.info["content"] == "已测试"
            assert a.bounds.x0 == pytest.approx(80)
            if a.type[1] != "Text":
                assert a.get_text().strip() == "已测试"
    d.close()


def test_inking_never_serializes_full_pdf(monkeypatch):
    d = Document()

    def forbidden(*args, **kwargs):
        raise AssertionError("whole-document serialization during inking")

    monkeypatch.setattr(fitz.Document, "tobytes", forbidden)
    begin = time.perf_counter()
    for y in range(10, 410, 4):
        d.annotate(0, "ink", [(x, y) for x in range(10, 210)], BLUE, 2)
    print(f"100 strokes × 200 samples: {time.perf_counter() - begin:.3f}s")
    assert len(d.pdf.page_annot_xrefs(0)) == 100
    d.erase_path(0, [(100, 0), (100, 430)], 6)
    assert not d.pdf.page_annot_xrefs(0)
    assert d.undo() and len(d.pdf.page_annot_xrefs(0)) == 100
    d.close()

import pymupdf as fitz
import pytest
from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox

import compare
from document import Document


@pytest.fixture
def pair():
    original = Document()
    for n in range(4):
        page = original.pdf.new_page() if n else original.pdf[0]
        page.insert_text((35, 100), f"Chapter {n + 1}")
    right = fitz.open(stream=original.pdf.tobytes())
    right[1].insert_text((44, 175), "第二版", fontname="china-s")
    right[3].add_ink_annot([[(100, 100), (250, 200), (100, 200)]])
    yield original, right
    right.close()
    original.close()


def test_compare_pixels_text_and_annotations(pair):
    doc, right = pair
    lhs = doc.pdf
    result, images, mask = compare.compare_page(lhs, right, 0)
    assert not result.changed
    assert mask is None
    assert max(images[0].size) == compare.LONG_EDGE
    result, images, mask = compare.compare_page(lhs, right, 1)
    assert "文字" in result.reason and "画面" in result.reason
    assert 0 < result.ratio < 0.05
    assert mask.getbbox()
    for side, im in enumerate(images):
        assert im.tobytes() != compare.tinted(im, mask, side).tobytes()
    result = compare.compare_page(lhs, right, 3)[0]
    assert result.reason == "画面不同"
    assert not doc.dirty or not doc.can_undo
    right[2].set_rotation(90)
    result, images, _ = compare.compare_page(lhs, right, 2)
    assert "尺寸" in result.reason
    assert images[0].size == images[1].size
    right.new_page()
    result, images, _ = compare.compare_page(lhs, right, 4)
    assert result.changed and images[0] is None
    assert compare.compare_page(right, lhs, 4)[1][1] is None
    with pytest.raises(IndexError):
        compare.compare_page(right, lhs, 5)


def test_text_only_and_report(pair, tmp_path):
    doc, right = pair
    right[0].insert_text((40, 180), "invisible", render_mode=3)
    result, _, mask = compare.compare_page(doc.pdf, right, 0)
    assert result.reason == "文字不同"
    assert mask is None
    path = tmp_path / "报告.pdf"
    compare.write_report([result] * 25, ["原件.pdf", "第二版.pdf"], path)
    with fitz.open(path) as report:
        assert len(report) == 2
        assert all(compare.BRAND in page.get_text() for page in report)
        assert "原件" in report[0].get_text()
        assert "文字不同" in report[1].get_text()
        assert "invisible" not in report[0].get_text()
    with pytest.raises(FileExistsError):
        compare.write_report([result], ["a", "b"], path)


def test_compare_dialog(qapp, pair, tmp_path, monkeypatch):
    doc, other = pair
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: pytest.fail(str(args[-1])))
    monkeypatch.setattr(QMessageBox, "information", lambda *args: None)
    dlg = compare.CompareDialog(None, doc, other, 0)
    dlg.show()
    qapp.processEvents()
    dlg.scanner.stop()
    assert dlg.index == 0
    dlg.jump_difference(-1)
    assert dlg.index == 3
    dlg.jump_difference(1)
    assert dlg.index == 1
    dlg.next.click()
    assert dlg.index == 2
    dlg.prev.click()
    assert dlg.index == 1
    dlg.zoom.setCurrentIndex(6)
    qapp.processEvents()
    assert dlg.sheets[0].height() == 2 * compare.LONG_EDGE
    dlg.scrollers[0].verticalScrollBar().setValue(52)
    assert dlg.scrollers[1].verticalScrollBar().value() == 52
    pix = dlg.sheets[0].pixmap().toImage()
    dlg.mark.setChecked(False)
    assert dlg.sheets[0].pixmap().toImage() != pix
    dest = tmp_path / "demo.pdf"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(dest), ""))
    dlg.export()
    assert dest.exists()
    assert len(dlg.findings) == 4
    assert all(isinstance(r, compare.Finding) for r in dlg.findings.values())
    assert not dlg.scanner.isActive()
    dlg.accept()
    assert not dlg.resize_timer.isActive()


def test_password_and_cancel(qapp, pair, tmp_path, monkeypatch):
    doc, other = pair
    dest = tmp_path / "encrypted.pdf"
    other.save(dest, encryption=fitz.PDF_ENCRYPT_AES_256, owner_pw="owner", user_pw="secret")
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: pytest.fail(str(args[-1])))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(dest), ""))
    seen = []
    monkeypatch.setattr(compare.CompareDialog, "exec", lambda self: seen.append(self.index))
    answers = iter([("", False), ("x", True), ("secret", True)])
    monkeypatch.setattr(QInputDialog, "getText", lambda *args: next(answers))
    compare.compare(None, doc, 2)
    assert seen == []
    compare.compare(None, doc, 2)
    assert seen == [2]
    with fitz.open(dest) as check:
        assert check.needs_pass

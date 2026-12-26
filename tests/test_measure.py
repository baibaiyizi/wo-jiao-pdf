import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf as fitz
import pytest
from PySide6.QtWidgets import QDialog

from document import Document
from measure import _MeasureDialog, measure


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_dimension_round_trip_and_undo(qapp, monkeypatch, tmp_path, rotation):
    d = Document()
    d.pdf[0].set_rotation(rotation)
    m = d.pdf[0].derotation_matrix
    points = [fitz.Point(x, 100) * m for x in (244, 100)]

    def accept(dlg):
        assert dlg.distance.text() == "50.8 mm"
        dlg.unit.setCurrentText("m")
        dlg.scale.setValue(100)
        assert dlg.distance.text() == "5.08 m"
        return QDialog.Accepted

    monkeypatch.setattr(_MeasureDialog, "exec", accept)
    assert measure(None, d, 0, points)
    assert d.undo() and not d.pdf.page_annot_xrefs(0) and not d.can_undo
    assert d.redo() and len(d.pdf.page_annot_xrefs(0)) == 1
    path = tmp_path / "尺寸.pdf"
    d.save(path)
    d.close()
    with fitz.open(path) as pdf:
        p = pdf[0]
        line = next(p.annots())
        assert line.type[1] == "Line"
        assert line.line_ends == (fitz.PDF_ANNOT_LE_SLASH,) * 2
        assert line.info["content"] == "5.08 m"
        assert line.get_text().strip() == "5.08 m"
        span = line.get_text("dict")["blocks"][0]["lines"][0]
        assert span["dir"] == pytest.approx((1, 0))
        assert (fitz.Point(line.vertices[0]) * p.rotation_matrix).x == pytest.approx(100)
        assert p.get_pixmap().pixel(156, 100) != (255, 255, 255)


def test_calibration_lives_only_on_one_document(qapp, monkeypatch):
    a, b = Document(), Document()
    points = [(20, 50), (56, 98)]  # 60 pt, diagonal

    def calibrate(dlg):
        dlg.unit.setCurrentText("cm")
        dlg.calibrate.setChecked(True)
        dlg.known.setValue(125)
        assert dlg.distance.text() == "125 cm"
        assert dlg.scale.value() == pytest.approx(1250 / (60 * 25.4 / 72))
        dlg.unit.setCurrentText("m")
        assert dlg.distance.text() == "1.25 m"
        dlg.unit.setCurrentText("cm")
        assert dlg.distance.text() == "125 cm"
        dlg.write.setChecked(False)
        return QDialog.Accepted

    monkeypatch.setattr(_MeasureDialog, "exec", calibrate)
    assert not measure(None, a, 0, points) and not a.can_undo

    def cancel(dlg):
        assert dlg.distance.text() == "250 cm"
        dlg.scale.setValue(13)
        return QDialog.Rejected

    monkeypatch.setattr(_MeasureDialog, "exec", cancel)
    twice = [(20, 50), (92, 146)]
    assert not measure(None, a, 0, twice)
    assert not measure(None, a, 0, twice) and not a.can_undo

    def fresh(dlg):
        assert dlg.scale.value() == 1 and dlg.unit.currentText() == "mm"
        dlg.unit.setCurrentText("in")
        assert dlg.distance.text() == "1 in"
        return QDialog.Accepted

    monkeypatch.setattr(_MeasureDialog, "exec", fresh)
    assert measure(None, b, 0, [(20, 50), (20, 122)])
    a.close()
    b.close()


def test_short_caption_and_zero_length(qapp, monkeypatch):
    d = Document()
    with pytest.raises(ValueError, match="长度"):
        measure(None, d, 0, [(40, 50), (40, 50)])

    def accept(dlg):
        dlg.scale.setValue(12345)
        return QDialog.Accepted

    monkeypatch.setattr(_MeasureDialog, "exec", accept)
    assert measure(None, d, 0, [(150, 80), (155, 80)])
    p = d.pdf[0]
    a = next(p.annots())
    assert a.get_text().strip() == a.info["content"] == "21775.208 mm"
    d.close()


def test_no_write_permission_can_still_measure(qapp, monkeypatch):
    d = Document()
    monkeypatch.setattr(d, "allowed", lambda permission: False)

    def accept(dlg):
        assert not dlg.write.isEnabled() and not dlg.write.isChecked()
        assert dlg.distance.text() == "25.4 mm"
        return QDialog.Accepted

    monkeypatch.setattr(_MeasureDialog, "exec", accept)
    assert not measure(None, d, 0, [(36, 88), (108, 88)])
    assert not d.can_undo
    d.close()

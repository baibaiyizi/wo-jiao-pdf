"""Two-point PDF measurement with calibration scoped to one open document."""

import math
from weakref import WeakKeyDictionary

import pymupdf as fitz
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QLabel,
    QVBoxLayout,
)


_UNITS = {"mm": 1, "cm": 10, "m": 1000, "in": 25.4, "ft": 304.8}
_session = WeakKeyDictionary()


def _number(value):
    if value < 0.001:
        return f"{value:.4g}"
    return f"{value:.3f}".rstrip("0").rstrip(".")


class _Amount(QDoubleSpinBox):
    def textFromValue(self, value):
        text = super().textFromValue(value)
        decimal = self.locale().decimalPoint()
        return text.rstrip("0").rstrip(decimal) if decimal in text else text


class _MeasureDialog(QDialog):
    def __init__(self, parent, paper_mm, scale, unit, writable):
        super().__init__(parent)
        self.setWindowTitle("测量距离")
        self.setMinimumWidth(365)
        self.setStyleSheet("QDoubleSpinBox:disabled {color:#8692a1; background:#eef1f5;}")
        self.paper_mm = paper_mm
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(14)
        self.distance = QLabel()
        self.distance.setStyleSheet("font-size:24px; font-weight:600; color:#2058ac;")
        layout.addWidget(self.distance)
        layout.addWidget(QLabel(f"图上长度  {_number(paper_mm)} mm"))
        form = QFormLayout()
        layout.addLayout(form)
        self.unit = QComboBox()
        self.unit.addItems(list(_UNITS))
        self.unit.setCurrentText(unit)
        form.addRow("显示单位", self.unit)
        self.scale = _Amount()
        self.scale.setDecimals(8)
        self.scale.setRange(0.00000001, 1e10)
        self.scale.setPrefix("1 ∶ ")
        self.scale.setValue(scale)
        form.addRow("图纸比例", self.scale)
        self.calibrate = QCheckBox("用这条线的实际长度校准比例")
        form.addRow(self.calibrate)
        self.known = _Amount()
        self.known.setDecimals(6)
        self.known.setRange(0.000001, 1e12)
        self.known.setValue(paper_mm * scale / _UNITS[unit])
        form.addRow("实际长度", self.known)
        self.write = QCheckBox("将尺寸线和数值标注到 PDF")
        self.write.setChecked(writable)
        self.write.setEnabled(writable)
        layout.addWidget(self.write)
        info = QLabel("比例只在当前文档关闭前沿用。" if writable else "此文档未授权添加批注，可直接测量。")
        info.setStyleSheet("color:#647084;")
        layout.addWidget(info)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.ok = buttons.button(QDialogButtonBox.Ok)
        self.ok.setText("确定")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.unit.currentIndexChanged.connect(self._refresh)
        self.scale.valueChanged.connect(self._refresh)
        self.known.valueChanged.connect(self._refresh)
        self.calibrate.toggled.connect(self._refresh)
        self._refresh()

    def _refresh(self):
        calibrating = self.calibrate.isChecked()
        self.scale.setEnabled(not calibrating)
        self.known.setEnabled(calibrating)
        unit = self.unit.currentText()
        self.known.setSuffix(" " + unit)
        if calibrating and self.sender() is not self.unit:
            length = self.known.value()
            self.factor = length * _UNITS[unit] / self.paper_mm
            self.scale.blockSignals(True)
            self.scale.setValue(self.factor)
            self.scale.blockSignals(False)
        else:
            self.factor = self.scale.value()
            length = self.paper_mm * self.factor / _UNITS[unit]
            self.known.blockSignals(True)
            self.known.setValue(length)
            self.known.blockSignals(False)
        valid = self.scale.minimum() <= self.factor <= self.scale.maximum()
        self.ok.setEnabled(valid)
        self.distance.setText(f"{_number(length)} {unit}" if valid else "校准比例超出范围")


def _mark(page, start, end, caption, scale):
    # MuPDF draws the caption in the line direction. Keep it upright in the
    # current view, even if the gesture went from right to left.
    a, b = start * page.rotation_matrix, end * page.rotation_matrix
    if b.x < a.x or (b.x == a.x and b.y > a.y):
        start, end = end, start
    line = page.add_line_annot(start, end)
    line.set_colors(stroke=(0.14, 0.36, 0.71))
    line.set_border(width=1)
    line.set_line_ends(fitz.PDF_ANNOT_LE_SLASH, fitz.PDF_ANNOT_LE_SLASH)
    line.set_info(content=caption, subject=f"长度测量 · 1 ∶ {scale:.9g}")
    pdf = page.parent
    pdf.xref_set_key(line.xref, "IT", "/LineDimension")
    pdf.xref_set_key(line.xref, "Cap", "true")
    pdf.xref_set_key(line.xref, "CP", "/Top")
    line.update()
    # Short lines can clip the last characters of MuPDF's native caption.
    # Expand the appearance and annotation together, keeping a 1:1 transform.
    if line.get_text().strip() != caption:
        bbox = pdf.xref_get_key(line.xref, "AP/N/BBox")[1]
        bounds = fitz.Rect(list(map(float, bbox[1:-1].split())))
        pad = fitz.get_text_length(caption, fontsize=12) / 2
        bounds += (-pad, -pad, pad, pad)
        value = "[" + " ".join(f"{v:.5f}" for v in bounds) + "]"
        ap = int(pdf.xref_get_key(line.xref, "AP/N")[1].split()[0])
        pdf.xref_set_key(ap, "BBox", value)
        pdf.xref_set_key(line.xref, "Rect", value)


def measure(parent, doc, index, points):
    """Return True only if a measurement was written to the PDF."""
    start, end = map(fitz.Point, points)
    paper_mm = math.dist(start, end) * 25.4 / 72
    if not math.isfinite(paper_mm) or paper_mm <= 0:
        raise ValueError("请拖出一段有长度的直线。")
    scale, unit = _session.get(doc, (1.0, "mm"))
    dialog = _MeasureDialog(parent, paper_mm, scale, unit, doc.allowed(fitz.PDF_PERM_ANNOTATE))
    try:
        if not dialog.exec():
            return False
        if dialog.write.isChecked():
            with doc.change("添加尺寸线", fitz.PDF_PERM_ANNOTATE):
                _mark(doc.pdf[index], start, end, dialog.distance.text(), dialog.factor)
        _session[doc] = dialog.factor, dialog.unit.currentText()
        return dialog.write.isChecked()
    finally:
        dialog.deleteLater()

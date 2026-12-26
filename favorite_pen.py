"""Edit one favorite independently of the toolbar pen and other favorites."""

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, qGray
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from panels import PENS, opacity_input, palette_button, pen_values, width_input
from style import BRAND, icon


class _Sample(QWidget):
    def __init__(self, form):
        super().__init__(form)
        self.form = form
        self.setFixedHeight(74)

    def paintEvent(self, event):
        tool, color, width, opacity = self.form.values()
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing)
            p.setBrush(Qt.white)
            p.setPen(QColor("#dbe2eb"))
            p.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 8, 8)
            center = self.rect().center()
            for dy in (-17, 0, 17):
                p.drawLine(12, center.y() + dy, self.width() - 12, center.y() + dy)
            if tool in ("marker", "highlight"):
                p.setPen(QColor("#34465a"))
                p.drawText(self.rect(), Qt.AlignCenter, f"荧光笔预览  {BRAND}")
            p.setOpacity(opacity)
            p.setPen(QPen(QColor(color), min(width, 34), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            if tool == "ink":
                path = QPainterPath()
                path.moveTo(35, 44)
                path.cubicTo(90, -6, 85, 68, 126, 42)
                path.cubicTo(206, -12, 134, 77, 211, 39)
                path.cubicTo(256, 14, 250, 51, self.width() - 35, 32)
                p.drawPath(path)
            elif tool in ("rect", "ellipse", "polygon"):
                area = self.rect().adjusted(38, 19, -38, -19)
                if tool == "rect":
                    p.drawRect(area)
                elif tool == "ellipse":
                    p.drawEllipse(area)
                else:
                    p.drawPolygon(
                        [area.bottomLeft(), area.center() - QPoint(0, 18), area.bottomRight()]
                    )
            elif tool == "text":
                font = p.font()
                font.setPixelSize(min(45, max(8, round(width * 1.3))))
                p.setFont(font)
                p.drawText(self.rect(), Qt.AlignCenter, BRAND)
            else:
                p.drawLine(36, center.y(), self.width() - 36, center.y())
        finally:
            p.end()


class _FavoriteDialog(QDialog):
    def __init__(self, parent, slot, values, default, current, kinds):
        super().__init__(parent)
        self.setWindowTitle(f"设置常用笔 {slot + 1}")
        self.setMinimumWidth(396)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 18, 20, 18)
        outer.setSpacing(13)
        self.kind = QComboBox()
        for name in kinds:
            self.kind.addItem(icon(PENS[name][0]), PENS[name][1], name)
        self.color = palette_button(values[1])
        self.weight = width_input(values[2])
        self.opacity = opacity_input(values[3])
        sample = _Sample(self)
        outer.addWidget(sample)
        quick = QHBoxLayout()
        outer.addLayout(quick)
        use = QPushButton("使用当前画笔")
        use.setEnabled(current[0] in kinds)
        use.clicked.connect(lambda: self.load(current))
        reset = QPushButton("恢复此笔默认值")
        reset.clicked.connect(lambda: self.load(default))
        quick.addWidget(use)
        quick.addWidget(reset)
        row = QHBoxLayout()
        outer.addLayout(row)
        self.swatches = []
        for c in ("#172334", "#235db4", "#d73e32", "#188660", "#854bc2", "#f99813", "#ffd125"):
            button = QPushButton()
            button.setAutoDefault(False)
            button.setAccessibleName(c)
            button.setStyleSheet(
                f"QPushButton{{background:{c}; padding:0; min-height:34px; border:4px solid #f8f9fb; border-radius:21px;}}"
                "QPushButton:hover{border-color:#dbe1e9;}"
            )
            button.setFixedSize(42, 42)
            button.clicked.connect(lambda checked=False, color=c: self.set_color(color))
            row.addWidget(button)
            self.swatches.append(button)
        form = QFormLayout()
        form.setSpacing(10)
        outer.addLayout(form)
        form.addRow("工具", self.kind)
        form.addRow("颜色", self.color)
        form.addRow("粗细 / 字号", self.weight)
        form.addRow("不透明度", self.opacity)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("保存并使用")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)
        self.kind.currentIndexChanged.connect(self.change_kind)
        self.color.clicked.connect(lambda: self.set_color(self.color.color))
        self.weight.valueChanged.connect(sample.update)
        self.opacity.valueChanged.connect(sample.update)
        self.sample = sample
        self.load(values)

    def change_kind(self):
        tool = self.kind.currentData()
        self.load((tool, *pen_values(tool)))

    def set_color(self, value):
        self.color.color = value
        self.color.refresh()
        color = "#263648" if qGray(QColor(value).rgb()) > 155 else "#ffffff"
        self.color.setStyleSheet(self.color.styleSheet() + f" color:{color};")
        for button in self.swatches:
            selected = button.accessibleName() == value.lower()
            button.setIcon(icon("Check", color) if selected else QIcon())
        self.sample.update()

    def load(self, values):
        name, color, width, opacity = values
        self.kind.blockSignals(True)
        self.kind.setCurrentIndex(self.kind.findData(name))
        self.kind.blockSignals(False)
        self.set_color(color)
        self.weight.setValue(width)
        self.opacity.setValue(round(100 * opacity))

    def values(self):
        return (
            self.kind.currentData(),
            self.color.color,
            self.weight.value(),
            self.opacity.value() / 100,
        )


def edit_favorite(parent, slot, values, default, current, kinds):
    dialog = _FavoriteDialog(parent, slot, values, default, current, kinds)
    try:
        if dialog.exec():
            return dialog.values()
    finally:
        dialog.deleteLater()

"""Touch controls for the pen, highlighter and eraser, anchored over the dial."""

from PySide6.QtCore import QEvent, QPoint, QSettings, QSignalBlocker, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QSlider,
    QStackedWidget,
    QStyle,
    QStyleOptionSlider,
    QVBoxLayout,
    QWidget,
)

from dial import PaletteButton, _PRESS, _TABLET, _TOUCH, _touch_mouse
from panels import PENS, pen_values
from style import icon, INK, ORANGE

# Slider values are tenths of a point, matching the precise width input.
RANGES = {"ink": (5, 80), "marker": (20, 320), "eraser": (40, 600)}
COLORS = {
    "#172334": "墨黑",
    "#235db4": "蓝色",
    "#d73e32": "红色",
    "#188660": "绿色",
    "#854bc2": "紫色",
    "#f99813": "橙色",
    "#ffd125": "黄色",
}


class WidthSlider(QSlider):
    """Use the whole height of the track for taps and drags."""

    def __init__(self):
        super().__init__(Qt.Horizontal)
        self.setAccessibleName("粗细")
        self.setAttribute(Qt.WA_AcceptTouchEvents)
        self.setFixedHeight(46)
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet("""
            QSlider::groove:horizontal {height:6px;background:#dfe6ef;border-radius:3px;}
            QSlider::sub-page:horizontal {background:#d94b27;border-radius:3px;}
            QSlider::handle:horizontal {background:white;border:3px solid #d94b27;
                width:20px;margin:-10px 0;border-radius:13px;}
            QSlider::handle:horizontal:pressed {background:#ffe1d5;}
        """)

    def event(self, e):
        if _touch_mouse(e):
            e.accept()
            return True
        kind = e.type()
        if kind in (QEvent.TouchCancel, QEvent.Hide, QEvent.WindowDeactivate):
            self.setSliderDown(False)
            if kind == QEvent.TouchCancel:
                e.accept()
                return True
        if kind in _TOUCH:
            if len(e.points()) != 1:
                self.setSliderDown(False)
                e.accept()
                return True
            x = e.points()[0].position().x()
        elif kind in _TABLET or kind in (
            QEvent.MouseButtonPress,
            QEvent.MouseButtonDblClick,
            QEvent.MouseMove,
            QEvent.MouseButtonRelease,
        ):
            if kind not in _TABLET and kind != QEvent.MouseMove and e.button() != Qt.LeftButton:
                return super().event(e)
            x = e.position().x()
        else:
            return super().event(e)
        e.accept()
        if kind in _PRESS:
            option = QStyleOptionSlider()
            self.initStyleOption(option)
            handle = self.style().subControlRect(QStyle.CC_Slider, option, QStyle.SC_SliderHandle, self)
            self.span = max(1, self.width() - handle.width())
            self.offset = handle.width() / 2
            if handle.left() <= x <= handle.right():
                # A tap on the thumb must preserve even sub-pixel values.
                self.offset = x - self.span * (self.value() - self.minimum()) / (
                    self.maximum() - self.minimum()
                )
            self.setSliderDown(True)
        if self.isSliderDown():
            self.setValue(
                round(self.minimum() + (x - self.offset) * (self.maximum() - self.minimum()) / self.span)
            )
            if kind in (QEvent.TouchEnd, QEvent.TabletRelease, QEvent.MouseButtonRelease):
                self.setSliderDown(False)
        return True


class StrokeSample(QWidget):
    def __init__(self, panel):
        super().__init__()
        self.panel = panel
        self.setFixedSize(92, 40)

    def paintEvent(self, event):
        panel = self.panel
        size = min(34, max(1, panel.slider.value() / 10 * 1.4))
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            if panel.kind == "eraser":
                p.setPen(QPen(QColor("#93a2b4"), 1.5))
                p.setBrush(QColor("#edf1f7"))
                p.drawEllipse(self.rect().center(), round(size / 2), round(size / 2))
            else:
                p.setOpacity(panel.opacity)
                p.setPen(QPen(QColor(panel.color), size, Qt.SolidLine, Qt.RoundCap))
                p.drawLine(18, 20, self.width() - 18, 20)


class PenPanel(QFrame):
    def __init__(self, wheel, anchor=None):
        super().__init__(wheel.win)
        self.wheel = wheel
        self.anchor = anchor
        self.view = wheel.view
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setAttribute(Qt.WA_NoMousePropagation)
        self.setAttribute(Qt.WA_AcceptTouchEvents)
        self.setObjectName("penPanel")
        self.setStyleSheet("""
            QFrame#penPanel {background:#ffffff;border:1px solid #b5c1cf;border-radius:16px;}
            QLabel {color:#202e42;font-size:15px;font-weight:600;}
            QPushButton {background:#f1f4f8;padding:0;min-height:0;border:none;color:#2e4056;border-radius:9px;font-size:14px;}
            QPushButton[flat="true"] {background:transparent;color:#52637a;font-size:13px;min-height:44px;}
            QPushButton:hover {background:#e7edf5;}
            QPushButton:checked {background:#ffede5;border:1px solid #ef9672;color:#ae3c1b;}
            QPushButton:pressed {background:#ffdbca;}
        """)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 8, 12, 12)
        outer.setSpacing(7)
        header = QHBoxLayout()
        self.back = self.button("返回笔盘", self.go_back, "ChevronLeft", flat=True, icon_only=True)
        self.title = QLabel("快速调笔")
        self.settings = self.button("笔盘设置", self.manage, flat=True)
        self.settings.setFixedWidth(80)
        self.back.setVisible(anchor is None)
        self.settings.setVisible(anchor is None)
        self.close_button = self.button("收起", self.close, "X", flat=True, icon_only=True)
        header.addWidget(self.back)
        header.addWidget(self.title, 1)
        header.addWidget(self.settings)
        header.addWidget(self.close_button)
        outer.addLayout(header)
        self.pages = QStackedWidget()
        outer.addWidget(self.pages)
        self.pages.addWidget(self.adjustments())
        self.setFixedSize(360, 290)
        self.sync()
        self.place()
        QApplication.instance().installEventFilter(self)

    def button(self, text, callback, symbol=None, *, flat=False, icon_only=False):
        b = PaletteButton(self, self.wheel, callback)
        b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        b.setFixedHeight(44)
        b.setAccessibleName(text)
        b.setProperty("flat", flat)
        if symbol:
            b.setIcon(icon(symbol))
            b.setIconSize(QSize(19, 19))
        if icon_only:
            b.setFixedWidth(44)
            b.setToolTip(text)
        else:
            b.setText(text)
        return b

    def adjustments(self):
        page = QWidget()
        grid = QGridLayout(page)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(6)

        def row(index, buttons):
            layout = QHBoxLayout()
            layout.setSpacing(4)
            for b in buttons:
                layout.addWidget(b, 1)
            grid.addLayout(layout, index, 0)

        self.tools = {
            k: self.button(label, lambda name=k: self.choose(name), PENS[k][0])
            for k, label in (("ink", "钢笔"), ("marker", "荧光笔"), ("eraser", "橡皮擦"))
        }
        self.colors = {}
        for color, name in COLORS.items():
            b = self.button(name, lambda c=color: self.apply(color=c), icon_only=True)
            b.setStyleSheet(
                f"QPushButton{{background:{color};border-radius:22px;border:6px solid white;}}"
                "QPushButton:pressed{border-width:3px;}"
            )
            self.colors[color] = b
        self.modes = {
            p: self.button(label, lambda mode=p: self.apply(partial=mode))
            for p, label in ((True, "局部擦除"), (False, "整笔擦除"))
        }
        for b in (*self.tools.values(), *self.modes.values()):
            b.setCheckable(True)
        row(0, self.tools.values())
        row(1, [*self.colors.values(), *self.modes.values()])
        self.slider = WidthSlider()
        self.slider.valueChanged.connect(self.width_changed)
        self.slider.sliderReleased.connect(lambda: self.apply(width=self.slider.value() / 10))
        self.current = QLabel()
        self.current.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.current.setFixedWidth(64)
        self.current.setStyleSheet("font-size:14px;color:#273649;")
        track = QHBoxLayout()
        label = QLabel("粗细")
        label.setStyleSheet("font-size:14px;font-weight:400;padding-left:6px;")
        track.addWidget(label)
        track.addWidget(self.slider, 1)
        track.addWidget(self.current)
        grid.addLayout(track, 2, 0)
        self.sample = StrokeSample(self)
        self.info = QLabel()
        self.info.setStyleSheet("font-size:13px;color:#58687d;font-weight:400;")
        self.detail = self.button("详细设置", self.details, "Settings2", flat=True)
        self.detail.setFixedWidth(106)
        foot = QHBoxLayout()
        foot.addWidget(self.sample)
        foot.addWidget(self.info, 1)
        foot.addWidget(self.detail)
        grid.addLayout(foot, 3, 0)
        return page

    def sync(self):
        v = self.view
        self.kind = v.tool_name if v.tool_name in RANGES else "ink"
        color, width, opacity = (
            (v.color, v.pen_width, v.opacity) if v.tool_name == self.kind else pen_values(self.kind)
        )
        eraser = self.kind == "eraser"
        for k, b in self.tools.items():
            b.setChecked(k == self.kind)
            b.setIcon(icon(PENS[k][0], ORANGE if k == self.kind else INK))
        for c, b in self.colors.items():
            b.setVisible(not eraser)
            b.setIcon(
                icon("Check", INK if c in ("#ffd125", "#f99813") else "white") if c == color else QIcon()
            )
        for mode, b in self.modes.items():
            b.setVisible(eraser)
            b.setChecked(mode == v.partial_erase)
        self.color, self.opacity = color, opacity
        self.info.setText(
            ("局部擦除" if v.partial_erase else "整笔擦除") if eraser else f"不透明度  {opacity:.0%}"
        )
        value = round(width * 10)
        low, high = RANGES[self.kind]
        with QSignalBlocker(self.slider):
            self.slider.setRange(min(low, value), max(high, value))
            self.slider.setValue(value)
        self.show_width(value)

    def show_width(self, value):
        self.current.setText(f"{value / 10:g} pt")
        self.sample.update()

    def width_changed(self, value):
        if self.slider.isSliderDown():
            self.show_width(value)
        else:
            self.apply(width=value / 10)

    def choose(self, kind):
        if self.view.tool_name != kind:
            self.wheel.win.pick(kind, False)
        else:
            self.sync()

    def apply(self, *, color=None, width=None, partial=None):
        v = self.view
        if self.kind != v.tool_name:
            self.wheel.win.pick(self.kind, False)
        prefs = QSettings()
        if partial is not None:
            prefs.setValue("partial_erase", partial)
        if color is not None:
            prefs.setValue(self.kind + "/color", color)
        if width is not None:
            prefs.setValue(self.kind + "/width", float(width))
        v.set_tool(self.kind, color, width)
        self.wheel.win.sync_pen()

    def details(self):
        self.choose(self.kind)
        self.close()
        self.wheel.win.edit_pen()

    def manage(self):
        wheel = self.wheel
        if self.pages.count() == 1:
            page = QWidget()
            grid = QGridLayout(page)
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setSpacing(6)
            for n, (tool, color, width, _) in enumerate(wheel.favorites):
                b = self.button(f"常用笔 {n + 1}", lambda i=n: self.run(lambda: wheel.customize(i)))
                b.setIcon(icon(PENS[tool][0], color))
                b.setToolTip(f"{PENS[tool][1]}  {width:g} pt")
                grid.addWidget(b, 0, n * 2, 1, 2)
            for i, (text, sym, fn) in enumerate(
                (
                    ("收起笔条" if wheel.pinned else "固定笔条", "Pin", wheel.toggle_pin),
                    ("移到右侧" if wheel.left else "移到左侧", "ArrowLeftRight", wheel.flip),
                    ("重置常用笔", "RotateCcw", self.reset_pens),
                    ("隐藏笔盘", "EyeOff", lambda: wheel.win.set_dial_visible(False)),
                )
            ):
                grid.addWidget(
                    self.button(text, lambda f=fn: self.run(f), sym), 1 + i // 2, (i % 2) * 3, 1, 3
                )
            self.pages.addWidget(page)
        self.title.setText("笔盘设置")
        self.settings.hide()
        self.pages.setCurrentIndex(1)

    def reset_pens(self):
        QSettings().remove("preset")
        self.wheel.refresh()

    def run(self, action):
        self.close()
        action()

    def go_back(self):
        if self.pages.currentIndex():
            self.pages.setCurrentIndex(0)
            self.settings.show()
            self.title.setText("快速调笔")
        else:
            self.run(self.wheel.toggle)

    def place(self):
        win = self.wheel.win
        vp = self.view.viewport()
        origin = vp.mapTo(win, QPoint())
        x = origin.x() + 10 if self.wheel.left else origin.x() + vp.width() - self.width() - 10
        if self.wheel.pinned:
            x += (self.wheel.width() + 8) * (1 if self.wheel.left else -1)
        y = origin.y() + round(vp.height() * self.wheel.height_fraction) - self.height() // 2
        if self.anchor is not None:
            x = self.anchor.mapTo(win, self.anchor.rect().center()).x() - self.width() // 2
            y = origin.y() + 6
        left = max(4, min(x, win.width() - self.width() - 4))
        top = max(4, min(origin.y() + 6, win.height() - self.height() - 4))
        bottom = min(win.height() - self.height() - 4, origin.y() + vp.height() - self.height() - 6)
        self.move(left, max(top, min(y, bottom)))

    def event(self, e):
        if e.type() in _TOUCH:
            e.accept()
            return True
        return super().event(e)

    def eventFilter(self, obj, e):
        if (
            e.type() in _PRESS
            and not _touch_mouse(e)
            and isinstance(obj, QWidget)
            and obj.window() is self.window()
        ):
            if (
                obj is not self
                and obj is not self.wheel.edit
                and obj is not self.anchor
                and not self.isAncestorOf(obj)
            ):
                self.close()
        elif e.type() == QEvent.Hide and obj in (self.wheel, self.anchor, self.view):
            self.close()
        elif (obj is self.view or obj is self.anchor) and e.type() in (QEvent.Resize, QEvent.Move):
            self.place()
        return False

    def closeEvent(self, e):
        QApplication.instance().removeEventFilter(self)
        self.wheel.quick = None
        super().closeEvent(e)

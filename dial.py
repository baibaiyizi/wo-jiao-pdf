"""A movable radial palette with an optional one-tap favorites strip."""

from math import ceil, cos, hypot, pi, sin

from PySide6.QtCore import QEvent, QPoint, QRectF, QSettings, Qt, QTimer
from PySide6.QtGui import QColor, QInputDevice, QMouseEvent, QPainter, QPen, QRegion
from PySide6.QtWidgets import QApplication, QPushButton, QWidget

from panels import PENS, setting
from style import icon

SLOTS = [
    ("ink", "#235db4", 1.8, 1.0),
    ("ink", "#d73e32", 2.2, 1.0),
    ("marker", "#ffd125", 13.0, 0.38),
]
TOOLS = ("eraser", "note", "rect", "select", "pan")
STRIP_TOOLS = ("lasso", "text", "highlight", "underline", "strikeout", "line", "arrow", "ellipse")
CUSTOM = (
    "ink",
    "marker",
    "rect",
    "ellipse",
    "line",
    "arrow",
    "underline",
    "highlight",
    "text",
    "strikeout",
)


def preset(n):
    return tuple(setting(f"preset/{n}/{i}", v) for i, v in enumerate(SLOTS[n]))


def _pen(view):
    return view.tool_name, view.color, float(view.pen_width), float(view.opacity)


def store_preset(n, v):
    prefs = QSettings()
    for i, value in enumerate(_pen(v)):
        prefs.setValue(f"preset/{n}/{i}", value)


_TABLET = (QEvent.TabletPress, QEvent.TabletMove, QEvent.TabletRelease)
_TOUCH = (QEvent.TouchBegin, QEvent.TouchUpdate, QEvent.TouchEnd, QEvent.TouchCancel)
_PRESS = (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick, QEvent.TouchBegin, QEvent.TabletPress)
_RELEASE = (QEvent.MouseButtonRelease, QEvent.TouchEnd, QEvent.TouchCancel, QEvent.TabletRelease)


def _touch_mouse(event):
    # Windows can send a second click after TouchEnd, even with source()
    # NotSynthesized. The original position now hits another tool or the PDF.
    return isinstance(event, QMouseEvent) and event.device().type() == QInputDevice.DeviceType.TouchScreen


class PaletteButton(QPushButton):
    """Handle native tablet and touch events here so a tap never inks the page."""

    def __init__(self, parent, wheel, callback, options=None):
        super().__init__(parent)
        self.wheel = wheel
        self.setAutoDefault(False)
        self.setAttribute(Qt.WA_AcceptTouchEvents)
        self.setFocusPolicy(Qt.NoFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.clicked.connect(lambda: callback())
        self.anchor = None
        self.options = options
        self.hold = QTimer(self, singleShot=True, interval=550)
        self.hold.timeout.connect(self._options)
        if options:
            self.setContextMenuPolicy(Qt.CustomContextMenu)
            self.customContextMenuRequested.connect(self._options)

    def _options(self):
        self.anchor = None
        self.setDown(False)
        self.options()

    def cancel(self):
        self.hold.stop()
        if self.anchor is not None and self.moved and self.parentWidget() is self.wheel.track:
            self.wheel.scroll_strip(-self.wheel.track.y(), snap=True)
        self.anchor = None
        self.setDown(False)

    def event(self, e):
        kind = e.type()
        if _touch_mouse(e):
            e.accept()
            return True
        if kind in (QEvent.Hide, QEvent.WindowDeactivate) and hasattr(self, "hold"):
            self.cancel()
        if kind in _TOUCH:
            e.accept()
            if kind == QEvent.TouchCancel or len(e.points()) != 1:
                self.cancel()
                return True
            pt = e.points()[0].globalPosition().toPoint()
            source = "touch"
        elif kind in _TABLET:
            pt = e.globalPosition().toPoint()
            source = "pen"
        elif kind in (
            QEvent.MouseButtonPress,
            QEvent.MouseButtonDblClick,
            QEvent.MouseMove,
            QEvent.MouseButtonRelease,
        ):
            if kind != QEvent.MouseMove and e.button() != Qt.LeftButton:
                return super().event(e)
            pt = e.globalPosition().toPoint()
            source = "mouse" if e.source() == Qt.MouseEventNotSynthesized else "synthesized"
        else:
            return super().event(e)
        e.accept()
        wheel = self.wheel
        if kind in _PRESS:
            if self.anchor is not None or wheel.writing or wheel.view._pen_down:
                return True
            self.anchor, self.start, self.moved = pt, wheel.pos(), False
            self.scroll_start = -wheel.track.y()
            self.source = source
            self.setDown(True)
            if self.options:
                self.hold.start()
        elif self.anchor is not None and self.source == source:
            delta = pt - self.anchor
            threshold = 20 if source in ("touch", "synthesized") else QApplication.startDragDistance()
            if hypot(delta.x(), delta.y()) >= threshold:
                self.moved = True
                self.hold.stop()
            if self.moved and self is wheel.center:
                wheel.drag_to(self.start + delta)
            elif self.moved and self.parentWidget() is wheel.track:
                self.setDown(False)
                wheel.scroll_strip(self.scroll_start - delta.y(), snap=kind in _RELEASE)
            if kind in _RELEASE:
                self.anchor = None
                self.hold.stop()
                self.setDown(False)
                if self.moved and self is wheel.center:
                    wheel.dock()
                elif not self.moved and self.rect().adjusted(-8, -8, 8, 8).contains(self.mapFromGlobal(pt)):
                    self.click()
        return True


class DialButton(PaletteButton):
    def __init__(self, wheel, callback, options=None):
        super().__init__(wheel, wheel, callback, options)
        self.stroke = None
        self.setStyleSheet("QPushButton {background: transparent; border:none; padding:0;}")

    def decorate(self, symbol, label, *, selected=False, light=False, color=None, width=0):
        self.light = light
        self.stroke = (color, width) if color else None
        self.setIcon(icon(symbol, "#23364b" if light else "#f6f8fb"))
        self.setToolTip(label)
        self.setAccessibleName(label)
        self.setChecked(selected)
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        d = self.width()
        area = QRectF(1.5, 1.5, d - 3, d - 3)
        bg = "#ffffff" if self.light else "#384a61"
        if self.isDown() or self.underMouse():
            bg = "#ffede4" if self.light else "#516882"
        p.setBrush(QColor(bg))
        p.setPen(QPen(QColor("#ff774e"), 3) if self.isChecked() else Qt.NoPen)
        p.drawEllipse(area)
        glyph = round(d * 0.47)
        top = (d - glyph) // 2 - (3 if self.stroke else 0)
        self.icon().paint(p, (d - glyph) // 2, top, glyph, glyph)
        if self.stroke:
            color, width = self.stroke
            y = round(d * 0.77)
            size = min(6, max(2, width * 0.45 + 1))
            if QColor(color).lightness() > 190:
                p.setPen(QPen(QColor("#8190a4"), size + 1.5, Qt.SolidLine, Qt.RoundCap))
                p.drawLine(d // 3, y, d - d // 3, y)
            p.setPen(QPen(QColor(color), size, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(d // 3, y, d - d // 3, y)
        p.end()


class Wheel(QWidget):
    def __init__(self, win, view):
        # Siblings get independent touch sequences. A second finger on a
        # child of the viewport would instead become a pinch on the page.
        super().__init__(view)
        self.win, self.view = win, view
        self.setAttribute(Qt.WA_AcceptTouchEvents)
        self.setAttribute(Qt.WA_NoMousePropagation)
        self.opened = self.writing = False
        self.quick = None
        self.clip = QWidget(self)
        self.track = QWidget(self.clip)
        self.extra = []
        self.center = DialButton(self, self.toggle, self.config)
        self.center.setCheckable(True)
        self.ring = []
        for j, name in enumerate(("ink", "ink", "marker", *TOOLS)):
            options = None
            if j < 3:
                options = lambda slot=j: self.customize(slot)
            elif name == "eraser":
                options = self.eraser_settings
            button = DialButton(self, lambda n=j, k=name: self.select(n, k), options)
            button.setCheckable(True)
            self.ring.append(button)
        self.edit = DialButton(self, self.config)
        self.edit.decorate("Settings2", "快速调笔 · 颜色、粗细和橡皮擦", light=True)
        self.pin = DialButton(self, self.toggle_pin)
        self.pin.setCheckable(True)
        self.resume = QTimer(self, singleShot=True, interval=180)
        self.resume.timeout.connect(self.restore)
        self.refresh()
        view.viewport().installEventFilter(self)
        self.setVisible(setting("wheel/show", True))

    def customize(self, slot):
        from favorite_pen import edit_favorite

        values = edit_favorite(self, slot, preset(slot), SLOTS[slot], _pen(self.view), CUSTOM)
        if values:
            self.view.set_tool(*values)
            store_preset(slot, self.view)
            self.opened = False
            self.win.sync_pen()
            self.view.setFocus()

    def eraser_settings(self):
        self.win.pick("eraser", False)
        self.config()

    def config(self, anchor=None):
        from pen_panel import PenPanel

        if self.quick:
            self.quick.close()
            return
        self.opened = False
        self.refresh()
        self.quick = PenPanel(self, anchor)
        self.quick.show()
        self.quick.raise_()

    def select(self, j, k):
        if self.pinned and self.opened:
            size = self.track.width()
            top = -self.track.y()
            if not top <= j * size <= top + self.clip.height() - size:
                self.scroll_strip(j * size, snap=True)
        self.opened = False
        if j < 3:
            self.view.set_tool(*self.favorites[j])
            self.win.sync_pen()
        else:
            self.win.pick(k, False)
        self.view.setFocus()

    def toggle(self):
        self.opened = not self.opened
        self.refresh()

    def toggle_pin(self):
        QSettings().setValue("wheel/pinned", not self.pinned)
        self.track.move(0, 0)
        self.opened = False
        self.refresh()

    def flip(self):
        QSettings().setValue("wheel/left", not self.left)
        self.refresh()

    def drag_to(self, pos):
        panel = self.view.viewport().geometry()
        self.move(
            max(panel.left(), min(panel.right() + 1 - self.width(), pos.x())),
            max(panel.top(), min(panel.bottom() + 1 - self.height(), pos.y())),
        )

    def dock(self):
        panel = self.view.viewport()
        center = self.geometry().center() - panel.pos()
        prefs = QSettings()
        prefs.setValue("wheel/left", center.x() < panel.width() / 2)
        prefs.setValue("wheel/height", max(0.05, min(0.95, center.y() / max(1, panel.height()))))
        self.refresh()

    def event(self, e):
        if e.type() in _TABLET + _TOUCH:
            # On touch screens a contact may be delivered to the palette
            # background. Keep the initial target even if the finger moves.
            if e.type() in _PRESS:
                point = e.points()[0] if e.type() == QEvent.TouchBegin else e
                pos = self.mapFromGlobal(point.globalPosition().toPoint())
                self.target = self.childAt(pos)
            if getattr(self, "target", None):
                self.target.event(e)
            if e.type() in _RELEASE:
                self.target = None
            e.accept()
            return True
        return super().event(e)

    def eventFilter(self, obj, e):
        if _touch_mouse(e):
            e.accept()
            return True
        t = e.type()
        if t == QEvent.Resize:
            self.place()
        elif self.writing and t in _RELEASE:
            self.resume.start()
        elif self.writing and t in (QEvent.Hide, QEvent.WindowDeactivate):
            self.restore()
        elif t == QEvent.TabletMove and not e.buttons() and not e.pressure():
            return False
        elif t in _PRESS or t in (QEvent.MouseMove, QEvent.TabletMove, QEvent.TouchUpdate):
            if self.opened and t in _PRESS:
                self.toggle()
            if not self.isVisible() or self.view.tool_name not in ("ink", "marker", "eraser", "lasso"):
                return False
            if t in _TOUCH:
                if not self.view.finger_ink or len(e.points()) != 1:
                    return False
                pos = e.points()[0].position()
            else:
                if t == QEvent.TabletMove and not self.view._pen_down:
                    return False
                if t not in _TABLET and not e.buttons() & Qt.LeftButton:
                    return False
                pos = e.position()
            # Leave the tools accessible between strokes on the far side of
            # the page. Move them out only when the stroke approaches them.
            if not self.writing and self.geometry().adjusted(-64, -64, 64, 64).contains(
                pos.toPoint() + obj.pos()
            ):
                self.writing = True
                self.setAttribute(Qt.WA_TransparentForMouseEvents)
                self.move(-self.width() - 10, 0)
                # A tool switch or focus change may consume the release.
                self.resume.start()
        return False

    def restore(self):
        if self.isVisible() and (self.view._pen_down or self.view.drag):
            self.resume.start()
            return
        self.writing = False
        self.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        self.place()

    def refresh(self):
        self.left = setting("wheel/left", False)
        self.height_fraction = setting("wheel/height", 0.67)
        self.pinned = setting("wheel/pinned", False)
        if self.pinned and not self.extra:
            for name in STRIP_TOOLS:
                button = DialButton(self, lambda k=name: self.win.pick(k, False))
                button.setParent(self.track)
                button.setCheckable(True)
                self.extra.append(button)
        self.favorites = [preset(i) for i in range(3)]
        current = _pen(self.view)
        kind, color, width, opacity = current
        label = PENS[kind][1]
        if kind in CUSTOM:
            label += f" · {width:g} pt · {round(opacity * 100)}%"
        if self.opened or self.pinned:
            title = "收起笔盘" if self.opened else "展开笔盘"
            self.center.decorate("X" if self.opened else "Grip", title + " · 长按快速调笔，拖动换边")
        else:
            self.center.decorate(
                PENS[kind][0],
                f"快捷笔盘 · {label} · 长按快速调笔，拖动换边",
                selected=True,
                light=True,
                color=color if kind in CUSTOM else None,
                width=width,
            )
        self.pin.decorate(
            "PinOff" if self.pinned else "Pin",
            "收起常用笔条" if self.pinned else "固定常用笔条",
            selected=self.pinned,
        )
        match = self.favorites.index(current) if current in self.favorites else -1
        for j, b in enumerate(self.ring):
            if j < 3:
                values = self.favorites[j]
                name, c, w, o = values
                title = f"常用笔 {j + 1} · {PENS[name][1]} {w:g} pt · {round(o * 100)}% · 长按设置"
                b.decorate(PENS[name][0], title, selected=j == match, light=True, color=c, width=w)
            else:
                name = TOOLS[j - 3]
                b.decorate(PENS[name][0], PENS[name][1], selected=name == kind)
        for name, b in zip(STRIP_TOOLS, self.extra):
            b.decorate(PENS[name][0], PENS[name][1], selected=name == kind)
        self.place()
        self.update()
        if self.quick:
            self.quick.sync()

    def place(self):
        if self.writing:
            return
        panel = self.view.viewport()
        w, h = panel.width(), panel.height()
        self.round = self.opened and min(w, h) >= 248
        pinned = self.pinned and not self.opened
        parent = self.track if pinned else self
        for button in self.ring:
            if button.parentWidget() is not parent:
                button.setParent(parent)
        self.clip.setVisible(pinned)
        active = [self.center]
        if self.opened:
            active += [*self.ring, self.pin, self.edit]
        elif self.pinned:
            active += [*self.ring, self.edit]
        for b in [*self.ring, self.pin, self.edit]:
            b.setVisible(b in active)

        def position(button, x, y, size):
            button.setFixedSize(size, size)
            button.move(round(x - size / 2), round(y - size / 2))

        if pinned:
            # Keep the grip and pen settings available while the middle scrolls.
            rows = max(1, min(4, (h - 10) // 44 - 2))
            size = max(1, min(46, w - 12, (h - 10) // (rows + 2)))
            self.setFixedSize(size + 12, size * (rows + 2) + 10)
            self.center.setFixedSize(size, size)
            self.center.move(6, 5)
            self.edit.setFixedSize(size, size)
            self.edit.move(6, self.height() - size - 5)
            self.clip.setGeometry(6, size + 5, size, size * rows)
            tools = self.ring + self.extra
            self.track.resize(size, len(tools) * size)
            for i, button in enumerate(tools):
                button.setFixedSize(size, size)
                button.move(0, i * size)
                button.show()
            self.scroll_strip(-self.track.y(), snap=True)
        elif self.round:
            self.setFixedSize(248, 248)
            position(self.center, 124, 109, 48)
            position(self.pin, 98, 160, 48)
            position(self.edit, 150, 160, 48)
            for j, b in enumerate(self.ring):
                angle = pi * j / 4 * (1 if self.left else -1)
                position(b, 124 + 93 * sin(angle), 124 - 93 * cos(angle), 48)
        elif len(active) == 1:
            size = max(1, min(w, h, 56))
            self.setFixedSize(size, size)
            position(self.center, size / 2, size / 2, size)
        else:
            # Prefer a vertical strip; a narrow floating window may need a grid.
            count = len(active)
            size, neg_cols = max(
                (min(46, (w - 10) // cols, (h - 10) // ceil(count / cols)), -cols)
                for cols in range(1, count + 1)
            )
            size, cols = max(1, size), -neg_cols
            self.setFixedSize(cols * size + 10, ceil(count / cols) * size + 10)
            for i, button in enumerate(active):
                position(button, 5 + (i % cols + 0.5) * size, 5 + (i // cols + 0.5) * size, size)
        if self.round or len(active) == 1:
            self.setMask(QRegion(self.rect(), QRegion.Ellipse))
        else:
            self.clearMask()
        x = 10 if self.left else w - self.width() - 10
        self.drag_to(panel.pos() + QPoint(x, round(h * self.height_fraction - self.height() / 2)))
        self.raise_()

    def scroll_strip(self, offset, *, snap=False):
        size = self.track.width()
        if snap:
            offset = round(offset / size) * size
        self.track.move(0, -max(0, min(offset, self.track.height() - self.clip.height())))
        self.update()

    def wheelEvent(self, e):
        if self.pinned and not self.opened:
            step = self.track.width()
            delta = e.pixelDelta().y() or round(e.angleDelta().y() * step / 120)
            self.scroll_strip(-self.track.y() - delta, snap=e.phase() == Qt.ScrollEnd)
            e.accept()
        else:
            super().wheelEvent(e)

    def paintEvent(self, e):
        if self.opened or self.pinned:
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#222f40"))
            if self.round:
                p.drawEllipse(self.rect())
            else:
                p.drawRoundedRect(self.rect(), 24, 24)
                if self.pinned and not self.opened:
                    scale = self.clip.height() / self.track.height()
                    p.setBrush(QColor("#a9bed6"))
                    p.drawRoundedRect(
                        QRectF(
                            self.width() - 5,
                            self.clip.y() - self.track.y() * scale,
                            3,
                            self.clip.height() * scale,
                        ),
                        1.5,
                        1.5,
                    )
            p.end()

"""Pen, touch and mouse interaction for the same page viewport."""

import math
import time
import pymupdf as fitz
from PySide6.QtCore import Qt, QEvent, QPointF, QLineF, QRectF, QTimer
from PySide6.QtGui import QPainter, QColor, QPen, QPolygonF, QGuiApplication, QPointingDevice
from PySide6.QtWidgets import QInputDialog, QMenu
from style import action
from lasso import select_ink

MARKS = {"highlight", "underline", "strikeout"}
SHAPES = {"rect", "ellipse", "line", "arrow", "polygon", "polyline"}
EDIT = {"edit_text", "edit_image", "redact", "edit_form", "add_link", "sign", "insert_text", "snapshot"}
TOUCH = {QEvent.TouchBegin, QEvent.TouchUpdate, QEvent.TouchEnd, QEvent.TouchCancel}
TABLET = {QEvent.TabletPress, QEvent.TabletMove, QEvent.TabletRelease}


def rgb(hexcode):
    return QColor(hexcode).getRgbF()[:3]


def _dist(pt, box):
    return max(box[0] - pt[0], pt[0] - box[2], 0) ** 2 + max(box[1] - pt[1], pt[1] - box[3], 0) ** 2


def text_lines(page):
    data = page.get_text("rawdict", flags=fitz.TEXTFLAGS_RAWDICT & ~fitz.TEXT_PRESERVE_IMAGES)
    out = []
    for b in data["blocks"]:
        for line in b.get("lines", []):
            chars = [c for span in line["spans"] for c in span["chars"]]
            if chars:
                out.append((line["bbox"], chars))
    return out


def text_range(lines, a, b):
    if not lines:
        return [], ""

    def nearest(point):
        i = min(range(len(lines)), key=lambda k: _dist(point, lines[k][0]))
        chars = lines[i][1]
        j = min(range(len(chars)), key=lambda k: _dist(point, chars[k]["bbox"]))
        return i, j

    (ia, ja), (ib, jb) = sorted([nearest(a), nearest(b)])
    boxes, text = [], []
    for idx in range(ia, ib + 1):
        line = lines[idx][1]
        section = line[ja if idx == ia else 0 : jb + 1 if idx == ib else len(line)]
        area = fitz.Rect(section[0]["bbox"])
        for c in section[1:]:
            area |= fitz.Rect(c["bbox"])
        boxes.append(area)
        text.append("".join(c["c"] for c in section))
    return boxes, "\n".join(text)


class InputMixin:
    def init_gestures(self):
        self.finger_ink = False
        self.pressure = True
        self.partial_erase = True
        self.tool_name = "ink"
        self.color = "#2058bc"
        self.pen_width = 1.8
        self.opacity = 1.0
        self.drag = None
        self.selection = None
        self.selected = None
        self.ink_selection = None
        self.ink_clipboard = None
        self._edit_boxes = {}
        self._touch = None
        self._last_tap = None
        self.touch_selection = False
        self._pen_down = False
        self._last_pen = 0.0
        self._motion = QTimer(self, interval=16)
        self._motion.timeout.connect(self._tick)
        self._velocity = QPointF()

    def stop_motion(self):
        self._motion.stop()
        self._velocity = QPointF()

    def _tick(self):
        self._velocity *= 0.90
        if self._velocity.manhattanLength() < 1:
            self.stop_motion()
            return
        self.pan(self._velocity)

    def pan(self, delta):
        self.hbar.setValue(round(self.hbar.value() - delta.x()))
        self.vbar.setValue(round(self.vbar.value() - delta.y()))

    def set_tool(self, name, color=None, width=None, opacity=None):
        if name != self.tool_name:
            if self._pen_down or self._touch:
                self._interrupt_input()
            self.cancel_selection()
        self.tool_name = name
        if color is not None:
            self.color = color
        if width is not None:
            self.pen_width = width
        if opacity is not None:
            self.opacity = opacity
        self.viewport().setCursor(
            Qt.OpenHandCursor
            if name == "pan"
            else Qt.IBeamCursor
            if name in MARKS or name == "edit_text"
            else Qt.ArrowCursor
            if name == "select"
            else Qt.CrossCursor
        )

    def cancel_selection(self):
        self.drag = self.selected = self.selection = self.ink_selection = None
        self._last_tap = None
        self.touch_selection = False
        if self.selection_bar:
            self.selection_bar.hide()
        self.viewport().update()

    def edit_boxes(self, i):
        if i not in self._edit_boxes:
            from editing import _body_text

            if len(self._edit_boxes) >= 6:
                self._edit_boxes.pop(next(iter(self._edit_boxes)))
            data = _body_text(self.doc.pdf[i], characters=False)
            self._edit_boxes[i] = [
                fitz.Rect(span["bbox"])
                for block in data["blocks"]
                for line in block.get("lines", ())
                if abs(line["dir"][0] - 1) <= 0.001
                for span in line["spans"]
                if span["text"].strip()
                and "GlyphLessFont" not in span["font"]
                and span.get("alpha", 255) > 0
            ]
        return self._edit_boxes[i]

    def _interrupt_input(self):
        # Windows may lose pen-up when the tab or window changes. Keep an
        # actual stroke, but never run an unfinished eraser or click command.
        d = self.drag
        writing = self._pen_down or (self._touch and self._touch[0] == "draw")
        self._pen_down = False
        self._touch = self._last_tap = None
        self.stop_motion()
        if not d:
            return
        if writing and d["tool"] in ("ink", "marker") and len(d["pts"]) > 1 and not self.doc.pdf.is_closed:
            self._finish(d["last"])
        else:
            self.drag = None
            if d["tool"] == "pan":
                self.set_tool(self.tool_name)
            self.viewport().update()

    def event(self, e):
        if e.type() in (QEvent.WindowDeactivate, QEvent.Hide):
            self._interrupt_input()
        return super().event(e)

    def viewportEvent(self, e):
        et = e.type()
        if et in TOUCH or et in TABLET:
            e.accept()
            try:
                if et in TOUCH:
                    self._touch_event(e)
                else:
                    self._tablet_event(e)
            except Exception as exc:
                self.drag = None
                self._pen_down = False
                self.message.emit(str(exc))
            return True
        if et == QEvent.NativeGesture:
            if e.gestureType() == Qt.NativeGestureType.ZoomNativeGesture:
                self.set_zoom(self.zoom * (1 + e.value()), e.position())
                return True
        return super().viewportEvent(e)

    def _tablet_event(self, e):
        # Hover alone must not cancel a finger stroke or a two-finger zoom.
        if e.type() == QEvent.TabletMove and not e.buttons() and not e.pressure():
            if self._pen_down:
                self._interrupt_input()
            if not self._touch:
                self._last_pen = time.monotonic()
            return
        if e.type() != QEvent.TabletPress and not self._pen_down:
            return
        self._last_pen = time.monotonic()
        if e.type() == QEvent.TabletPress:
            if self._pen_down:
                self._interrupt_input()
            self.stop_motion()
            self._touch = None
            self._pen_down = True
            eraser = e.pointerType() == QPointingDevice.PointerType.Eraser or bool(
                e.buttons() & Qt.RightButton
            )
            self._begin(e.position(), "eraser" if eraser else self.tool_name, e.pressure())
        elif e.type() == QEvent.TabletMove:
            self._move(e.position(), e.pressure())
        else:
            self._pen_down = False
            self._finish(e.position())

    def _tap_text(self, pos, now):
        previous = self._last_tap
        self.cancel_selection()
        delay = QGuiApplication.styleHints().mouseDoubleClickInterval() / 1000
        if previous and now - previous[0] <= delay and (pos - previous[1]).manhattanLength() < 26:
            self._select_word(pos, touch=True)
        else:
            self._last_tap = (now, pos)

    def _handles(self):
        i, boxes, _ = self.selection
        return self.from_pdf(i, boxes[0].tl), self.from_pdf(i, boxes[-1].br)

    def _grab_handle(self, pos):
        if not self.touch_selection or not self.selection:
            return False
        i, boxes, _ = self.selection
        start, end = self._handles()
        first = (pos - start).manhattanLength() <= (pos - end).manhattanLength()
        handle = start if first else end
        if (pos - handle).manhattanLength() > 24:
            return False
        other = boxes[-1] if first else boxes[0]
        fixed = (other.x1 - 0.1 if first else other.x0 + 0.1, (other.y0 + other.y1) / 2)
        box = boxes[0] if first else boxes[-1]
        movable = (box.x0 + 0.1 if first else box.x1 - 0.1, (box.y0 + box.y1) / 2)
        lines = text_lines(self.doc.pdf[i])
        self.selection_bar.hide()
        self._touch = ("adjust", pos, (i, lines, fixed, self.from_pdf(i, movable) - pos), 0.0)
        return True

    def _adjust_selection(self, pos, detail):
        i, lines, fixed, delta = detail
        boxes, txt = text_range(lines, fixed, self.to_pdf(i, pos + delta))
        if boxes:
            self.selection = (i, boxes, txt)
            self.viewport().update()

    def _touch_event(self, e):
        t = time.monotonic()
        if self._pen_down or t - self._last_pen < 0.075:
            self._touch = None
            return
        if e.type() == QEvent.TouchCancel:
            self._touch = None
            self.cancel_selection()
            return
        if e.type() == QEvent.TouchUpdate and self._touch is None:
            return
        pts = [p for p in e.points() if p.state() != p.State.Released]
        if not pts or e.type() == QEvent.TouchEnd:
            if self._touch:
                mode, pos, detail, last = self._touch
                self._touch = None
                end = e.points()[0].position() if e.points() else pos
                if mode == "draw":
                    self._finish(end)
                elif mode == "adjust":
                    self._adjust_selection(end, detail)
                    self.selection_bar.present()
                elif mode == "tap":
                    if (end - pos).manhattanLength() < 9:
                        if self.tool_name == "edit_text":
                            self._begin(pos, "edit_text")
                            self._finish(pos)
                            field = self.viewport().focusWidget()
                            if field and field.testAttribute(Qt.WA_InputMethodEnabled):
                                QGuiApplication.inputMethod().show()
                        elif t - last < 0.5:
                            self._tap_text(pos, t)
                elif mode == "pan" and t - last < 0.07 and self._velocity.manhattanLength() > 3:
                    self._motion.start()
            return
        if e.type() == QEvent.TouchBegin:
            self.stop_motion()
        if len(pts) > 1:
            self._last_tap = None
            if self._touch and self._touch[0] == "adjust":
                self.cancel_selection()
            self.drag = None
            a, b = pts[0].position(), pts[1].position()
            fingers = frozenset((pts[0].id(), pts[1].id()))
            center = (a + b) * 0.5
            dist = max(1.0, math.hypot(a.x() - b.x(), a.y() - b.y()))
            if self._touch and self._touch[0] == "pinch":
                _, old, (previous, prior), _ = self._touch
                if fingers == previous:
                    self.set_zoom(self.zoom * dist / prior, old)
                    self.pan(center - old)
            self._touch = ("pinch", center, (fingers, dist), t)
            self._velocity = QPointF()
        else:
            # Qt can batch one finger lifting and another landing into the
            # same update. Never draw or pan between those unrelated points.
            if self._touch and self._touch[0] != "pinch" and pts[0].state() == pts[0].State.Pressed:
                released = next((p for p in e.points() if p.state() == p.State.Released), None)
                if released:
                    if self._touch[0] == "draw":
                        self._finish(released.position())
                    self._touch = None
                    self.stop_motion()
            pos = pts[0].position()
            mode = "draw" if self.finger_ink and self.tool_name != "pan" else "pan"
            if mode == "pan" and (self.selection_bar or self.tool_name == "edit_text"):
                if not self._touch:
                    if not self._grab_handle(pos):
                        self._touch = ("tap", pos, 1.0, t)
                    return
                if self._touch[0] == "adjust":
                    self._adjust_selection(pos, self._touch[2])
                    return
                if self._touch[0] == "tap":
                    if (pos - self._touch[1]).manhattanLength() < 9:
                        return
                    self._last_tap = None
                    self._touch = ("pan", *self._touch[1:])
            if self._touch and self._touch[0] in ("pinch", "pan"):
                mode = "pan"
            if not self._touch or self._touch[0] != mode:
                if mode == "draw":
                    self._begin(pos, self.tool_name)
            elif mode == "draw":
                self._move(pos)
            else:
                delta = pos - self._touch[1]
                self.pan(delta)
                self._velocity = 0.6 * self._velocity + 0.4 * delta * min(
                    2, 0.016 / max(0.001, t - self._touch[3])
                )
            self._touch = (mode, pos, 1.0, t)

    def wheelEvent(self, e):
        self.stop_motion()
        if e.modifiers() & Qt.ControlModifier:
            self.set_zoom(self.zoom * 1.14 ** (e.angleDelta().y() / 120), e.position())
            e.accept()
        elif not e.pixelDelta().isNull():
            self.pan(QPointF(e.pixelDelta()))
            e.accept()
        else:
            super().wheelEvent(e)

    def mousePressEvent(self, e):
        if self._pen_down or self._touch:
            return
        if e.button() in (Qt.BackButton, Qt.ForwardButton):
            self.retrace(e.button() == Qt.ForwardButton)
            return
        if e.button() == Qt.RightButton:
            self.context(e.position())
        elif e.button() in (Qt.LeftButton, Qt.MiddleButton):
            self._begin(e.position(), "pan" if e.button() == Qt.MiddleButton else self.tool_name)

    def mouseMoveEvent(self, e):
        if self.drag and not self._pen_down and not self._touch:
            self._move(e.position())

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.RightButton and not self._pen_down and not self._touch:
            self._finish(e.position())

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.LeftButton and self.tool_name == "select":
            self.drag = None
            if self.selected:
                self.request.emit("properties", *self.selected)
                return
            self._select_word(e.position())
        else:
            self.mousePressEvent(e)

    def _select_word(self, pos, *, touch=False):
        i = self.page_at(pos)
        if i is None:
            return
        pt = self.to_pdf(i, pos)
        for w in self.doc.pdf[i].get_text("words"):
            if pt in fitz.Rect(w[:4]):
                self.selection = (i, [fitz.Rect(w[:4])], w[4])
                self.touch_selection = touch
                if self.selection_bar:
                    self.selection_bar.present()
                self.viewport().update()
                return

    def _begin(self, pos, tool, pressure=None):
        self.setFocus()
        self.stop_motion()
        group = self.ink_selection
        if (
            group
            and tool == self.tool_name
            and group.index == self.page_at(pos)
            and group.screen_rect(self).adjusted(-6, -6, 6, 6).contains(pos)
        ):
            self.drag = dict(tool="move_group", i=group.index, start=pos, last=pos, delta=QPointF())
            return
        self.cancel_selection()
        if tool == "pan":
            self.drag = dict(tool="pan", start=pos, last=pos)
            self.viewport().setCursor(Qt.ClosedHandCursor)
            return
        i = self.page_at(pos)
        if i is None:
            return
        pt = tuple(self.to_pdf(i, pos))
        self.drag = dict(tool=tool, i=i, start=pos, last=pos, pts=[pt], press=[pressure])
        if tool in ("ink", "eraser", "marker", "lasso"):
            self.drag["preview"] = QPolygonF([pos])
            if tool == "ink" and self.pressure and pressure is not None:
                self.drag["strokes"] = {}
        if tool == "select":
            xref = self.doc.hit(i, pt, 5 / self.zoom)
            if xref:
                self.selected = (i, xref)
                self.drag["tool"] = "move"
            elif any(fitz.Point(pt) in w.rect for w in self.doc.pdf[i].widgets()):
                self.drag["tool"] = "edit_form"
        if self.drag["tool"] in MARKS | {"select"}:
            self.drag["lines"] = text_lines(self.doc.pdf[i])
        elif tool == "edit_text" and any(fitz.Point(pt) in box for box in self.edit_boxes(i)):
            self.drag["lines"] = text_lines(self.doc.pdf[i])
        self.viewport().update()

    def _move(self, pos, pressure=None):
        d = self.drag
        if not d:
            return
        delta = pos - d["last"]
        d["last"] = pos
        if d["tool"] == "pan":
            self.pan(delta)
            return
        i = d["i"]
        if d["tool"] == "move_group":
            d["delta"] = self.ink_selection.offset(self.doc.pdf[i], (pos - d["start"]) / self.zoom)
            self.viewport().update()
            return
        box = self.page_rect(i)
        pos = QPointF(
            min(box.right(), max(box.left(), pos.x())), min(box.bottom(), max(box.top(), pos.y()))
        )
        if d["tool"] == "lasso":
            if d["preview"][-1] != pos:
                d["preview"].append(pos)
                self.viewport().update()
            return
        pt = tuple(self.to_pdf(i, pos))
        if pt == d["pts"][-1]:
            return
        if d["tool"] in ("ink", "eraser", "marker"):
            d["pts"].append(pt)
            d["press"].append(pressure if pressure is not None else d["press"][-1])
            previous = d["preview"][-1]
            d["preview"].append(pos)
            if "strokes" in d:
                # Bucket the live preview by width. Keep full pressure in the PDF.
                weight = round(d["press"][-1] * 24)
                d["strokes"].setdefault(weight, []).append(QLineF(previous, pos))
            radius = max(7, self.pen_width * self.zoom * 0.7 + 3)
            area = QRectF(previous, pos).normalized().adjusted(-radius, -radius, radius, radius)
            self.viewport().update(area.toAlignedRect())
            return
        else:
            d["pts"] = [d["pts"][0], pt]
        if d["tool"] == "edit_text" and abs(d["pts"][0][1] - pt[1]) >= 4:
            self.selection = None
        elif "lines" in d:
            boxes, txt = text_range(d["lines"], d["pts"][0], pt)
            self.selection = (i, boxes, txt) if boxes else None
        self.viewport().update()

    def _finish(self, pos):
        if not self.drag:
            return
        d = self.drag
        tool = d["tool"]
        try:
            if tool == "pan":
                self.set_tool(self.tool_name)
                if (pos - d["start"]).manhattanLength() < 5:
                    self._follow(pos)
                return
            self._move(pos)
            self.drag = None
            if tool == "lasso":
                i = d["i"]
                self.ink_selection = select_ink(
                    self.doc.pdf[i], d["preview"], self.page_rect(i).topLeft(), self.zoom
                )
                if self.ink_selection:
                    self.message.emit(
                        f"已圈选 {len(self.ink_selection.items)} 笔 · 拖动移动，右键复制或删除"
                    )
                else:
                    self.message.emit("未圈选到可编辑的手写笔迹")
                return
            if tool == "move_group":
                if d["delta"].manhattanLength() * self.zoom >= 3:
                    self.ink_selection = self.ink_selection.move(self.doc, d["delta"])
                    self.changed_page(d["i"])
                return
            i, pts = d["i"], d["pts"]
            a, b = pts[0], pts[-1]
            r = fitz.Rect(a, b).normalize()
            click = (pos - d["start"]).manhattanLength() < 4
            if tool == "select":
                if click:
                    self.selection = None
                    self._follow(pos)
                elif self.selection and self.selection_bar:
                    self.selection_bar.present()
                return
            if tool == "move":
                if self.selected and not click:
                    self.doc.move_annot(*self.selected, b[0] - a[0], b[1] - a[1])
                    self.selected = None
                    self.changed_page(i)
                elif self.selected:
                    self.message.emit("已选中批注 · 拖动移动，双击编辑，Delete 删除")
                return
            if tool == "measure":
                if not click:
                    self.request.emit(tool, i, [a, b])
                return
            if tool == "edit_text" and not click and self.selection:
                self.request.emit(tool, i, self.selection[1])
                return
            if tool in EDIT:
                if tool == "edit_text" and click:
                    r = fitz.Rect(a, a)
                self.request.emit(tool, i, r)
                return
            if tool == "eraser":
                erased = self.doc.erase_path(
                    i, pts, max(4 / self.zoom, self.pen_width / 2), self.partial_erase
                )
                if erased:
                    self.changed_page(i)
                return
            if tool in MARKS:
                if self.selection:
                    self.apply_markup(tool)
                else:
                    self.message.emit("请拖选文字。扫描页可以使用荧光笔或先识别文字。")
                return
            opts = {}
            color = rgb(self.color)
            width = self.pen_width
            opacity = self.opacity
            if tool in ("text", "note", "stamp"):
                if tool == "stamp":
                    value, ok = QInputDialog.getItem(
                        self, "图章", "印章文字", ["已审阅", "同意", "待修改", "机密", "草稿"], 0, True
                    )
                else:
                    value, ok = QInputDialog.getMultiLineText(
                        self, "添加文字" if tool == "text" else "便签", "内容"
                    )
                if not ok or not value.strip():
                    return
                opts["text"] = value
                if click:
                    pts = [a]
            elif tool in SHAPES:
                if click:
                    return
                if tool == "polygon":
                    pts = [((r.x0 + r.x1) / 2, r.y0), (r.x1, r.y1), (r.x0, r.y1)]
            elif tool in ("ink", "marker"):
                if len(pts) == 1:
                    pts.append((a[0] + 0.12, a[1] + 0.12))
                    d["press"].append(d["press"][0])
                if tool == "ink" and self.pressure and d["press"][0] is not None:
                    opts["pressures"] = [max(0.08, v or 0.08) for v in d["press"]]
                tool = "ink"
            self.doc.annotate(i, tool, pts, color, width, opacity, **opts)
            bounds = None
            if tool == "ink":
                x, y = zip(*pts)
                pad = width + 2
                bounds = fitz.Rect(min(x) - pad, min(y) - pad, max(x) + pad, max(y) + pad)
            self.changed_page(i, bounds)
        except Exception as exc:
            self.message.emit(f"未完成操作 · {exc}")
        finally:
            self.drag = None
            self.viewport().update()

    def _follow(self, pos):
        i = self.page_at(pos)
        if i is not None:
            for link in self.doc.pdf[i].get_links():
                if as_unscaled(self, pos, i) in link["from"]:
                    if link["kind"] == fitz.LINK_GOTO and link.get("page", -1) >= 0:
                        dest = link["page"]
                        target = link.get("to")
                        rect = None
                        if isinstance(target, fitz.Point) and target.y > 0 and dest < len(self.dims):
                            spot = target * self.doc.pdf[dest].derotation_matrix
                            rect = fitz.Rect(spot, spot)
                        self.jump(dest, rect)
                    elif link["kind"] == fitz.LINK_URI:
                        self.request.emit("uri", i, link["uri"])
                    return

    def copy_selection(self):
        if self.ink_selection or self.selection:
            if not self.doc.allowed(fitz.PDF_PERM_COPY):
                self.message.emit("文档权限不允许复制")
                return
            if self.ink_selection:
                self.ink_clipboard = self.ink_selection
                self.message.emit("已复制笔迹 · 在本文档任意页右键粘贴或按 Ctrl+V")
                return
            QGuiApplication.clipboard().setText(self.selection[2])
            self.message.emit("已复制所选文字")

    def paste_selection(self, index=None, pos=None):
        if not self.ink_clipboard:
            return
        if index is None:
            index = self.current
        box = self.page_rect(index)
        if pos is None:
            pos = box.intersected(QRectF(self.viewport().rect())).center()
            if self.ink_selection and self.ink_selection.index == index:
                center = self.ink_selection.screen_rect(self).center()
                if self.viewport().rect().contains(center.toPoint()):
                    pos = center + QPointF(18, 18)
        try:
            pasted = self.ink_clipboard.paste(self.doc, index, (pos - box.topLeft()) / self.zoom)
        except Exception as exc:
            self.message.emit(str(exc))
            return
        self.cancel_selection()
        self.ink_selection = pasted
        self.changed_page(index)

    def apply_markup(self, tool, color=None, opacity=None):
        if not self.selection:
            return
        i, boxes, txt = self.selection
        self.doc.annotate(
            i, tool, boxes, rgb(color or self.color), 1, opacity if opacity is not None else self.opacity
        )
        self.selection = None
        if self.selection_bar:
            self.selection_bar.hide()
        self.changed_page(i)

    def delete_selection(self):
        if self.ink_selection:
            group = self.ink_selection
            try:
                group.delete(self.doc)
            except Exception as exc:
                self.message.emit(str(exc))
                return
            self.cancel_selection()
            self.changed_page(group.index)
        elif self.selected:
            i, x = self.selected
            self.doc.remove_annot(i, x)
            self.selected = None
            self.changed_page(i)

    def context(self, pos):
        i = self.page_at(pos)
        if i is None:
            return
        menu = QMenu(self)
        pt = tuple(self.to_pdf(i, pos))
        group = self.ink_selection
        in_group = group and group.index == i
        if in_group:
            action(menu, f"复制所选 {len(group.items)} 笔", self.copy_selection, "Copy")
            action(menu, "删除所选笔迹", self.delete_selection, "Trash2")
            action(menu, "取消圈选", self.cancel_selection, "X")
        if self.ink_clipboard:
            action(menu, "在此粘贴笔迹", lambda: self.paste_selection(i, pos), "ClipboardPaste")
        if in_group or self.ink_clipboard:
            menu.addSeparator()
        xref = 0 if in_group else self.doc.hit(i, pt, 4 / self.zoom)
        if self.selection:
            action(menu, "复制文字", self.copy_selection, "Copy")
            action(menu, "编辑所选文字    Ctrl+E", lambda: self.command.emit("edit_text"), "FilePenLine")
            for label, tool, sym in [
                ("高亮", "highlight", "Highlighter"),
                ("下划线", "underline", "Underline"),
                ("删除线", "strikeout", "Strikethrough"),
            ]:
                action(menu, label, lambda k=tool: self.command.emit(k), sym)
            menu.addSeparator()
        if xref:
            self.ink_selection = None
            self.selected = (i, xref)
            self.viewport().update()
            action(menu, "查看或编辑批注", lambda: self.request.emit("properties", i, xref), "SquarePen")
            action(menu, "删除批注", self.delete_selection, "Trash2")
            menu.addSeparator()
        action(menu, "在这里添加便签", lambda: self._add_here(pos, "note"), "StickyNote")
        if not self.selection:
            action(
                menu,
                "编辑原文",
                lambda: self.request.emit("edit_text", i, fitz.Rect(pt, pt)),
                "FilePenLine",
            )
        action(menu, "添加书签", lambda: self.request.emit("bookmark", i, None), "BookmarkPlus")
        action(menu, "适合宽度", lambda: self.set_zoom("width"), "UnfoldHorizontal")
        menu.exec(self.viewport().mapToGlobal(pos.toPoint()))
        menu.deleteLater()

    def _add_here(self, pos, name):
        self._begin(pos, name)
        self._finish(pos)

    def draw_overlay(self, p, i):
        if self.tool_name == "edit_text":
            p.setPen(QPen(QColor(68, 144, 214, 145), 1, Qt.DashLine))
            p.setBrush(QColor(68, 144, 214, 10))
            for box in self.edit_boxes(i):
                r = self.from_rect(i, box)
                if r.intersects(QRectF(self.viewport().rect())):
                    p.drawRect(r.adjusted(-1, 0, 1, 0))
        if self.selection and self.selection[0] == i:
            for box in self.selection[1]:
                p.fillRect(self.from_rect(i, box), QColor(60, 145, 248, 80))
            if self.touch_selection:
                p.setRenderHint(QPainter.Antialiasing)
                p.setBrush(QColor("#176ad4"))
                p.setPen(QPen(QColor("white"), 1.5))
                for handle in self._handles():
                    p.drawEllipse(handle, 7, 7)
        d = self.drag
        if self.ink_selection and self.ink_selection.index == i:
            delta = d["delta"] if d and d["tool"] == "move_group" else QPointF()
            self.ink_selection.draw(p, self, delta)
        if self.selected and self.selected[0] == i:
            page = self.doc.pdf[i]
            a = page.load_annot(self.selected[1])
            if a:
                box = self.from_rect(i, a.bounds)
                if d and d["tool"] == "move":
                    box.translate(d["last"] - d["start"])
                p.setPen(QPen(QColor("#1a78e3"), 1.4, Qt.DashLine))
                p.setBrush(QColor(30, 115, 230, 15))
                p.drawRect(box.adjusted(-2, -2, 2, 2))
        if not d or d.get("i") != i:
            return
        t = d["tool"]
        if t == "edit_text" and self.selection:
            return
        if t in MARKS | {"move", "move_group", "select"}:
            return
        if t == "lasso":
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(QPen(QColor("#1874db"), 1.6, Qt.DashLine))
            p.setBrush(QColor(30, 110, 240, 32))
            p.drawPolygon(d["preview"])
            return
        a, b = d["start"], d["last"]
        r = QRectF(a, b).normalized()
        color = QColor(self.color)
        color.setAlphaF(self.opacity)
        p.setRenderHint(QPainter.Antialiasing)
        pen = QPen(color, max(0.6, self.pen_width * self.zoom), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        if t in ("ink", "marker", "eraser"):
            polygon = d["preview"]
            if t == "eraser":
                p.setPen(
                    QPen(
                        QColor(200, 70, 45, 75),
                        max(8.0, self.pen_width * self.zoom),
                        Qt.SolidLine,
                        Qt.RoundCap,
                        Qt.RoundJoin,
                    )
                )
            if d.get("strokes"):
                for weight, segments in d["strokes"].items():
                    pen.setWidthF(self.pen_width * self.zoom * (0.35 + 0.9 * weight / 24))
                    p.setPen(pen)
                    p.drawLines(segments)
            elif len(polygon) > 1:
                p.drawPolyline(polygon)
            else:
                p.drawPoint(a)
        elif t == "ellipse":
            p.drawEllipse(r)
        elif t in ("line", "arrow", "measure"):
            p.drawLine(a, b)
        elif t == "polygon":
            p.drawPolygon(QPolygonF([QPointF(r.center().x(), r.top()), r.bottomLeft(), r.bottomRight()]))
        elif t == "rect":
            p.drawRect(r)
        else:
            p.setPen(QPen(QColor("#d6532a"), 1.3, Qt.DashLine))
            p.setBrush(QColor(231, 100, 60, 38))
            p.drawRect(r)


def as_unscaled(view, pos, i):
    p = (pos - view.page_rect(i).topLeft()) / view.zoom
    return fitz.Point(p.x(), p.y())

"""Document navigator. Indexes pages in short slices while the panel is open."""

from collections import OrderedDict
import time
import pymupdf as fitz
from PySide6.QtCore import Qt, QSize, QTimer, QAbstractListModel, QModelIndex, Signal
from PySide6.QtGui import QImage, QPixmap, QIcon, QColor, QPainter
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLineEdit,
    QLabel,
    QTreeWidget,
    QTreeWidgetItem,
    QStackedWidget,
    QListWidget,
    QListView,
    QPushButton,
    QInputDialog,
    QMenu,
    QScroller,
)
from style import tool, icon, action
from review import Review


class Thumbnails(QAbstractListModel):
    def __init__(self, parent):
        super().__init__(parent)
        self.cache = OrderedDict()
        self.todo = set()
        self.view = None
        self.timer = QTimer(self, interval=6)
        self.timer.timeout.connect(self.render)

    def reset_doc(self, view):
        self.beginResetModel()
        self.view = view
        self.cache.clear()
        self.todo.clear()
        self.timer.stop()
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() or not self.view else len(self.view.dims)

    def data(self, index, role):
        if not index.isValid():
            return None
        i = index.row()
        if role == Qt.DisplayRole:
            return f"{i + 1}"
        if role == Qt.SizeHintRole:
            return QSize(176, 188)
        if role == Qt.TextAlignmentRole:
            return Qt.AlignCenter
        if role == Qt.DecorationRole:
            if i in self.cache:
                self.cache.move_to_end(i)
                return self.cache[i]
            self.todo.add(i)
            if not self.timer.isActive():
                self.timer.start()
        return None

    def render(self):
        if not self.todo or not self.view or not self.parent().isVisible():
            self.timer.stop()
            self.todo.clear()
            return
        i = min(self.todo, key=lambda idx: abs(idx - self.view.current))
        self.todo.remove(i)
        try:
            page = self.view.doc.pdf[i]
            z = min(264 / page.rect.width, 304 / page.rect.height)
            pix = page.get_pixmap(matrix=fitz.Matrix(z, z))
            image = QImage(pix.samples_mv, pix.width, pix.height, pix.stride, QImage.Format_RGB888)
            copy = QPixmap.fromImage(image.copy())
            painter = QPainter(copy)
            painter.setPen(QColor("#cad2da"))
            painter.drawRect(0, 0, copy.width() - 1, copy.height() - 1)
            painter.end()
            self.cache[i] = QIcon(copy)
        except Exception:
            self.cache[i] = icon("File")
        if len(self.cache) > 64:
            self.cache.popitem(last=False)
        self.dataChanged.emit(self.index(i), self.index(i), [Qt.DecorationRole])


def bookmark(parent, view, index):
    doc = view.doc
    name, ok = QInputDialog.getText(parent, "添加书签", "书签标题", text=f"第 {index + 1} 页")
    if ok and name.strip():
        with doc.change("添加书签"):
            toc = doc.pdf.get_toc(False)
            toc.append([1, name.strip(), index + 1])
            doc.pdf.set_toc(toc)
        view.changed.emit()
        view.message.emit("已添加书签，保存后写入 PDF")


class Navigator(QWidget):
    closeRequested = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("surface")
        self.setAttribute(Qt.WA_StyledBackground)
        self.setMinimumWidth(210)
        self.setMaximumWidth(480)
        self.mode = ""
        self.view = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        bar = QHBoxLayout()
        self.modes = {}
        for key, sym, label in [
            ("thumb", "Layers", "缩略图"),
            ("outline", "Bookmark", "目录与书签"),
            ("notes", "MessageSquare", "批注"),
            ("search", "Search", "查找"),
        ]:
            b = tool(sym, label, lambda k=key: parent.open_nav(k), check=True)
            bar.addWidget(b)
            self.modes[key] = b
        bar.addStretch()
        bar.addWidget(tool("X", "收起侧栏", self.closeRequested.emit, size=30))
        layout.addLayout(bar)
        self.stack = QStackedWidget()
        layout.addWidget(self.stack)
        self.thumbs = QListView()
        self.thumbs.setObjectName("results")
        self.thumbs.setViewMode(QListView.IconMode)
        self.thumbs.setMovement(QListView.Static)
        self.thumbs.setResizeMode(QListView.Adjust)
        self.thumbs.setIconSize(QSize(132, 152))
        self.thumbs.setGridSize(QSize(182, 196))
        self.thumbs.setUniformItemSizes(True)
        self.thumbs.setVerticalScrollMode(QListView.ScrollPerPixel)
        self.thumbmodel = Thumbnails(self.thumbs)
        self.thumbs.setModel(self.thumbmodel)
        self.thumbs.clicked.connect(lambda ix: self.view.jump(ix.row()))
        self.stack.addWidget(self.thumbs)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(15)
        self.tree.itemClicked.connect(self.go_toc)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self.menu_toc)
        self.stack.addWidget(self.tree)
        self.review = Review()
        self.notes = self.review.list
        self.review.countChanged.connect(self.note_count)
        self.notes.itemClicked.connect(self.go_note)
        self.notes.itemDoubleClicked.connect(self.edit_note)
        self.stack.addWidget(self.review)
        self.searchbox = QWidget()
        box = QVBoxLayout(self.searchbox)
        box.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.query = QLineEdit()
        self.query.setPlaceholderText("查找文档中的文字")
        self.query.setClearButtonEnabled(True)
        self.query.returnPressed.connect(self.next_result)
        row.addWidget(self.query)
        row.addWidget(tool("ChevronUp", "上一处", lambda: self.next_result(-1), size=30))
        row.addWidget(tool("ChevronDown", "下一处", self.next_result, size=30))
        box.addLayout(row)
        self.count = QLabel()
        box.addWidget(self.count)
        self.results = QListWidget()
        self.results.setWordWrap(True)
        self.results.currentRowChanged.connect(self.go_match)
        box.addWidget(self.results)
        self.stack.addWidget(self.searchbox)
        for listing in (self.notes, self.thumbs, self.tree, self.results):
            QScroller.grabGesture(listing.viewport(), QScroller.TouchGesture)
        self.bottom = QPushButton()
        self.bottom.clicked.connect(self.bottom_action)
        layout.addWidget(self.bottom)
        self.timer = QTimer(self, interval=5)
        self.timer.timeout.connect(self.scan)
        self.delay = QTimer(self, interval=250, singleShot=True)
        self.delay.timeout.connect(self.refresh)
        self.query.textChanged.connect(self.schedule_search)
        self.items = []
        self.hide()

    def detach(self):
        self.timer.stop()
        self.delay.stop()
        self.review.detach()
        self.items = []
        self.thumbmodel.reset_doc(None)
        if self.view:
            self.view.search_marks.clear()
            self.view.search_focus = None
            self.view.viewport().update()
        self.view = None
        self.hide()

    def open(self, view, mode):
        if not view:
            return
        if self.mode == "notes" and mode != "notes":
            self.review.detach()
        if self.view and self.mode == "search":
            self.view.search_marks.clear()
            self.view.search_focus = None
            self.view.viewport().update()
        self.view = view
        self.mode = mode
        self.show()
        for k, b in self.modes.items():
            b.setChecked(k == mode)
        self.stack.setCurrentIndex(list(self.modes).index(mode))
        self.restart()
        if mode == "search":
            self.query.setFocus()
            self.query.selectAll()

    def refresh(self):
        if self.mode == "notes" and self.view:
            self.review.start(self.view, partial=True)
            self.timer.start()
        else:
            self.restart()

    def restart(self):
        self.target_page = None
        self.timer.stop()
        self.delay.stop()
        if not self.view:
            return
        self.bottom.setVisible(self.mode != "search")
        self.bottom.setEnabled(True)
        if self.mode == "thumb":
            self.bottom.setText("管理页面")
            self.thumbmodel.reset_doc(self.view)
            self.sync()
        elif self.mode == "outline":
            self.bottom.setText("＋  添加当前页书签")
            self.tree.clear()
            parents = {0: self.tree.invisibleRootItem()}
            for n, (level, title, page) in enumerate(self.view.doc.pdf.get_toc()):
                node = QTreeWidgetItem(parents.get(level - 1, parents[0]), [title])
                node.setToolTip(0, f"{title}  ·  第 {page} 页")
                node.setData(0, Qt.UserRole, (page - 1, n))
                parents[level] = node
            self.tree.expandToDepth(0)
            if not self.tree.topLevelItemCount():
                self.tree.addTopLevelItem(QTreeWidgetItem(["此文档暂无目录或书签"]))
        else:
            self.pos = 0
            self.items = []
            self.results.clear()
            self.view.search_marks.clear()
            self.view.search_focus = None
            self.view.viewport().update()
            if self.mode == "search" and not self.query.text().strip():
                self.count.setText("输入关键词即可查找")
                return
            if self.mode == "notes":
                self.review.start(self.view)
            self.timer.start()

    def sync(self):
        if self.mode == "thumb" and self.view:
            self.thumbs.setCurrentIndex(self.thumbmodel.index(self.view.current))
        elif self.mode == "notes":
            self.review.sync()

    def note_count(self, count):
        can_copy = self.view.doc.allowed(fitz.PDF_PERM_COPY)
        self.bottom.setEnabled(bool(count) and can_copy)
        label = f"导出批注  ·  {count} 条" if count else "导出批注"
        self.bottom.setText(label if can_copy else "文档限制复制")
        self.bottom.setToolTip("只导出当前结果。离线网页包含手写图，Markdown 包含文字摘要。" if can_copy else "")

    def bottom_action(self):
        if self.mode == "thumb":
            self.view.command.emit("manage")
        elif self.mode == "outline":
            bookmark(self, self.view, self.view.current)
        elif self.mode == "notes":
            self.review.export()

    def go_toc(self, item, col):
        info = item.data(0, Qt.UserRole)
        if info and info[0] >= 0:
            self.view.jump(info[0])

    def menu_toc(self, pos):
        node = self.tree.itemAt(pos)
        if not node or not node.data(0, Qt.UserRole):
            return
        i = node.data(0, Qt.UserRole)[1]
        doc = self.view.doc
        menu = QMenu(self)

        def rename():
            text, ok = QInputDialog.getText(self, "重命名书签", "名称", text=node.text(0))
            if ok and text.strip():
                with doc.change("重命名书签"):
                    doc.pdf.set_toc_item(i, title=text.strip())
                self.view.changed.emit()

        def remove():
            with doc.change("移除书签"):
                toc = doc.pdf.get_toc(False)
                level = toc.pop(i)[0]
                for entry in toc[i:]:
                    if entry[0] <= level:
                        break
                    entry[0] -= 1
                doc.pdf.set_toc(toc)
            self.view.changed.emit()

        action(menu, "重命名", rename, "Pencil")
        action(menu, "删除书签", remove, "Trash2")
        menu.exec(self.tree.viewport().mapToGlobal(pos))
        menu.deleteLater()

    def go_note(self, item):
        self.review.locate(item)

    def edit_note(self, item):
        self.review.locate(item, edit=True)

    def schedule_search(self):
        self.timer.stop()
        self.delay.start()

    def scan(self):
        if not self.view or self.mode not in ("notes", "search"):
            self.timer.stop()
            return
        if self.mode == "notes":
            if self.delay.isActive():
                self.timer.stop()
            elif self.review.advance():
                self.timer.stop()
                self.items = [(n.page, n.xref, n.rect, n.label, n.text) for n in self.review.records]
            return
        term = self.query.text().strip()
        pdf = self.view.doc.pdf
        start = time.monotonic()
        while self.pos < len(pdf) and time.monotonic() - start < 0.009:
            i = self.pos
            self.pos += 1
            try:
                page = pdf[i]
                hits = page.search_for(term)
                if hits:
                    self.view.search_marks[i] = hits
                    tp = page.get_textpage()
                    for rect in hits:
                        excerpt = page.get_textbox(rect + (-65, -1, 85, 1), textpage=tp)
                        self.items.append((i, rect))
                        self.results.addItem(f"第 {i + 1} 页\n{excerpt.strip()[:100] or term}")
                    if self.results.currentRow() < 0 and self.target_page in (None, i):
                        self.results.setCurrentRow(len(self.items) - len(hits))
                        self.target_page = None
                    self.view.viewport().update()
            except Exception as exc:
                self.message_error(i, exc)
        self.count.setText(
            f"找到 {len(self.items)} 处"
            + (f"  ·  正在查找第 {self.pos + 1} 页" if self.pos < len(pdf) else "")
        )
        if self.pos >= len(pdf):
            self.timer.stop()

    def message_error(self, i, exc):
        self.view.message.emit(f"无法读取第 {i + 1} 页 · {exc}")

    def go_match(self, row):
        if 0 <= row < len(self.items) and self.view and self.mode == "search":
            i, rect = self.items[row]
            self.view.search_focus = (i, rect)
            self.view.jump(i, rect)

    def next_result(self, step=1):
        if self.delay.isActive():
            self.restart()
        elif self.mode == "search" and self.items:
            self.results.setCurrentRow((self.results.currentRow() + step) % len(self.items))

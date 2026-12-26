"""The local document library, shared by the dashboard and document tabs."""

from datetime import datetime
from pathlib import Path
import os

import pymupdf as fitz
from PySide6.QtCore import Qt, QSize, QTimer, QFileSystemWatcher, QStandardPaths, QMimeData, QUrl
from PySide6.QtGui import QGuiApplication, QImage, QPixmap, QBrush, QColor, QKeySequence
from PySide6.QtWidgets import (
    QFrame,
    QWidget,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QHBoxLayout,
    QTreeWidget,
    QTreeWidgetItem,
    QHeaderView,
    QLineEdit,
    QAbstractItemView,
    QInputDialog,
    QMessageBox,
    QMenu,
    QFileDialog,
    QButtonGroup,
    QComboBox,
    QSizePolicy,
    QStackedWidget,
    QScroller,
)
from style import icon, tool, action, popup, ORANGE
from panels import heading
from file_ops import safe_name, copy_path, move_path, trash, show_folder, update_paths


def size_label(n):
    if n is None:
        return "—"
    for suffix in ("B", "KB", "MB", "GB"):
        if n < 1024 or suffix == "GB":
            return f"{n:.1f} {suffix}" if suffix != "B" else f"{n} B"
        n /= 1024


def button(label, symbol, callback, primary=False):
    b = QPushButton(icon(symbol, "white" if primary else ORANGE), " " + label)
    if primary:
        b.setProperty("primary", True)
    b.clicked.connect(lambda _=False: callback())
    return b


def soft_label(text=""):
    w = QLabel(text)
    w.setTextFormat(Qt.PlainText)
    w.setStyleSheet("color:#687687;font-size:12px;")
    return w


class Entry:
    def __init__(self, path, view=None, folder=False):
        self.path = path
        self.view = view
        self.folder = folder
        self.name = (path.name or str(path)) if path else view.title
        self.size = self.time = None
        self.missing = False
        if path:
            try:
                stat = path.stat()
                if not folder:
                    self.size = stat.st_size
                self.time = stat.st_mtime
            except OSError:
                self.missing = True

    @property
    def key(self):
        return self.path or self.view

    @property
    def dirty(self):
        return bool(self.view and self.view.doc.dirty)


class Preview(QFrame):
    def __init__(self, home):
        super().__init__()
        self.home = home
        self.setObjectName("preview")
        self.setStyleSheet("#preview{background:white;border:1px solid #dfe5ec;border-radius:12px;}")
        self.setFixedWidth(255)
        box = QVBoxLayout(self)
        box.setContentsMargins(16, 14, 16, 14)
        box.setSpacing(9)
        top = QHBoxLayout()
        top.addWidget(heading("文件预览", 15))
        top.addStretch()
        top.addWidget(tool("X", "关闭预览", lambda: home.eye.setChecked(False), size=30, glyph=16))
        box.addLayout(top)
        self.image = QLabel()
        self.image.setAlignment(Qt.AlignCenter)
        self.image.setTextFormat(Qt.PlainText)
        self.image.setStyleSheet("background:#eef1f5;border-radius:7px;color:#6d7988;padding:5px;")
        self.image.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.image.setMinimumHeight(64)
        self.image.setWordWrap(True)
        box.addWidget(self.image, 1)
        self.navigation = QWidget()
        nav = QHBoxLayout(self.navigation)
        nav.setContentsMargins(0, 0, 0, 0)
        self.prev = tool("ChevronLeft", "上一预览页", lambda: self.step(-1), size=30)
        nav.addWidget(self.prev)
        self.page = soft_label()
        self.page.setAlignment(Qt.AlignCenter)
        nav.addWidget(self.page, 1)
        self.next = tool("ChevronRight", "下一预览页", lambda: self.step(1), size=30)
        nav.addWidget(self.next)
        box.addWidget(self.navigation)
        self.name = heading("")
        self.name.setTextFormat(Qt.PlainText)
        self.info = soft_label()
        self.path = soft_label()
        self.path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        for label in [self.name, self.info, self.path]:
            label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            box.addWidget(label)
        self.enter = button("打开", "FolderOpen", self.activate, True)
        box.addWidget(self.enter)
        self.timer = QTimer(self, singleShot=True, interval=100)
        self.timer.timeout.connect(self.render)
        self.row = None
        self.index = 0

    def activate(self):
        if self.row:
            self.home.enter(self.row, self.index if self.navigation.isVisible() and self.moved else None)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.row:
            self.timer.start()

    def showEvent(self, event):
        super().showEvent(event)
        if self.row:
            self.timer.start()

    def step(self, delta):
        self.index += delta
        self.moved = True
        self.render()

    def show_selection(self, rows):
        self.timer.stop()
        self.row = rows[0] if len(rows) == 1 else None
        self.navigation.hide()
        self.enter.setVisible(self.row is not None)
        self.image.clear()
        self.name.clear()
        self.info.clear()
        self.path.clear()
        self.moved = False
        if not self.row:
            if rows:
                self.image.setText(
                    f"已选中 {len(rows)} 项\n\n合计 {size_label(sum(r.size or 0 for r in rows))}"
                )
            else:
                self.image.setText("选中文件预览页面\n双击可直接打开")
            return
        row = self.row
        self.index = row.view.current if row.view else 0
        self.name.setText(self.name.fontMetrics().elidedText(row.name, Qt.ElideMiddle, 220))
        self.name.setToolTip(row.name)
        location = str(row.path.parent) if row.path else "尚未保存"
        self.path.setText(self.path.fontMetrics().elidedText(location, Qt.ElideMiddle, 220))
        self.path.setToolTip(location)
        self.info.setText(
            ("有修改未保存" if row.dirty else "文件夹" if row.folder else size_label(row.size))
            + (datetime.fromtimestamp(row.time).strftime("  ·  %Y-%m-%d %H:%M") if row.time else "")
        )
        self.enter.setText(" 进入文件夹" if row.folder else " 切换到文档" if row.view else " 打开文档")
        if row.missing and not row.view:
            self.image.setText("文件可能已移动或删除")
            self.enter.setText(" 重新定位")
        elif row.folder:
            self.image.setPixmap(icon("Folder", "#d18a31").pixmap(60, 60))
        elif self.isVisible():
            self.timer.start()

    def render(self):
        row = self.row
        if not self.isVisible() or not row or row.folder or (row.missing and not row.view):
            return
        pdf = None
        try:
            pdf = row.view.doc.pdf if row.view else fitz.open(str(row.path))
            if pdf.is_encrypted:
                self.image.setText("受密码保护\n打开后输入密码查看")
                return
            self.index = max(0, min(self.index, len(pdf) - 1))
            self.navigation.show()
            self.page.setText(f"{self.index + 1}  /  {len(pdf)}")
            self.prev.setEnabled(self.index > 0)
            self.next.setEnabled(self.index + 1 < len(pdf))
            page = pdf[self.index]
            width, height = max(32, self.image.width() - 14), max(32, self.image.height() - 14)
            scale = min(width / page.rect.width, height / page.rect.height, 4)
            ratio = self.devicePixelRatioF()
            pix = page.get_pixmap(matrix=fitz.Matrix(scale * ratio, scale * ratio), alpha=False)
            img = QImage(pix.samples_mv, pix.width, pix.height, pix.stride, QImage.Format_RGB888)
            thumb = QPixmap.fromImage(img.copy())
            thumb.setDevicePixelRatio(ratio)
            self.image.setPixmap(thumb)
        except Exception:
            self.image.setText("无法预览此文件")
            self.navigation.hide()
        finally:
            if pdf is not None and not row.view:
                pdf.close()


class Home(QWidget):
    def __init__(self, win, prefs):
        super().__init__()
        self.win = win
        self.prefs = prefs
        self.mode = "recent"
        self.folder = None
        self.back = []
        self.forward = []
        self.rows = []
        self.filtered = []
        self.setObjectName("library")
        self.setAttribute(Qt.WA_StyledBackground)
        self.setStyleSheet("""#library{background:#f5f7fa;}
          #library QPushButton{padding:7px 11px;}
          #library QToolButton[section="true"]{padding:8px 10px;font-weight:600;color:#4e5d70;}
          #library QToolButton[section="true"]:checked{background:#ffe6db;color:#b53f20;}
          #library QToolButton[section="true"]:hover{background:#f7e8e1;}
          #library QTreeWidget{border:0;border-radius:7px;}
          #library QTreeWidget::item{padding:4px 3px;}
          #library QTreeWidget::item:selected{background:#fff0e9;color:#913a21;}
          #library QHeaderView::section{background:#f7f9fb;color:#6a7789;font-size:12px;border:none;
                border-bottom:1px solid #e8ebef;padding:7px 5px;}""")
        box = QVBoxLayout(self)
        box.setContentsMargins(24, 19, 24, 16)
        box.setSpacing(12)
        top = QHBoxLayout()
        top.addWidget(heading("文件管理", 23))
        top.addStretch()
        self.new = button("新建", "FilePlus2", self.new_menu)
        top.addWidget(self.new)
        top.addWidget(button("打开文件夹", "Folder", self.choose_folder))
        top.addWidget(button("打开 PDF", "FolderOpen", win.open_dialog, True))
        box.addLayout(top)
        self.quick = QWidget()
        row = QHBoxLayout(self.quick)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(9)
        self.shortcuts = []
        for k, sym, text in [
            ("notebook", "NotebookPen", "新建笔记"),
            ("create_merge", "Combine", "合并 PDF"),
            ("create_images", "Images", "图片转 PDF"),
            ("create_office", "FileInput", "Office 转 PDF"),
            ("docx", "FileOutput", "PDF 转 Word"),
            ("tools", "LayoutGrid", "全部工具"),
        ]:
            b = button(text, sym, lambda cmd=k: win.run(cmd))
            b.setFixedHeight(51)
            b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            self.shortcuts.append(b)
            row.addWidget(b)
        box.addWidget(self.quick)
        sections = QHBoxLayout()
        sections.setSpacing(4)
        self.group = QButtonGroup(self)
        self.tabs = {}
        for key, sym, label in [
            ("recent", "Clock3", "最近"),
            ("favorites", "Star", "收藏"),
            ("local", "Folder", "本地文件"),
            ("opened", "BookOpen", "已打开"),
        ]:
            b = tool(sym, label, lambda k=key: self.show_mode(k), size=37, check=True, glyph=17)
            b.setProperty("section", True)
            b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            b.setText(" " + label)
            b.setMinimumWidth(0)
            b.setMaximumWidth(150)
            b.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
            self.group.addButton(b)
            self.tabs[key] = b
            sections.addWidget(b)
        sections.addStretch()
        self.query = QLineEdit()
        self.query.setClearButtonEnabled(True)
        self.query.addAction(icon("Search", "#8490a1"), QLineEdit.LeadingPosition)
        self.query.setPlaceholderText("筛选文件名或路径")
        self.query.setMinimumWidth(102)
        self.query.setMaximumWidth(265)
        self.query.textChanged.connect(self.fill)
        self.query.returnPressed.connect(self.open_first)
        sections.addWidget(self.query, 1)
        self.find = tool("FileSearch", "跨文件查正文  Ctrl+Shift+F", self.search, size=37)
        self.find.setText(" 查正文")
        self.find.setMaximumWidth(94)
        sections.addWidget(self.find)
        self.eye = tool("PanelRight", "显示或隐藏预览", size=37, check=True)
        self.eye.setChecked(prefs.value("show_preview", True, type=bool))
        self.eye.toggled.connect(self.toggle_preview)
        sections.addWidget(self.eye)
        box.addLayout(sections)
        self.pathbar = QWidget()
        pathrow = QHBoxLayout(self.pathbar)
        pathrow.setContentsMargins(0, 0, 0, 0)
        pathrow.setSpacing(4)
        self.prev = tool("ArrowLeft", "后退", lambda: self.travel(-1))
        self.next = tool("ArrowRight", "前进", lambda: self.travel(1))
        self.up = tool("ArrowUp", "上级目录", self.parent_folder)
        self.pin = tool("Star", "收藏此文件夹", self.pin_folder, check=True)
        self.mkdir = tool("FolderPlus", "新建文件夹", self.new_folder)
        self.mkdir.setText(" 新建文件夹")
        self.mkdir.setMaximumWidth(120)
        self.starter = tool("House", "常用位置", lambda: self.browse(None))
        self.address = QLineEdit()
        self.address.setPlaceholderText("输入文件夹路径，按回车访问")
        self.address.returnPressed.connect(self.go_path)
        for b in [self.prev, self.next, self.up, self.starter, self.address, self.pin, self.mkdir]:
            pathrow.addWidget(b)
        box.addWidget(self.pathbar)
        content = QHBoxLayout()
        content.setSpacing(14)
        box.addLayout(content, 1)
        self.card = QFrame()
        self.card.setObjectName("filecard")
        self.card.setStyleSheet("#filecard{background:white;border:1px solid #dfe5ec;border-radius:12px;}")
        content.addWidget(self.card, 1)
        wrap = QVBoxLayout(self.card)
        wrap.setContentsMargins(10, 8, 10, 8)
        wrap.setSpacing(6)
        controls = QHBoxLayout()
        controls.setSpacing(4)
        self.count = soft_label()
        controls.addWidget(self.count)
        controls.addStretch()
        self.order = QComboBox()
        self.order.setAccessibleName("排序方式")
        self.order.addItems(
            ["默认顺序", "名称 A → Z", "名称 Z → A", "最近修改", "最早修改", "大文件优先", "小文件优先"]
        )
        self.order.currentIndexChanged.connect(self.fill)
        self.order.setFixedWidth(130)
        controls.addWidget(self.order)
        self.multi = tool("SquareCheck", "触控多选", self.multiselect, size=32, check=True)
        controls.addWidget(self.multi)
        controls.addWidget(tool("RefreshCw", "刷新  F5", self.refresh, size=32, glyph=17))
        self.options = tool("Ellipsis", "更多文件操作", self.menu, size=32)
        controls.addWidget(self.options)
        wrap.addLayout(controls)
        self.pages = QStackedWidget()
        wrap.addWidget(self.pages, 1)
        self.files = QTreeWidget()
        self.files.setRootIsDecorated(False)
        self.files.setUniformRowHeights(True)
        self.files.setIconSize(QSize(22, 22))
        self.files.setHeaderLabels(["名称", "所在位置", "修改时间", "大小", "☆"])
        self.files.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.files.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        QScroller.grabGesture(self.files.viewport(), QScroller.TouchGesture)
        self.files.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.files.setTextElideMode(Qt.ElideMiddle)
        self.files.setContextMenuPolicy(Qt.CustomContextMenu)
        self.files.customContextMenuRequested.connect(self.context)
        self.files.itemSelectionChanged.connect(self.selection)
        self.files.itemDoubleClicked.connect(self.double_click)
        self.files.itemClicked.connect(self.on_click)
        self.files.header().setStretchLastSection(False)
        self.files.header().setSectionResizeMode(QHeaderView.Fixed)
        self.files.header().setSectionResizeMode(0, QHeaderView.Stretch)
        for i, w in enumerate([165, 144, 88, 43], 1):
            self.files.setColumnWidth(i, w)
        self.files.header().setSectionsClickable(True)
        self.files.header().sectionClicked.connect(self.sort)
        self.files.installEventFilter(self)
        self.pages.addWidget(self.files)
        empty = QWidget()
        empt = QVBoxLayout(empty)
        empt.addStretch()
        mark = QLabel()
        mark.setPixmap(icon("FolderOpen", "#c45534").pixmap(42, 42))
        empt.addWidget(mark, 0, Qt.AlignCenter)
        self.empty_title = heading("", 17)
        empt.addWidget(self.empty_title, 0, Qt.AlignCenter)
        self.empty_desc = soft_label()
        self.empty_desc.setWordWrap(True)
        self.empty_desc.setAlignment(Qt.AlignCenter)
        empt.addWidget(self.empty_desc)
        self.demo = button("打开入门示例", "BookOpen", win.example)
        empt.addWidget(self.demo, 0, Qt.AlignCenter)
        self.places = QWidget()
        line = QHBoxLayout(self.places)
        line.setContentsMargins(0, 9, 0, 0)
        for label, role in (
            ("桌面", QStandardPaths.DesktopLocation),
            ("下载", QStandardPaths.DownloadLocation),
            ("文档", QStandardPaths.DocumentsLocation),
        ):
            line.addWidget(
                button(label, "Folder", lambda r=role: self.browse(QStandardPaths.writableLocation(r)))
            )
        empt.addWidget(self.places, 0, Qt.AlignCenter)
        empt.addStretch()
        self.pages.addWidget(empty)
        self.bottom = QWidget()
        actions = QHBoxLayout(self.bottom)
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(4)
        self.buttons = {}
        for key, sym, name in [
            ("open", "FolderOpen", "打开"),
            ("star", "Star", "收藏"),
            ("rename", "Pencil", "重命名"),
            ("merge", "Combine", "合并"),
            ("copy", "Copy", "复制到"),
            ("move", "FolderInput", "移动到"),
            ("trash", "Trash2", "回收站"),
            ("more", "Ellipsis", "更多"),
        ]:
            b = tool(sym, name, lambda k=key: self.perform(k), size=35, glyph=17)
            b.setMinimumWidth(35)
            b.setMaximumWidth(103)
            b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            b.setText(" " + name)
            b.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
            self.buttons[key] = b
            actions.addWidget(b)
        actions.addStretch()
        wrap.addWidget(self.bottom)
        self.preview = Preview(self)
        content.addWidget(self.preview)
        self.help = soft_label("单击预览  ·  双击打开  ·  按住 Ctrl 或 Shift 多选  ·  拖入文件夹即可浏览")
        box.addWidget(self.help)
        self.watcher = QFileSystemWatcher(self)
        self.reload_timer = QTimer(self, interval=320, singleShot=True)
        self.reload_timer.timeout.connect(self.refresh)
        self.watcher.directoryChanged.connect(lambda *_: self.reload_timer.start())
        self.tabs["recent"].setChecked(True)
        self.pathbar.hide()
        self.bottom.hide()
        self.preview.hide()

    def minimumSizeHint(self):
        return QSize(550, 416)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.layout_width()

    def layout_width(self):
        w = self.width()
        self.quick.setVisible(self.height() >= 550)
        self.help.setVisible(self.height() >= 500)
        self.shortcuts[3].setVisible(w >= 900)
        self.shortcuts[4].setVisible(w >= 790)
        self.find.setToolButtonStyle(Qt.ToolButtonTextBesideIcon if w >= 865 else Qt.ToolButtonIconOnly)
        self.mkdir.setToolButtonStyle(Qt.ToolButtonTextBesideIcon if w >= 865 else Qt.ToolButtonIconOnly)
        self.preview.setVisible(self.eye.isChecked() and w >= 850 and bool(self.filtered))
        self.eye.setVisible(w >= 850)
        wide = w - (269 if not self.preview.isHidden() else 0)
        self.files.setColumnHidden(1, wide < 730 or (self.mode == "local" and self.folder is not None))
        self.files.setColumnHidden(2, wide < 480)
        self.files.setColumnHidden(3, wide < 565)
        self.files.setColumnWidth(1, min(245, max(140, int(wide * 0.23))))
        for b in self.buttons.values():
            b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon if wide > 610 else Qt.ToolButtonIconOnly)
        if not self.preview.isHidden() and self.preview.row is None:
            self.preview.show_selection(self.selected())

    def toggle_preview(self, enabled):
        self.prefs.setValue("show_preview", enabled)
        self.layout_width()

    def new_menu(self):
        m = QMenu(self)
        for key, sym, text in [
            ("new", "FilePlus", "空白 PDF     Ctrl+N"),
            ("notebook", "NotebookPen", "新建笔记本"),
            ("create_images", "Images", "图片转 PDF"),
            ("create_merge", "Combine", "合并 PDF"),
            ("create_office", "FileInput", "Office 转 PDF"),
        ]:
            action(m, text, lambda k=key: self.win.run(k), sym)
        popup(self.new, m)
        m.deleteLater()

    def multiselect(self):
        self.files.setSelectionMode(
            QAbstractItemView.MultiSelection
            if self.multi.isChecked()
            else QAbstractItemView.ExtendedSelection
        )
        if self.multi.isChecked():
            self.win.toast_message("逐项点选，完成后再点一次多选按钮")

    def selected(self):
        return [x.data(0, Qt.UserRole) for x in self.files.selectedItems()]

    def favorites(self):
        return [Path(p) for p in self.prefs.value("favorites", [], type=list) or []]

    def toggle_star(self, paths):
        old = self.favorites()
        if all(p in old for p in paths):
            old = [p for p in old if p not in paths]
        else:
            old.extend(p for p in paths if p not in old)
        self.prefs.setValue("favorites", [str(p) for p in old])
        if self.isVisible():
            self.refresh()

    def pin_folder(self):
        if self.folder:
            self.toggle_star([self.folder])

    def show_mode(self, mode):
        self.mode = mode
        self.tabs[mode].setChecked(True)
        self.query.blockSignals(True)
        self.query.clear()
        self.query.blockSignals(False)
        self.files.clearSelection()
        self.pathbar.setVisible(mode == "local")
        self.order.blockSignals(True)
        self.order.setCurrentIndex(0)
        self.order.blockSignals(False)
        self.refresh()

    def browse(self, path, remember=True):
        if path:
            path = Path(path).absolute()
            if not path.is_dir():
                QMessageBox.warning(self, "无法访问", "文件夹不存在或不可访问。")
                return
        if remember and self.folder != path:
            self.back.append(self.folder)
            self.forward.clear()
        self.folder = path
        self.win.tabs.setCurrentIndex(0)
        self.show_mode("local")

    def choose_folder(self):
        path = QFileDialog.getExistingDirectory(self, "打开本地文件夹", str(self.folder or ""))
        if path:
            self.browse(Path(path))

    def go_path(self):
        text = self.address.text().strip().strip('"')
        if not text:
            self.browse(None)
            return
        if not Path(text).is_absolute():
            QMessageBox.warning(self, "路径无效", "请输入完整的文件夹路径。")
            return
        self.browse(Path(text))

    def travel(self, delta):
        source, dest = (self.back, self.forward) if delta < 0 else (self.forward, self.back)
        if source:
            dest.append(self.folder)
            self.browse(source.pop(), False)

    def parent_folder(self):
        if self.folder:
            self.browse(self.folder.parent if self.folder.parent != self.folder else None)

    def new_folder(self):
        if not self.folder:
            return
        text, ok = QInputDialog.getText(self, "新建文件夹", "文件夹名称")
        if ok:
            try:
                name = self.folder / safe_name(text)
                name.mkdir()
                self.refresh()
                self.select_paths([name])
            except (OSError, ValueError) as error:
                QMessageBox.warning(self, "未创建文件夹", str(error))

    def views(self):
        return [self.win.stack.widget(i) for i in range(1, self.win.stack.count())]

    def locations(self):
        seen = set()
        for name, role in (
            ("桌面", QStandardPaths.DesktopLocation),
            ("下载", QStandardPaths.DownloadLocation),
            ("文档", QStandardPaths.DocumentsLocation),
            ("个人文件夹", QStandardPaths.HomeLocation),
        ):
            where = QStandardPaths.writableLocation(role)
            if where and Path(where) not in seen:
                row = Entry(Path(where), folder=True)
                row.name = name
                seen.add(row.path)
                yield row
        for path in self.favorites():
            if path not in seen and path.is_dir():
                seen.add(path)
                yield Entry(path, folder=True)
        for path in dict.fromkeys(Path(p).parent for p in self.win.recent()):
            if path not in seen:
                seen.add(path)
                yield Entry(path, folder=True)

    def hideEvent(self, e):
        self.stop_watching()
        self.preview.timer.stop()
        super().hideEvent(e)

    def stop_watching(self):
        self.reload_timer.stop()
        paths = self.watcher.directories()
        if paths:
            self.watcher.removePaths(paths)

    def refresh(self):
        self.stop_watching()
        self.rows = []
        active = {Path(v.doc.path): v for v in self.views() if v.doc.path}
        favorites = self.favorites()
        failure = None
        if self.mode == "local":
            self.prev.setEnabled(bool(self.back))
            self.next.setEnabled(bool(self.forward))
            self.address.setText(str(self.folder or ""))
            for b in (self.pin, self.up, self.mkdir):
                b.setEnabled(bool(self.folder))
            self.pin.setChecked(self.folder in favorites)
            if self.folder:
                try:
                    with os.scandir(self.folder) as items:
                        for item in items:
                            if item.is_symlink() or item.is_junction():
                                continue
                            is_dir = item.is_dir(follow_symlinks=False)
                            if is_dir or (item.name.lower().endswith(".pdf") and item.is_file()):
                                path = Path(item.path)
                                self.rows.append(Entry(path, active.get(path), is_dir))
                    if self.isVisible():
                        self.watcher.addPath(str(self.folder))
                    self.rows.sort(key=lambda r: (not r.folder, r.name.casefold()))
                except OSError as error:
                    failure = str(error)
            else:
                self.rows = list(self.locations())
        elif self.mode == "opened":
            self.rows = [Entry(Path(v.doc.path) if v.doc.path else None, v) for v in self.views()]
        else:
            paths = favorites if self.mode == "favorites" else [Path(p) for p in self.win.recent()]
            self.rows = [Entry(p, active.get(p), self.mode == "favorites" and p.is_dir()) for p in paths]
        self.fill()
        if failure:
            self.empty_title.setText("文件夹不可用")
            self.empty_desc.setText(failure)

    def sort(self, col):
        keys = {0: 1, 2: 3, 3: 5}
        if col in keys:
            index = keys[col]
            self.order.setCurrentIndex(index + 1 if self.order.currentIndex() == index else index)

    def fill(self, *_):
        selected = {r.key for r in self.selected()}
        scroll = self.files.verticalScrollBar().value()
        terms = self.query.text().lower().split()
        self.filtered = [
            r for r in self.rows if all(t in (r.name + " " + str(r.path or "")).lower() for t in terms)
        ]
        how = self.order.currentIndex()
        if how:
            self.filtered.sort(
                key=lambda r: (
                    r.name.casefold() if how <= 2 else (r.time or 0) if how <= 4 else (r.size or 0)
                ),
                reverse=how in (2, 3, 5),
            )
            self.filtered.sort(key=lambda r: not r.folder)
        files = self.files
        files.setUpdatesEnabled(False)
        files.blockSignals(True)
        files.clear()
        stars = set(self.favorites())
        try:
            for row in self.filtered:
                status = (
                    "找不到文件"
                    if row.missing
                    else ("未保存" if row.dirty else "已打开" if row.view else "")
                )
                label = row.name + ("   ·  " + status if status else "")
                when = datetime.fromtimestamp(row.time).strftime("%Y-%m-%d %H:%M") if row.time else "—"
                loc = str(row.path if row.folder else row.path.parent) if row.path else "内存文档"
                it = QTreeWidgetItem(files, [label, loc, when, size_label(row.size), ""])
                it.setToolTip(0, str(row.path or row.name))
                it.setToolTip(1, loc)
                it.setData(0, Qt.UserRole, row)
                it.setSizeHint(0, QSize(50, 41))
                it.setIcon(
                    0,
                    icon(
                        "Folder" if row.folder else "FileX2" if row.missing else "FileText",
                        "#ce8426" if row.folder else "#9aa7b5" if row.missing else ORANGE,
                    ),
                )
                if row.path:
                    it.setText(4, "★" if row.path in stars else "☆")
                    it.setTextAlignment(4, Qt.AlignCenter)
                    it.setToolTip(4, "取消收藏" if row.path in stars else "加入收藏")
                    it.setForeground(4, QBrush(QColor("#d97316" if row.path in stars else "#8896a6")))
                for i in (1, 2, 3):
                    it.setForeground(i, QBrush(QColor("#687587")))
                if row.key in selected:
                    it.setSelected(True)
        finally:
            files.blockSignals(False)
            files.setUpdatesEnabled(True)
        self.pages.setCurrentIndex(0 if self.filtered else 1)
        self.files.verticalScrollBar().setValue(scroll if selected else 0)
        self.order.setVisible(bool(self.filtered))
        self.multi.setVisible(bool(self.filtered))
        if not self.filtered:
            messages = {
                "recent": ("打开第一份 PDF", "拖入 PDF 或文件夹，也可以用两页示例试写和批注。"),
                "favorites": ("还没有收藏", "在文件列表中点 ☆，把常用文件或文件夹放到这里。"),
                "opened": ("没有打开的文档", "打开的标签和未保存的笔记会列在这里。"),
                "local": ("没有 PDF 或子文件夹", "可新建文件夹，或从其他位置复制 PDF 到这里。"),
            }
            title, desc = ("没有匹配项", "请换一个关键词，或清空筛选。") if terms else messages[self.mode]
            self.empty_title.setText(title)
            self.empty_desc.setText(desc)
            self.demo.setVisible(self.mode == "recent" and not terms)
            self.places.setVisible(
                self.mode in ("recent", "favorites") and not terms and self.height() > 545
            )
        self.layout_width()
        self.selection()

    def select_paths(self, paths):
        self.files.clearSelection()
        for i, row in enumerate(self.filtered):
            if row.path in paths:
                item = self.files.topLevelItem(i)
                item.setSelected(True)
                self.files.scrollToItem(item)

    def selection(self):
        rows = self.selected()
        self.count.setText(
            f"已选 {len(rows)} 项"
            if rows
            else "常用位置与最近文件夹"
            if self.mode == "local" and not self.folder
            else f"{len(self.filtered)} 项"
        )
        self.bottom.setVisible(bool(rows))
        usable = bool(rows) and all(r.path and not r.missing and not r.folder for r in rows)
        for k in ("copy", "move", "trash"):
            self.buttons[k].setVisible(usable)
        self.buttons["rename"].setVisible(usable and len(rows) == 1)
        self.buttons["merge"].setVisible(usable and len(rows) > 1)
        self.buttons["star"].setVisible(bool(rows) and all(r.path for r in rows))
        favorites = set(self.favorites())
        self.buttons["star"].setText(
            " 取消收藏" if rows and all(r.path in favorites for r in rows) else " 收藏"
        )
        self.buttons["open"].setVisible(len(rows) == 1 or all(not r.folder and not r.missing for r in rows))
        self.preview.show_selection(rows)

    def enter(self, row, index=None):
        if row.view:
            self.win.tabs.setCurrentIndex(self.win.stack.indexOf(row.view))
        elif row.missing:
            return self.locate(row)
        elif row.folder:
            return self.browse(row.path)
        elif not self.win.open_file(row.path):
            return
        if index is not None and self.win.view:
            self.win.view.jump(index)

    def locate(self, row):
        if row.folder:
            path = QFileDialog.getExistingDirectory(self, "重新定位文件夹")
        else:
            path, _ = QFileDialog.getOpenFileName(self, "重新定位 PDF", "", "PDF (*.pdf)")
        if path:
            path = Path(path).resolve()
            update_paths(self.prefs, row.path, path)
            self.refresh()
            self.select_paths([path])

    def double_click(self, item, column):
        if column != 4:
            self.enter(item.data(0, Qt.UserRole))

    def on_click(self, item, column):
        if column == 4:
            row = item.data(0, Qt.UserRole)
            if row.path:
                self.toggle_star([row.path])

    def open_first(self):
        if self.filtered:
            self.enter(self.filtered[0])

    def eventFilter(self, obj, event):
        if obj is self.files and event.type() == event.Type.KeyPress:
            if event.matches(QKeySequence.Copy):
                self.perform("clipboard")
            elif event.matches(QKeySequence.Paste):
                self.perform("paste")
            elif event.key() in (Qt.Key_Return, Qt.Key_Enter):
                self.perform("open")
            elif event.key() == Qt.Key_F2:
                self.perform("rename")
            elif event.key() == Qt.Key_Delete:
                self.perform("trash")
            elif event.key() == Qt.Key_D and event.modifiers() == Qt.ControlModifier:
                self.perform("duplicate")
            elif event.key() == Qt.Key_Backspace and self.mode == "local":
                self.parent_folder()
            else:
                return False
            return True
        return super().eventFilter(obj, event)

    def context(self, pos):
        item = self.files.itemAt(pos)
        if item and not item.isSelected():
            self.files.setCurrentItem(item)
        self.menu(self.files.viewport().mapToGlobal(pos))

    def menu(self, pos=None, *, button=None):
        rows = self.selected()
        m = QMenu(self)

        def cmd(k, label, sym):
            action(m, label, lambda: self.perform(k), sym)

        if rows:
            if len(rows) == 1 or all(not r.folder for r in rows):
                cmd("open", "打开", "FolderOpen")
            if all(r.path for r in rows):
                cmd(
                    "star",
                    "取消收藏" if all(r.path in self.favorites() for r in rows) else "加入收藏",
                    "Star",
                )
                if len(rows) == 1:
                    if rows[0].missing:
                        cmd("locate", "重新定位", "FolderOpen")
                    else:
                        cmd("show", "在资源管理器中查看", "FolderOpen")
                cmd("path", "复制路径", "Link")
                if all(not r.folder and not r.missing for r in rows):
                    m.addSeparator()
                    if len(rows) == 1:
                        cmd("rename", "重命名      F2", "Pencil")
                        cmd("edit_text", "编辑原文", "FilePenLine")
                        cmd("manage", "整理页面", "Layers")
                        cmd("docx", "转为 Word", "FileOutput")
                        cmd("compress", "压缩 PDF", "FileArchive")
                    else:
                        cmd("merge", "合并选中的 PDF", "Combine")
                    cmd("duplicate", "在原文件夹创建副本    Ctrl+D", "CopyPlus")
                    cmd("clipboard", "复制文件    Ctrl+C", "Copy")
                    cmd("copy", "复制到文件夹…", "FolderInput")
                    cmd("move", "移动到文件夹…", "Move")
                    cmd("trash", "移到回收站…", "Trash2")
            if self.mode == "recent":
                cmd("forget", "仅从最近记录移除", "X")
            m.addSeparator()
        if self.mode == "local" and self.folder:
            action(m, "新建文件夹", self.new_folder, "FolderPlus")
            cmd("paste", "粘贴 PDF 副本    Ctrl+V", "ClipboardPaste")
        if self.mode == "recent":
            action(m, "清空最近记录", self.clear_history, "FileX2")
        if self.mode == "opened":
            action(m, "保存全部修改", self.win.save_all, "SaveAll")
            action(m, "关闭全部文档", self.win.close_all, "X")
        action(m, "恢复上次打开的文档", self.win.restore_session, "FileClock")
        action(m, "跨文件查正文", self.search, "FileSearch")
        action(m, "打开入门示例", self.win.example, "BookOpen")
        if pos is None:
            popup(button if button is not None else self.options, m, align_right=button is None)
        else:
            m.exec(pos)
        m.deleteLater()

    def clear_history(self):
        if (
            QMessageBox.question(
                self,
                "清空最近记录",
                "清空最近记录与阅读页码？原文件和收藏会保留。",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            == QMessageBox.Yes
        ):
            for k in ("recent", "locations", "last_session"):
                self.prefs.remove(k)
            self.win.closed_tabs.clear()
            self.refresh()

    def search(self):
        if self.win.view:
            source = Path(self.win.view.doc.path).parent if self.win.view.doc.path else None
        else:
            rows = self.selected()
            if len(rows) == 1 and rows[0].folder:
                source = rows[0].path
            elif rows:
                source = [r.path for r in rows if r.path and not r.folder]
            elif self.mode == "local" and self.folder and not self.query.text().strip():
                source = self.folder
            else:
                source = [r.path for r in self.filtered if r.path and not r.folder]
        if not source:
            folder = QFileDialog.getExistingDirectory(self.win, "选择要搜索的文件夹")
            if not folder:
                return
            source = Path(folder)
        from folder_search import search_files

        search_files(self.win, source, self.win.open_hit)

    def perform(self, k):
        rows = self.selected()
        paths = [r.path for r in rows if r.path]
        if k == "more":
            return self.menu(button=self.buttons["more"])
        if k == "paste":
            return self.paste()
        if not rows:
            return
        if k == "open":
            if len(rows) > 1 and any(r.folder or r.missing for r in rows):
                return
            if (
                len(rows) > 10
                and QMessageBox.question(
                    self,
                    "打开文档",
                    f"一次打开 {len(rows)} 份 PDF？",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                != QMessageBox.Yes
            ):
                return
            for r in rows:
                self.enter(r)
            return
        if k == "locate":
            return self.locate(rows[0])
        if k in ("edit_text", "manage", "docx", "compress"):
            self.enter(rows[0])
            if self.win.view:
                self.win.run(k)
            return
        if k == "star" and paths:
            return self.toggle_star(paths)
        if k == "forget":
            for path in paths:
                self.win.forget(str(path))
            return
        if k == "path":
            QGuiApplication.clipboard().setText("\n".join(map(str, paths)))
            return
        if k == "show":
            return show_folder(paths[0])
        if not paths or any(not r.path or r.folder or r.missing for r in rows):
            return
        if k in ("clipboard", "merge", "copy", "duplicate") and any(r.dirty for r in rows):
            self.win.toast_message("有文件尚未保存，请先保存更改再复制或合并。")
            return
        if k == "clipboard":
            data = QMimeData()
            data.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
            QGuiApplication.clipboard().setMimeData(data)
            self.win.toast_message(f"已复制 {len(paths)} 份 PDF")
            return
        if k == "merge":
            from page_tools import create_pdf

            path = create_pdf(self.win, "merge", [str(p) for p in paths])
            if path:
                self.win.open_file(path)
            return
        if k == "trash":
            if any(r.view for r in rows):
                self.win.toast_message("请先关闭要移到回收站的文档。")
                return
            listing = "\n".join(str(p) for p in paths[:5])
            if len(paths) > 5:
                listing += "\n…"
            if (
                QMessageBox.question(
                    self,
                    "移到回收站",
                    f"将 {len(paths)} 份原文件移到系统回收站？\n\n{listing}",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                != QMessageBox.Yes
            ):
                return
        target = None
        if k == "rename":
            if len(rows) != 1:
                return
            name, ok = QInputDialog.getText(self, "重命名 PDF", "新文件名", text=paths[0].stem)
            if not ok:
                return
            try:
                target = paths[0].with_name(safe_name(name, pdf=True))
            except ValueError as exc:
                QMessageBox.warning(self, "未重命名", str(exc))
                return
        if k in ("copy", "move"):
            dest = QFileDialog.getExistingDirectory(
                self, "复制到" if k == "copy" else "移动到", str(paths[0].parent)
            )
            if not dest:
                return
            target = Path(dest)
        self.batch(k, paths, target)

    def paste(self):
        if self.mode != "local" or not self.folder:
            return
        data = QGuiApplication.clipboard().mimeData()
        paths = (
            [
                Path(u.toLocalFile())
                for u in data.urls()
                if u.isLocalFile() and u.toLocalFile().lower().endswith(".pdf")
            ]
            if data
            else []
        )
        if not paths:
            self.win.toast_message("剪贴板里没有可粘贴的 PDF 文件")
            return
        self.batch("copy", paths, self.folder)

    def batch(self, operation, paths, destination=None):
        active = {Path(v.doc.path): v for v in self.views() if v.doc.path}
        done = []
        errors = []
        self.stop_watching()
        for path in paths:
            try:
                view = active.get(path)
                if operation in ("copy", "duplicate"):
                    new = copy_path(path, destination or path.parent)
                elif operation in ("rename", "move", "trash"):
                    if operation == "trash":
                        if view:
                            raise ValueError("请先关闭文档。")
                        trash(path)
                        new = None
                    else:
                        new = destination if operation == "rename" else destination / path.name
                        if new in active and active[new] is not view:
                            raise ValueError("目标路径已在另一个标签页打开。")
                        move_path(path, new, view.doc if view else None)
                    update_paths(self.prefs, path, new)
                    self.win.closed_tabs = [
                        str(new) if p == str(path) else p
                        for p in self.win.closed_tabs
                        if new or p != str(path)
                    ]
                    if view:
                        self.win.state_changed(view, refresh_panel=False)
                else:
                    raise ValueError("未知文件操作")
                done.append(new)
            except (OSError, ValueError) as exc:
                errors.append(f"{path.name}  ·  {exc}")
        self.refresh()
        if done:
            if any(r.path in done for r in self.filtered):
                self.select_paths(done)
            msg = {
                "rename": "已重命名",
                "trash": "已移入回收站",
                "copy": "已复制",
                "duplicate": "已创建副本",
                "move": "已移动",
            }[operation]
            self.win.toast_message(f"{msg}  ·  {len(done)} 份")
        if errors:
            QMessageBox.warning(
                self, "部分操作未完成", f"未完成 {len(errors)} 项\n\n" + "\n".join(errors[:6])
            )
        return done

"""Search local PDF pages on demand in short, single-threaded Qt batches."""

import os
from dataclasses import dataclass
from pathlib import Path
from time import monotonic

import pymupdf as fitz
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from style import icon


@dataclass
class Progress:
    files: int = 0
    pages: int = 0
    matches: int = 0
    encrypted: int = 0
    unreadable: int = 0
    links: int = 0

    def summary(self):
        parts = [f"已检查 {self.files} 份 PDF，共 {self.pages} 页", f"匹配 {self.matches} 页"]
        if self.encrypted:
            parts.append(f"跳过加密文件 {self.encrypted} 份")
        if self.unreadable:
            parts.append(f"无法读取 {self.unreadable} 项")
        if self.links:
            parts.append(f"跳过链接 {self.links} 项")
        return "  ·  ".join(parts)


def _linked(path):
    return path.is_symlink() or path.is_junction()


def _crosses_link(path):
    return any(_linked(p) for p in reversed(path.parents)) or _linked(path)


def _candidates(source, recursive, progress):
    """Yield even for ignored entries so large, sparse folders remain cancellable."""
    if isinstance(source, list):
        for path in dict.fromkeys(source):
            if _crosses_link(path):
                progress.links += 1
                yield None
            else:
                yield path
        return

    pending = [source]
    while pending:
        folder = pending.pop()
        if _crosses_link(folder):
            progress.links += 1
            yield None
            continue
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    candidate = None
                    try:
                        if _linked(entry):
                            progress.links += 1
                        elif recursive and entry.is_dir(follow_symlinks=False):
                            pending.append(Path(entry.path))
                        elif entry.name.lower().endswith(".pdf") and entry.is_file(follow_symlinks=False):
                            candidate = Path(entry.path)
                    except OSError:
                        progress.unreadable += 1
                    yield candidate
        except OSError:
            progress.unreadable += 1
        yield None


def _excerpt(page, term):
    # Use the reader's search rules, including dehyphenation and case handling.
    text = page.get_textpage(flags=fitz.TEXTFLAGS_SEARCH)
    hits = page.search_for(term, textpage=text)
    if not hits:
        return None
    context = text.extractTextbox(hits[0] + (-105, -1, 170, 1))
    return " ".join(context.split())[:160] or term


def scan(source, recursive, term, progress):
    """Return one result per matching page. Closing this iterator releases the PDF."""
    for path in _candidates(source, recursive, progress):
        if path is not None and path.suffix.lower() == ".pdf":
            progress.files += 1
            try:
                with fitz.open(path, filetype="pdf") as pdf:
                    if pdf.needs_pass or pdf.metadata.get("encryption"):
                        progress.encrypted += 1
                    elif not pdf.is_pdf or not len(pdf):
                        progress.unreadable += 1
                    else:
                        for index, page in enumerate(pdf):
                            excerpt = _excerpt(page, term)
                            progress.pages += 1
                            if excerpt:
                                progress.matches += 1
                            yield (path, index, excerpt) if excerpt else None
            except Exception:
                # One malformed or unavailable document must not stop the batch.
                progress.unreadable += 1
        yield None


class SearchDialog(QDialog):
    def __init__(self, parent, source):
        super().__init__(parent)
        self.setWindowTitle("多文件正文搜索")
        self.setStyleSheet("QPushButton, QLineEdit {min-height:22px;}")
        screen = self.screen().availableGeometry()
        self.resize(min(860, screen.width() - 40), min(590, screen.height() - 80))
        self.source = source
        self.hit = None
        self.steps = None
        self.timer = QTimer(self, interval=15)
        self.timer.timeout.connect(self.advance)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 18, 20, 16)
        outer.setSpacing(12)
        scope = QHBoxLayout()
        outer.addLayout(scope)
        selected = isinstance(source, list)
        title = f"已选 {len(source)} 个文件" if selected else str(source)
        label = QLabel()
        label.setTextFormat(Qt.PlainText)
        label.setText(title)
        label.setToolTip("\n".join(map(str, source[:10])) if selected else title)
        label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        scope.addWidget(label, 1)
        self.recursive = QCheckBox("包含子文件夹")
        self.recursive.setVisible(not selected)
        scope.addWidget(self.recursive)

        row = QHBoxLayout()
        outer.addLayout(row)
        self.query = QLineEdit()
        self.query.setPlaceholderText("输入要在 PDF 正文中查找的文字")
        self.query.setClearButtonEnabled(True)
        self.query.setMaxLength(256)
        self.query.setFocus()
        row.addWidget(self.query, 1)
        self.run = QPushButton(icon("Search", "white"), "搜索")
        self.run.setProperty("primary", True)
        self.run.setAutoDefault(False)
        self.run.setEnabled(False)
        self.run.clicked.connect(self.toggle)
        self.query.textChanged.connect(lambda text: self.run.setEnabled(bool(text.strip())))
        self.query.returnPressed.connect(self.run.click)
        row.addWidget(self.run)

        self.status = QLabel("仅查找文件中已有的文字层。纯图片扫描件需先识别文字。")
        self.status.setWordWrap(True)
        self.status.setStyleSheet("color:#59697c")
        outer.addWidget(self.status)
        self.stack = QStackedWidget()
        outer.addWidget(self.stack, 1)
        self.empty = QLabel("输入关键词开始搜索")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setStyleSheet("background:white;color:#68798c;border-radius:9px;")
        self.stack.addWidget(self.empty)
        self.results = QTreeWidget()
        self.results.setHeaderLabels(["文件", "页码", "命中片段"])
        self.results.setRootIsDecorated(False)
        self.results.setUniformRowHeights(True)
        self.results.setColumnWidth(0, 230)
        self.results.setColumnWidth(1, 75)
        self.results.setStyleSheet(
            "QHeaderView::section{background:#eef1f5;border:0;padding:7px;}"
            "QTreeWidget::item{min-height:30px;border-radius:0;padding:5px;}"
        )
        self.results.itemActivated.connect(self.choose)
        self.stack.addWidget(self.results)

        bottom = QHBoxLayout()
        outer.addLayout(bottom)
        hint = QLabel("每个匹配页显示一条结果，双击即可定位。")
        hint.setStyleSheet("color:#68798c")
        bottom.addWidget(hint, 1)
        close = QPushButton("关闭")
        close.setAutoDefault(False)
        close.clicked.connect(self.reject)
        bottom.addWidget(close)
        self.open_button = QPushButton(icon("ArrowUpRight"), "打开所在页")
        self.open_button.setAutoDefault(False)
        self.open_button.setEnabled(False)
        self.open_button.clicked.connect(lambda: self.choose(self.results.currentItem()))
        bottom.addWidget(self.open_button)

    def toggle(self):
        if self.steps is not None:
            self.stop("已停止")
            return
        self.term = self.query.text().strip()
        self.results.clear()
        self.open_button.setEnabled(False)
        self.stack.setCurrentWidget(self.empty)
        self.empty.setText("正在搜索…")
        self.progress = Progress()
        self.status.setText(self.progress.summary())
        self.steps = scan(self.source, self.recursive.isChecked(), self.term, self.progress)
        self.run.setText("停止")
        self.run.setIcon(icon("Square", "white"))
        self.query.setEnabled(False)
        self.recursive.setEnabled(False)
        self.timer.start()

    def advance(self):
        deadline = monotonic() + 0.009
        while self.steps is not None and monotonic() < deadline:
            try:
                hit = next(self.steps)
            except StopIteration:
                self.stop("已完成")
                return
            if hit:
                path, index, snippet = hit
                name = path.name if isinstance(self.source, list) else str(path.relative_to(self.source))
                item = QTreeWidgetItem([name, str(index + 1), snippet])
                item.setToolTip(0, str(path))
                item.setData(0, Qt.UserRole, (str(path), index, self.term))
                self.results.addTopLevelItem(item)
                if self.results.topLevelItemCount() == 1:
                    self.stack.setCurrentWidget(self.results)
                    self.results.setCurrentItem(item)
                    self.open_button.setEnabled(True)
        self.status.setText(self.progress.summary())

    def stop(self, state):
        self.timer.stop()
        self.steps.close()
        self.steps = None
        self.run.setText("搜索")
        self.run.setIcon(icon("Search", "white"))
        self.query.setEnabled(True)
        self.recursive.setEnabled(True)
        self.status.setText(f"{state}  ·  {self.progress.summary()}")
        self.empty.setText("搜索已停止" if state == "已停止" else "未找到匹配的正文")

    def choose(self, item):
        if item is not None:
            self.hit = item.data(0, Qt.UserRole)
            self.accept()

    def done(self, result):
        if self.steps is not None:
            self.stop("已停止")
        super().done(result)


def search_files(parent, source, open_hit):
    """Search a directory or a list of paths, then let the reader open one result."""
    dialog = SearchDialog(parent, source)
    try:
        if dialog.exec() == QDialog.Accepted and dialog.hit:
            open_hit(*dialog.hit)
    finally:
        dialog.deleteLater()

"""The tool library and pen property controls."""

from PySide6.QtCore import Qt, QSettings
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QFrame,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QDialog,
    QPushButton,
    QGridLayout,
    QColorDialog,
    QCheckBox,
    QFormLayout,
    QDoubleSpinBox,
    QSpinBox,
    QPlainTextEdit,
    QDialogButtonBox,
    QScrollArea,
    QScroller,
    QLineEdit,
)
from style import icon, ORANGE
from gestures import rgb

PENS = {
    "select": ("MousePointer2", "选择文字或批注", "#314457", 1, 1),
    "lasso": ("Lasso", "套索选择笔迹", "#235db4", 1, 1),
    "pan": ("Hand", "手形浏览", "#314457", 1, 1),
    "ink": ("PenLine", "钢笔", "#235db4", 1.8, 1),
    "marker": ("Highlighter", "自由荧光笔", "#ffd125", 13, 0.38),
    "eraser": ("Eraser", "橡皮擦", "#465467", 13, 1),
    "highlight": ("Baseline", "文本高亮", "#ffda30", 1, 0.65),
    "underline": ("Underline", "下划线", "#d34725", 1, 1),
    "strikeout": ("Strikethrough", "删除线", "#cf3929", 1, 1),
    "rect": ("Square", "矩形", "#cf3929", 1.8, 1),
    "ellipse": ("Circle", "椭圆", "#cf3929", 1.8, 1),
    "polygon": ("Triangle", "三角形", "#cf3929", 1.8, 1),
    "line": ("Minus", "直线", "#cf3929", 1.8, 1),
    "arrow": ("ArrowUpRight", "箭头", "#cf3929", 1.8, 1),
    "measure": ("Ruler", "直线测量", "#235db4", 1.5, 1),
    "note": ("StickyNote", "便签", "#f6b722", 1, 1),
    "text": ("Type", "文字批注", "#2058ac", 13, 1),
    "stamp": ("Stamp", "图章", "#d93c23", 1, 1),
    "snapshot": ("Camera", "截取页面区域", "#345a98", 1, 1),
    "edit_text": ("FilePenLine", "编辑原文", "#344257", 1, 1),
    "insert_text": ("TextCursorInput", "添加正文", "#344257", 1, 1),
    "edit_image": ("ImagePlus", "插入或替换图片", "#344257", 1, 1),
    "redact": ("EyeOff", "永久遮盖", "#344257", 1, 1),
    "edit_form": ("SquareCheck", "填写或创建表单", "#344257", 1, 1),
    "sign": ("Signature", "添加签名", "#344257", 1, 1),
    "add_link": ("Link", "添加链接", "#344257", 1, 1),
}
HINTS = {
    "lasso": "圈住多笔手写，拖动整组。右键可复制或粘贴，Delete 删除。",
    "measure": "拖出测量线，可按已知长度校准图纸比例",
    "select": "拖选文字可复制和标记，双击批注可修改，点按链接可跳转",
    "edit_text": "点文字移动光标，拖选可替换。Enter 应用，Esc 取消。扫描件请框选。",
    "insert_text": "点按或框选位置，添加可搜索的正文",
    "edit_image": "点按图片进行替换或删除，框选空白区域可插入新图片",
    "redact": "框选要永久移除的图文，确认后应用遮盖",
    "edit_form": "点按已有表单填写，框选空白区域创建新字段",
    "sign": "框选签名位置，可手写、输入或导入图片",
    "add_link": "框选链接区域",
    "snapshot": "框选要复制到剪贴板的区域",
    "note": "点击页面添加便签",
    "stamp": "点按或框选位置添加图章",
    "text": "点击页面或拖出文本框",
    "highlight": "拖动选择需要高亮的文字",
    "underline": "拖动选择文字添加下划线",
    "strikeout": "拖动选择文字添加删除线",
}
LIBRARY = [
    (
        "页面整理",
        [
            ("manage", "LayoutGrid", "管理页面"),
            ("merge", "Combine", "合并 PDF"),
            ("insert", "FilePlus", "插入文件"),
            ("blank", "Plus", "插入空白页"),
            ("paper", "NotebookText", "插入模板纸张"),
            ("extract", "Files", "提取页面"),
            ("split", "Split", "拆分 PDF"),
            ("crop", "Crop", "裁剪页面"),
            ("rotate", "RotateCw", "顺时针旋转"),
            ("numbers", "FileDigit", "添加页码"),
            ("watermark", "Blend", "添加水印"),
        ],
    ),
    (
        "编辑与签署",
        [
            (k, *PENS[k][:2])
            for k in ("edit_text", "insert_text", "edit_image", "edit_form", "sign", "add_link", "redact")
        ]
        + [("ocr", "ScanText", "识别文字 OCR"), ("metadata", "Info", "文档属性")],
    ),
    (
        "导出与保护",
        [
            ("docx", "FileText", "转为 Word"),
            ("xlsx", "FileSpreadsheet", "表格转 Excel"),
            ("pptx", "GalleryVertical", "转为 PPT 图片页"),
            ("images", "Images", "导出图片"),
            ("textout", "TextQuote", "导出文本"),
            ("compress", "FileArchive", "压缩 PDF"),
            ("encrypt", "LockKeyhole", "密码保护"),
            ("flatten", "Layers2", "固定批注副本"),
            ("print", "Printer", "打印"),
            ("as", "SaveAll", "另存为"),
        ],
    ),
    (
        "阅读与批注",
        [
            ("thumb", "Layers", "缩略图"),
            ("outline", "Bookmark", "目录与书签"),
            ("notes", "MessageSquare", "批注笔记"),
            ("search", "Search", "全文查找"),
            ("snapshot", "Camera", "截取区域"),
            ("night", "Moon", "反色阅读"),
            ("spread", "Columns2", "单页 / 双页"),
            ("reference", "SquareSplitHorizontal", "分屏对照"),
            ("fullscreen", "Maximize", "专注阅读"),
            ("measure", "Ruler", "直线测量"),
            ("compare", "FileSearch", "比较文件"),
        ],
    ),
    (
        "书写与标记",
        [("adjust", "SlidersHorizontal", "快速调笔"), ("finger", "Pointer", "切换手指书写")]
        + [
            (k, *PENS[k][:2])
            for k in (
                "ink",
                "marker",
                "eraser",
                "lasso",
                "highlight",
                "underline",
                "strikeout",
                "text",
                "note",
                "stamp",
                "rect",
                "ellipse",
                "line",
                "arrow",
                "polygon",
                "select",
                "pan",
            )
        ],
    ),
    (
        "文件管理",
        [
            ("files", "LibraryBig", "文件管理"),
            ("folder", "FolderOpen", "打开文件夹"),
            ("search_files", "FileSearch", "跨文件查正文"),
            ("notebook", "NotebookPen", "新建笔记本"),
        ],
    ),
]


def heading(text, size=14):
    label = QLabel(text)
    label.setStyleSheet(f"color:#1e2c3a; font-size:{size}px; font-weight:600;")
    return label


def line():
    w = QFrame()
    w.setFixedWidth(1)
    w.setStyleSheet("background:#e1e5eb; margin:9px 0;")
    return w


def setting(name, default):
    return QSettings().value(name, default, type=type(default))


def pen_values(name):
    sym, label, color, width, opacity = PENS[name]
    return (
        setting(name + "/color", color),
        setting(name + "/width", float(width)),
        setting(name + "/opacity", float(opacity)),
    )


def palette_button(value):
    btn = QPushButton()
    btn.color = value
    btn.setAccessibleName("自定义颜色")

    def update():
        btn.setText(btn.color.upper())
        text = "#172133" if QColor(btn.color).lightness() > 152 else "white"
        btn.setStyleSheet(f"background:{btn.color}; color:{text}; border:1px solid #b7bfca;")

    def pick():
        new = QColorDialog.getColor(QColor(btn.color), btn, "选择颜色")
        if new.isValid():
            btn.color = new.name()
            update()

    btn.clicked.connect(pick)
    btn.refresh = update
    update()
    return btn


def width_input(value):
    w = QDoubleSpinBox()
    w.setRange(0.2, 120.0)
    w.setDecimals(1)
    w.setSingleStep(0.5)
    w.setSuffix(" pt")
    w.setValue(value)
    return w


def opacity_input(value):
    w = QSpinBox()
    w.setRange(5, 100)
    w.setSuffix("%")
    w.setValue(round(value * 100))
    return w


def buttons(dlg, layout):
    box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    box.button(QDialogButtonBox.Ok).setText("确定")
    box.button(QDialogButtonBox.Cancel).setText("取消")
    box.accepted.connect(dlg.accept)
    box.rejected.connect(dlg.reject)
    layout.addWidget(box)


def pen_settings(parent, view):
    name = view.tool_name
    color, width, opacity = view.color, view.pen_width, view.opacity
    dlg = QDialog(parent)
    dlg.setWindowTitle(PENS[name][1] + "设置")
    layout = QVBoxLayout(dlg)
    layout.setContentsMargins(22, 20, 22, 18)
    layout.setSpacing(16)
    colors = QHBoxLayout()
    selected = palette_button(color)
    if name != "eraser":
        for value in ["#172334", "#235db4", "#d73e32", "#188660", "#854bc2", "#f99813", "#ffda30"]:
            b = QPushButton()
            b.setFixedSize(37, 37)
            b.setAccessibleName(value)
            b.setStyleSheet(
                f"QPushButton{{background:{value};border:4px solid #f8f9fb;border-radius:18px;}} QPushButton:hover{{border-width:1px;}}"
            )

            def use(_=None, c=value):
                selected.color = c
                selected.refresh()

            b.clicked.connect(use)
            colors.addWidget(b)
        layout.addLayout(colors)
    form = QFormLayout()
    layout.addLayout(form)
    width_box = width_input(width)
    opacity_box = opacity_input(opacity)
    if name != "eraser":
        form.addRow("自定义颜色", selected)
    if name not in ("note", "stamp", "underline", "highlight", "strikeout"):
        form.addRow("字号" if name == "text" else "粗细", width_box)
    if name != "eraser":
        form.addRow("不透明度", opacity_box)
    option = None
    if name in ("ink", "eraser"):
        option = "pressure" if name == "ink" else "partial_erase"
        cb = QCheckBox("根据触控笔压力调整粗细" if name == "ink" else "局部擦除手写笔迹（关闭后整笔擦除）")
        cb.setChecked(setting(option, True))
        layout.addWidget(cb)
    buttons(dlg, layout)
    if dlg.exec():
        opts = QSettings()
        for k, v in [
            ("color", selected.color),
            ("width", width_box.value()),
            ("opacity", opacity_box.value() / 100),
        ]:
            opts.setValue(name + "/" + k, v)
        if option:
            opts.setValue(option, cb.isChecked())
        return True
    return False


def properties(parent, view, i, xref):
    page = view.doc.pdf[i]
    a = page.load_annot(xref)
    if not a:
        return
    dlg = QDialog(parent)
    dlg.setWindowTitle("批注属性")
    dlg.setMinimumWidth(350)
    layout = QVBoxLayout(dlg)
    layout.setContentsMargins(20, 18, 20, 18)
    text = QPlainTextEdit()
    text.setPlainText(a.info.get("content", ""))
    text.setPlaceholderText("写下批注内容…")
    text.setFixedHeight(100)
    layout.addWidget(text)
    form = QFormLayout()
    layout.addLayout(form)
    stroke = a.colors.get("stroke") or []
    oldcolor = QColor.fromRgbF(*stroke[:3]).name() if len(stroke) == 3 else "#235db4"
    color = palette_button(oldcolor)
    form.addRow("颜色", color)
    width = None
    if a.type[1] in ("Ink", "Square", "Circle", "Line", "Polygon", "PolyLine"):
        width = width_input(a.border.get("width", 1))
        form.addRow("粗细", width)
    opacity = opacity_input(a.opacity if a.opacity > 0 else 1)
    form.addRow("不透明度", opacity)
    buttons(dlg, layout)
    if dlg.exec():
        view.doc.edit_annot(
            i,
            xref,
            color=rgb(color.color) if color.color != oldcolor else None,
            width=width.value() if width else None,
            opacity=opacity.value() / 100,
            text=text.toPlainText(),
        )
        view.cancel_selection()
        view.changed_page(i)


def file_info(parent, view):
    doc = view.doc
    dlg = QDialog(parent)
    dlg.setWindowTitle("文档属性")
    dlg.resize(490, 360)
    layout = QVBoxLayout(dlg)
    layout.setContentsMargins(24, 24, 24, 20)
    name = QLabel(doc.path or "未保存的文档")
    name.setTextFormat(Qt.PlainText)
    name.setWordWrap(True)
    name.setTextInteractionFlags(Qt.TextSelectableByMouse)
    layout.addWidget(name)
    meta = doc.pdf.metadata
    r = doc.pdf[view.current].rect
    layout.addWidget(
        QLabel(
            f"{len(doc.pdf)} 页    ·    {r.width * 25.4 / 72:.1f} × {r.height * 25.4 / 72:.1f} mm    ·    {meta.get('format', 'PDF')}"
        )
    )
    form = QFormLayout()
    fields = {}
    for key, title in [("title", "标题"), ("author", "作者"), ("subject", "主题"), ("keywords", "关键词")]:
        fields[key] = QLineEdit(meta.get(key) or "")
        form.addRow(title, fields[key])
    layout.addLayout(form)
    buttons(dlg, layout)
    if dlg.exec():
        new = {k: v.text() for k, v in fields.items()}
        if any(new[k] != (meta.get(k) or "") for k in new):
            with doc.change("修改属性"):
                doc.pdf.set_metadata({**meta, **new})
            view.changed.emit()


TOOL_TERMS = {
    "adjust": "颜色 换色 调色 粗细 笔宽 笔粗 笔色 钢笔设置 橡皮设置",
    "finger": "手指翻页 手指写字 触控书写 触摸书写",
    "ink": "手写 写字 笔迹",
    "marker": "划重点 自由高亮",
    "eraser": "擦除 局部擦 整笔擦",
    "thumb": "缩略图 预览页",
    "notes": "查看批注 整理批注 导出笔记 导出批注",
    "search": "搜索 检索 找字",
    "ocr": "扫描件 文字识别",
    "night": "夜间 深色模式",
    "edit_text": "修改原文 修改文字 编辑文字 修改PDF文字 编辑PDF文字 替换文字 改字",
    "reference": "参考窗 固定 并排阅读 双窗口 对比 联动滚动",
}


class Library(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("全部工具")
        self.setMinimumWidth(650)
        self.choice = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 16, 22, 20)
        self.search = QLineEdit()
        self.search.setPlaceholderText("查找工具，试试「粗细」「手写」「改字」")
        self.search.setClearButtonEnabled(True)
        layout.addWidget(self.search)
        area = QScrollArea()
        self.scroll = area.verticalScrollBar()
        QScroller.grabGesture(area.viewport(), QScroller.TouchGesture)
        area.setFrameShape(QFrame.NoFrame)
        area.setWidgetResizable(True)
        body = QWidget()
        area.setWidget(body)
        layout.addWidget(area)
        contents = QVBoxLayout(body)
        contents.setContentsMargins(0, 4, 6, 0)
        self.empty = QLabel("没有匹配的工具，请换个关键词或清空搜索。")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setMargin(22)
        self.empty.hide()
        contents.addWidget(self.empty)
        self.groups = []
        for label, tools in LIBRARY:
            header = heading(label)
            contents.addWidget(header)
            grid = QGridLayout()
            items = []
            for i, (name, sym, title) in enumerate(tools):
                b = QPushButton(icon(sym, ORANGE), title)
                b.setObjectName(name)
                b.setStyleSheet("text-align:left; padding:9px;")
                b.setAutoDefault(False)
                b.clicked.connect(lambda _, k=name: self.choose(k))
                grid.addWidget(b, i // 4, i % 4)
                items.append(b)
            contents.addLayout(grid)
            self.groups.append((header, items))
        contents.addStretch()
        self.resize(716, min(730, self.screen().availableGeometry().height() - 68))
        self.search.textChanged.connect(self.filter)
        self.search.returnPressed.connect(self.first_match)

    def first_match(self):
        for _, items in self.groups:
            for b in items:
                if b.isVisible():
                    b.click()
                    return

    def choose(self, key):
        self.choice = key
        self.accept()

    def filter(self, text):
        self.scroll.setValue(0)
        query = text.lower().replace(" ", "")
        found = False
        for h, items in self.groups:
            for item in items:
                title = item.text().replace(" ", "").lower()
                aliases = TOOL_TERMS.get(item.objectName(), "").lower()
                item.setVisible(query in title or query in aliases)
            visible = any(not b.isHidden() for b in items)
            h.setVisible(visible)
            found |= visible
        self.empty.setVisible(not found)

"""A writable in-memory practice document opened only on explicit request."""

from style import BRAND


def example_document():
    from document import Document

    doc = Document()
    navy = (0.12, 0.18, 0.25)
    gray = (0.35, 0.41, 0.49)
    orange = (0.83, 0.27, 0.13)
    blue = (0.12, 0.34, 0.71)

    def label(x, y, s, n=12, c=navy, font="china-s"):
        p.insert_text((x, y), s, fontname=font, fontsize=n, color=c)

    def rule(y):
        p.draw_line((44, y), (551, y), color=(0.84, 0.87, 0.9), width=0.7)

    def header(num, sub):
        label(44, 40, BRAND, 13, orange)
        label(419, 40, sub.replace("     /     ", " / "), 10, gray)
        rule(56)
        rule(785)
        label(44, 807, "试写文档", 10, gray)
        label(506, 807, f"{num:02d}     /     02", 9, gray, "helv")

    p = doc.pdf[0]
    header(1, "阅读与批注     /     入门示例")
    label(44, 112, "在页面上留下你的想法", 27)
    label(44, 146, "用笔圈出图中的最高点，抬笔后用手指滑动页面。", 14, gray)
    label(44, 171, "用鼠标也能试写。选中画笔后，再点一次可以调整颜色和粗细。", 12, gray)
    p.draw_rect((44, 204, 551, 427), fill=(0.96, 0.97, 0.985), color=None)
    label(65, 234, "图 1    两组样本的变化趋势", 13)
    label(453, 234, "模拟数据", 10, gray)
    for y in [270, 307, 344, 381]:
        p.draw_line((85, y), (515, y), color=(0.85, 0.88, 0.91), width=0.6)
    for series, c in [([364, 332, 344, 296, 268, 311], blue), ([375, 366, 355, 348, 327, 338], orange)]:
        pts = [(89 + 84 * i, y) for i, y in enumerate(series)]
        p.draw_polyline(pts, color=c, width=1.8)
        for xy in pts:
            p.draw_circle(xy, 3, color=c, fill=c)
    for i in range(6):
        label(83 + i * 84, 400, f"0{i + 1}", 10, gray, "helv")
    label(44, 472, "试写区", 17)
    label(44, 502, "写下一句话，选择箭头或矩形做标记。使用橡皮擦可以局部修改笔迹。", 12, gray)
    for i in range(7):
        y = 547 + 32 * i
        p.draw_line((44, y), (551, y), color=(0.83, 0.86, 0.9), width=0.6, dashes="[ 2 3 ] 0")
    p = doc.pdf.new_page(width=595, height=842)
    header(2, "实用操作     /     入门示例")
    label(44, 111, "从阅读到整理", 27)
    for j, (title, s) in enumerate(
        [
            ("选字与改字", "用手指双击这句话，或按 V 拖选。点悬浮菜单的改字按钮编辑原文。"),
            ("分屏对照", "选字后点图钉固定这段原文，再切换标签，边看资料边写笔记。"),
            ("固定常用笔", "展开笔盘后点图钉，常用笔和橡皮就留在手边。长按常用笔可调整。"),
            ("找回笔记", "打开左侧批注列表，按页码、类型或颜色筛选，导出含手写的网页。"),
            ("保存文件", "按 Ctrl + S 保存一份自己的练习文件，重新打开后还可以继续批注。"),
        ]
    ):
        y = 188 + 112 * j
        label(44, y, f"0{j + 1}", 14, orange, "hebo")
        label(87, y, title, 17)
        label(87, y + 32, s, 12, gray)
        rule(y + 63)
    label(44, 746, "快捷键   Ctrl+O 打开   Ctrl+F 查找   Ctrl+Z 撤销   F11 专注阅读", 10, gray)
    doc.pdf.set_toc([[1, "阅读与批注", 1], [1, "从阅读到整理", 2]])
    return doc

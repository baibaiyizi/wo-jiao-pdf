<p align="center">
  <a href="https://github.com/baibaiyizi/wo-jiao-pdf/releases/latest"><img src="docs/press/cover.png" alt="我叫PDF，Windows 触屏设备上的 PDF 阅读与批注工具。用笔写字，用手翻页。" width="100%"></a>
</p>

<p align="center">
  <a href="https://github.com/baibaiyizi/wo-jiao-pdf/releases/download/v1.4.1/wo-jiao-pdf-1.4.1-windows-x64.zip"><strong>下载 Windows x64 版</strong></a>　·　
  <a href="docs/guide.md">使用指南</a>　·　
  <a href="https://github.com/baibaiyizi/wo-jiao-pdf/releases/latest">版本与校验值</a>　·　
  <a href="https://github.com/baibaiyizi/wo-jiao-pdf/issues">反馈问题</a>
</p>

# 我叫PDF

一款为 **Windows 触屏电脑和平板** 设计的开源 PDF 阅读器。触控笔写字，手指翻页，双指缩放。没有触控笔也可以用鼠标，或打开手指书写。阅读、批注和中英文文字识别在本机完成，无需注册。

## 第一次打开

1. 下载 [Windows x64 压缩包](https://github.com/baibaiyizi/wo-jiao-pdf/releases/download/v1.4.1/wo-jiao-pdf-1.4.1-windows-x64.zip)，完整解压后运行 `我叫PDF.exe`。请保留旁边的 `_internal` 目录。
2. 在左下角设置里打开「入门示例」。用笔圈出折线图最高点，再用手指翻页。
3. 点页面边缘的小圆钮换笔，点双滑杆调颜色和粗细。喜欢竖向工具栏，可以把笔盘固定到一侧，上下滑动找工具。

当前发行包未做 Windows 发行者签名。请从本项目 Releases 获取程序，并对照同页的 `SHA256SUMS.txt` 校验文件。重要文档建议先按 Ctrl+Shift+S 另存副本。

## 边读边写

**把常用的笔留在手边。** 钢笔、荧光笔和橡皮擦分别记住粗细。橡皮擦支持局部擦除和整笔擦除。写完按 Ctrl+S，手写内容以 PDF 墨迹批注保存。

![在入门示例的折线图上圈出最高点，右侧展开快捷笔盘](docs/press/reading.png)

**让图表留在眼前。** 按 Ctrl+\ 固定当前页，主窗口继续读正文。两边分别翻页和缩放，也可以切换到另一份文档做对照。阅读结束后，按颜色、页码或类型筛选批注，导出离线网页或 Markdown。

![分屏对照，左侧阅读正文，右侧保留上一页的图表](docs/press/split.png)

## 还有哪些工具

| 想做的事 | 操作 |
| --- | --- |
| 搜索扫描件 | 按 Ctrl+K，搜索「OCR」，识别中文或英文，再按 Ctrl+F 查找 |
| 修改几个字 | 按 Ctrl+E，点击允许编辑的横排原文，修改后按 Enter。后续段落不会自动重排 |
| 整理页面 | 合并、拆分、旋转、裁剪、添加页码和水印 |
| 复习笔记 | 从左侧打开「批注笔记」，筛选后导出。手写字形暂不支持全文检索 |
| 找回修改 | 默认每 30 秒检查本地恢复草稿。加密或权限受限的文件会跳过，请及时手动保存 |

压感、笔尾擦除和防掌触表现依设备和驱动而异。Office 转入需要本机安装相应的 Microsoft Office 桌面应用。更多限制与快捷键见[使用指南](docs/guide.md)。

## 从源码运行

开发环境为 Windows x64 和 Python 3.13。在仓库目录中运行以下 PowerShell 命令。

```powershell
py -3.13 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe main.py
```

[构建与验证](docs/guide.md#从源码运行和验证) · [应用及依赖源码](SOURCES.md) · [图片和介绍文案](docs/press.md)

## 许可与反馈

应用代码采用 [GNU AGPL 第 3 版](LICENSE)（AGPL-3.0-only）。使用 PyMuPDF、Qt、PySide6 等组件，详见[第三方声明](NOTICE.md)。

欢迎在 [Issues](https://github.com/baibaiyizi/wo-jiao-pdf/issues) 描述使用中遇到的问题。请提供软件版本、设备、操作步骤和期望结果。提交截图或样本文档前，请移除个人信息。

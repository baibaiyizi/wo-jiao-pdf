# 我叫PDF · 第三方组件说明

我叫PDF 的应用代码采用 [GNU Affero General Public License 第 3 版](LICENSE)（AGPL-3.0-only）。程序按现状提供，不附带担保。完整应用源码、依赖源码和构建方法见 [SOURCES.md](SOURCES.md)。第三方代码、数据和图标保留原作者的版权及各自的许可条款。

程序目录下的 `licenses/versions.txt` 记录构建时的 Python 及相关依赖版本。对应的许可文本保存在 `licenses` 下，包含部分间接依赖和构建工具的说明。

## 阅读、批注和界面

- **PyMuPDF / MuPDF** 负责 PDF 渲染、文字提取、编辑和 OCR 接口。本次分发采用 [Artifex 提供的开源许可](https://artifex.com/licensing) AGPL-3.0。对应许可文本随 Windows 包提供。
- **pypdf** 用于局部改字时解析 PDF 内容，许可和版权声明见 `licenses/pypdf`。
- **Qt、PySide6 Essentials 和 Shiboken6** 提供 Windows 界面、触控、打印和中文翻译。两款 Python 软件包的元数据列出 LGPL 3.0、GPL 2.0 或 GPL 3.0 选项。相关文本取自 [Qt 6.12.1 官方仓库](https://github.com/qt/qtbase/tree/v6.12.1/LICENSES)，保存在 `licenses/qt`。各模块详情见 [Qt for Python 授权说明](https://doc.qt.io/qtforpython-6/licenses.html)。
- **工具图标** 取自 [Lucide](https://lucide.dev/license)（ISC），其中部分源自 Cole Bemis 的 [Feather](https://github.com/feathericons/feather/blob/main/LICENSE)（MIT）。署名及许可见 `licenses/LICENSE-Lucide` 和 `licenses/feather/LICENSE`。

本版按 LGPL-3.0 使用 Qt、PySide6 和 Shiboken6，动态加载未经本项目修改的库。使用者可自行替换为接口兼容的修改版，也可为调试这些修改进行逆向工程。许可文本和库的对应源码下载地址随程序提供。详情见 [Qt 开源许可说明](https://www.qt.io/development/open-source-lgpl-obligations)。

## 离线文字识别

简体中文和英文识别使用 [Tesseract 官方 tessdata_fast 语言数据](https://github.com/tesseract-ocr/tessdata_fast/tree/87416418657359cb625c412a48b6e1d6d41c29bd)，采用 [Apache 2.0 许可证](https://github.com/tesseract-ocr/tessdata_fast/blob/87416418657359cb625c412a48b6e1d6d41c29bd/LICENSE)。程序通过 PyMuPDF 调用本地识别引擎，直接读取 `_internal/tessdata` 下的文件。许可文本另存于 `licenses/LICENSE-tessdata_fast`。

| 语言 | 文件名 | SHA-256 |
| --- | --- | --- |
| 简体中文 | `chi_sim.traineddata` | `a5fcb6f0db1e1d6d8522f39db4e848f05984669172e584e8d76b6b3141e1f730` |
| 英文 | `eng.traineddata` | `7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2` |

## 文件转换和运行环境

- 图片和数据处理使用 Pillow、NumPy 及相关依赖。构建环境中的 PyMuPDF 依赖还包括 NetworkX、psutil 和 PyYAML。
- Office 文件导出使用 python-docx、openpyxl、python-pptx、lxml、et-xmlfile、XlsxWriter 和 typing-extensions。将 Office 文件转入 PDF 时，pywin32 调用本机已安装的 Word、Excel 或 PowerPoint。我叫PDF 安装目录不包含 Microsoft Office。
- 程序使用 CPython，由 PyInstaller 和 pyinstaller-hooks-contrib 构建。相关文本见 `licenses/Python.txt`、`licenses/pyinstaller` 和 `licenses/pyinstaller-hooks-contrib`。

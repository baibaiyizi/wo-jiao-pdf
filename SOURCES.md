# 我叫PDF 1.4.1 的对应源码

[完整应用源码压缩包](https://github.com/baibaiyizi/wo-jiao-pdf/archive/refs/tags/v1.4.1.zip) · [浏览该版本](https://github.com/baibaiyizi/wo-jiao-pdf/tree/v1.4.1) · [使用与构建说明](https://github.com/baibaiyizi/wo-jiao-pdf/blob/v1.4.1/docs/guide.md#从源码运行和验证)

仓库包含应用代码、界面资源、测试、打包脚本、构建钩子与实际使用的中英文 OCR 语言数据。应用代码采用 [GNU AGPL 第 3 版](LICENSE)，第三方组件的许可及归属见 [NOTICE.md](NOTICE.md)。

## 对应的上游源码

以下为 Windows x64 发行包使用的上游版本，链接可直接免费下载。摘要采用 SHA-256。

| 项目 | 对应源码下载 | SHA-256 |
| --- | --- | --- |
| PyMuPDF | [2.3](https://files.pythonhosted.org/packages/55/d5/4e1626771ae35ac35e5b26672fbd1e599b7aac6d57697136bc0336bbd61d/pymupdf-2.3.tar.gz) | `607f9569ee023828625fe97fe3e2529a111a9e82841b33f3398acfa742cfca87` |
| MuPDF | [1.28.7](https://mupdf.com/downloads/archive/mupdf-1.28.7-source.tar.gz) | `4052527c5064dc15033f8c2d842665afd409be520c9f52945ef703e5dec9d3ea` |
| Qt | [6.12.1 完整源码](https://download.qt.io/archive/qt/6.12/6.12.1/single/qt-everywhere-src-6.12.1.tar.xz) | `cedb7a6dd4aec5d1c9d03df46028a523c9a274869528a6f3041667f47d14966f` |
| PySide6 与 Shiboken6 | [6.12.1 完整源码](https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.1-src/pyside-setup-everywhere-src-6.12.1.tar.xz) | `0aa1cc6fccad1a3d326c01a793597d2c7cc9c81a9da2c2dd37e5d0bab04f2300` |

Qt、PySide6 和 Shiboken6 以独立动态库加载。退出程序，在解压目录的副本中，使用自行构建的、与当前架构及接口兼容的库替换 `_internal/PySide6` 和 `_internal/shiboken6` 下的相应文件。也可在源码环境中安装自己的构建版本后运行 `main.py`。

## 构建环境

本版使用 [CPython 3.13.14](https://github.com/python/cpython/tree/v3.13.14) 和 [PyInstaller 6.22.3](https://pypi.org/project/pyinstaller/6.22.3/#files)。应用的直接依赖见 [requirements.txt](https://github.com/baibaiyizi/wo-jiao-pdf/blob/v1.4.1/requirements.txt)。Windows 包附有 `licenses/versions.txt` 及第三方许可。其他 Python 包可按清单中的项目名和版本号在 [PyPI](https://pypi.org/) 获取。

如上游链接失效，请在[项目问题页](https://github.com/baibaiyizi/wo-jiao-pdf/issues)注明版本与组件名，以便补充对应源码。

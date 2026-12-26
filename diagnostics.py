"""Small, local error history. Never store error messages, paths or document data."""

from datetime import datetime
from pathlib import Path
import platform
import traceback

from PySide6.QtCore import QSettings, Qt, qVersion
from PySide6.QtWidgets import QMessageBox
import pymupdf

from style import BRAND

VERSION = "1.4.1"
ERRORS = "diagnostics/events"


def record_error(operation, exc):
    frames = list(traceback.walk_tb(exc.__traceback__))
    where = " > ".join(f"{Path(f.f_code.co_filename).name}:{n}" for f, n in frames[-4:])
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    entry = f"{stamp}  {VERSION}  {operation}  {type(exc).__name__}  {where}"
    prefs = QSettings()
    entries = prefs.value(ERRORS, [], type=list)
    prefs.setValue(ERRORS, [entry, *entries[:19]])
    prefs.sync()


def show_diagnostics(parent):
    prefs = QSettings()
    entries = prefs.value(ERRORS, [], type=list)
    scale = parent.devicePixelRatioF()
    info = QMessageBox(parent)
    info.setTextFormat(Qt.PlainText)
    info.setWindowTitle("本机诊断")
    info.setText(
        f"{BRAND}  {VERSION}    Windows {platform.version()}    缩放 {scale:.0%}\n"
        f"Qt {qVersion()}    PyMuPDF {pymupdf.VersionBind}\n\n"
        f"本机已记录 {len(entries)} 条异常，最多保留 20 条。\n"
        "仅记录时间、版本、操作类别、错误类型和代码位置，不上传。"
    )
    if entries:
        info.setDetailedText("\n".join(entries))
        clear = info.addButton("清空记录", QMessageBox.DestructiveRole)
    info.setDefaultButton(info.addButton(QMessageBox.Close))
    info.exec()
    if entries and info.clickedButton() == clear:
        prefs.remove(ERRORS)
    info.deleteLater()

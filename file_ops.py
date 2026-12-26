"""Local PDF operations. Use Qt's no-overwrite moves and Windows' recycle bin."""

import os
from pathlib import Path

from PySide6.QtCore import QFile, QUrl
from PySide6.QtGui import QDesktopServices


def safe_name(text, *, pdf=False):
    text = text.strip()
    if (
        not text
        or text in (".", "..")
        or text.endswith(".")
        or os.path.isreserved(text)
        or any(char in text for char in '\\/:*?"<>|')
    ):
        raise ValueError("请输入有效的名称，不能包含路径、保留字符或末尾的点。")
    if pdf and not text.casefold().endswith(".pdf"):
        text += ".pdf"
    if pdf and text.lower() == ".pdf":
        raise ValueError("请填写文件名。")
    return text


def check_pdf(path):
    if path.suffix.lower() != ".pdf" or not path.is_file() or path.is_symlink():
        raise ValueError(f"只可操作普通 PDF 文件，请核对「{path.name}」。")


def copy_path(path, folder):
    check_pdf(path)
    target = folder / path.name
    if target.exists():
        n = 1
        while True:
            suffix = " - 副本" if n == 1 else f" - 副本 ({n})"
            target = folder / f"{path.stem}{suffix}{path.suffix}"
            if not target.exists():
                break
            n += 1
    f = QFile(str(path))
    if not f.copy(str(target)):
        raise OSError(f.errorString())
    return target


def move_path(path, target, doc=None):
    check_pdf(path)
    if str(path) == str(target):
        return
    if target.exists() and path != target:
        raise FileExistsError(f"目标中已存在同名文件「{target.name}」，请先重命名。")
    if doc is not None and (Path(doc.path) != path or doc.changed_on_disk()):
        raise OSError("文件已被外部程序更改。请先另存当前修改，再重新打开。")
    source = QFile(str(path))
    if not source.rename(str(target)):
        raise OSError(source.errorString())
    if doc is not None:
        doc.set_source(target)


def trash(path):
    check_pdf(path)
    source = QFile(str(path))
    if not source.moveToTrash():
        raise OSError(f"系统无法将文件移到回收站。{source.errorString()}")


def show_folder(path):
    folder = path if path.is_dir() else path.parent
    if not folder.is_dir() or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
        raise OSError("未能在资源管理器打开文件夹。")


def update_paths(settings, old, new):
    """Keep favorites and reading positions consistent with completed disk operations."""
    old = str(old)
    new = str(new) if new else None
    for key in ("recent", "favorites", "last_session"):
        paths = settings.value(key, [], type=list) or []
        if old in paths:
            mapped = [new if p == old else p for p in paths]
            settings.setValue(key, list(dict.fromkeys(p for p in mapped if p)))
    locations = settings.value("locations", {}) or {}
    if old in locations:
        pos = locations.pop(old)
        if new:
            locations[new] = pos
        settings.setValue("locations", locations)

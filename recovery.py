"""Per-document, per-Windows-user recovery copies. Call sync on the GUI thread."""

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from uuid import uuid4

import pymupdf as fitz
from PySide6.QtCore import QIODevice, QLockFile, QSaveFile, QStandardPaths

from document import Document


@dataclass(frozen=True, eq=False)
class Draft:
    title: str
    modified: datetime


@dataclass
class _Record:
    path: Path
    lock: QLockFile
    version: int | None = None
    stamp: tuple | None = None


def _stamp(path):
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    return stat.st_ino, stat.st_size, stat.st_mtime_ns


def _protect(data):
    # DPAPI uses the current Windows account. Never store plaintext on failure.
    from win32crypt import CryptProtectData
    from win32cryptcon import CRYPTPROTECT_UI_FORBIDDEN

    return CryptProtectData(data, None, None, None, None, CRYPTPROTECT_UI_FORBIDDEN)


def _unprotect(data):
    from win32crypt import CryptUnprotectData
    from win32cryptcon import CRYPTPROTECT_UI_FORBIDDEN

    return CryptUnprotectData(data, None, None, None, CRYPTPROTECT_UI_FORBIDDEN)[1]


def _read(path, *, title_only):
    # Read only the small encrypted label while listing recovery candidates.
    with path.open("rb") as stream:
        size = int.from_bytes(stream.read(4), "little")
        if not 0 < size <= 65536:
            raise ValueError("草稿标题损坏。")
        # The label and the PDF are independently protected. A corrupt
        # display name should not prevent recovery of an intact document.
        if title_only:
            return _unprotect(stream.read(size)).decode("utf-8")
        stream.seek(size, 1)
        return _unprotect(stream.read())


def _protected(pdf):
    # A permissions-only PDF can open without a password and report is_encrypted=False.
    return pdf.needs_pass or pdf.xref_get_key(-1, "Encrypt")[0] != "null" or pdf.permissions != -4


def _claim(path):
    lock = QLockFile(str(path) + ".lock")
    lock.setStaleLockTime(0)  # No timeout based on age: a tab can stay open for days.
    if lock.tryLock(0):
        return _Record(path, lock)
    if lock.error() != QLockFile.LockError.LockFailedError:
        raise OSError("无法锁定本地恢复草稿。")
    return None


class Recovery:
    def __init__(self, directory=None, *, enabled=True):
        if directory is None:
            local = QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation)
            if not local:
                raise OSError("无法找到本地应用数据目录。")
            directory = Path(local) / "Recovery"
        self.directory = Path(directory)
        self.enabled = enabled
        self._records = {}

    def sync(self, doc, title="未命名"):
        """Write a changed revision, leaving the previous copy intact on failure."""
        if doc._changing:
            return False
        if not self.enabled or not doc.dirty or doc._password or _protected(doc.pdf):
            self.discard(doc)
            return False
        record = self._records.get(doc)
        if record and record.version == doc._version and record.stamp and _stamp(record.path) == record.stamp:
            return False
        if not record:
            self.directory.mkdir(parents=True, exist_ok=True)
            record = _claim(self.directory / f"{uuid4().hex}.draft")
            if not record:
                raise OSError("无法建立本地恢复草稿。")
            self._records[doc] = record

        label = Path(doc.path).name if doc.path else title
        header = _protect(label.encode("utf-8"))
        # Collect discarded/redacted objects on a detached PDF. The live PDF
        # still needs some of those objects for annotation undo.
        with fitz.open(stream=doc._snapshot().data, filetype="pdf") as copy:
            payload = copy.tobytes(garbage=1)
        # Validate the newly serialized copy before replacing a good draft.
        with fitz.open(stream=payload, filetype="pdf") as check:
            if check.is_repaired or check.page_count != doc.pdf.page_count or _protected(check):
                raise OSError("草稿校验失败，未替换上一份草稿。")
        data = _protect(payload)
        del payload
        output = QSaveFile(str(record.path))
        if not output.open(QIODevice.OpenModeFlag.WriteOnly):
            raise OSError(output.errorString())
        for part in (len(header).to_bytes(4, "little"), header, data):
            if output.write(part) != len(part):
                output.cancelWriting()
                raise OSError(output.errorString())
        if not output.commit():
            raise OSError(output.errorString())
        record.stamp = _stamp(record.path)
        record.version = doc._version
        return True

    def pending(self):
        """Reserve abandoned drafts until restored, discarded, or released."""
        if not self.enabled:
            return []
        drafts = {}
        for path in self.directory.glob("*.draft"):
            if len(path.stem) != 32 or not all(c in "0123456789abcdef" for c in path.stem):
                continue
            record = _claim(path)
            if not record:
                continue
            record.stamp = _stamp(path)
            if record.stamp is None:
                record.lock.unlock()
                continue
            modified = datetime.fromtimestamp(record.stamp[2] / 1_000_000_000)
            try:
                title = _read(path, title_only=True)
            except FileNotFoundError:
                record.lock.unlock()
                continue
            except Exception:
                # A corrupt draft must not block other recoveries or be silently deleted.
                title = "无法读取的草稿"
            draft = Draft(title, modified)
            drafts[draft] = record
        # If scanning fails, don't leave invisible drafts reserved in this instance.
        self._records.update(drafts)
        return sorted(drafts, key=lambda d: d.modified, reverse=True)

    def restore(self, draft):
        """Return a dirty, untitled copy. Keep the recovery file until save/discard."""
        record = self._records[draft]
        doc = Document()
        try:
            data = _read(record.path, title_only=False)
            doc.pdf.close()
            doc.pdf = doc._open(data)
            if doc.pdf.is_repaired or _protected(doc.pdf):
                raise ValueError("草稿无法校验。")
        except Exception as exc:
            doc.close()
            raise ValueError("无法恢复此草稿，文件可能损坏或属于其他 Windows 用户。") from exc
        record.version = doc._version
        self._records[doc] = self._records.pop(draft)
        return doc

    def discard(self, item):
        """Delete only this instance's draft on save, discard or undo-to-clean."""
        record = self._records.get(item)
        if record:
            record.path.unlink(missing_ok=True)
            self.release(item)

    def release(self, item):
        """Leave the draft for a later session, without deleting it."""
        record = self._records.pop(item, None)
        if record:
            record.lock.unlock()

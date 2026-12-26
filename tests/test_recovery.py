"""All documents and recovery directories are synthetic and isolated per test."""

import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pymupdf as fitz
import pytest

import recovery
from document import Document
from recovery import Recovery


def _type(doc, text):
    with doc.change("添加正文"):
        doc.pdf[0].insert_text((45, 70), text)


def test_abrupt_exit_restore_untitled_twice_and_save(tmp_path):
    root = tmp_path / "恢复"
    # A genuine process exit without cleanup must leave a reclaimable lock.
    child = """
import os, sys
from recovery import Recovery
from document import Document
doc = Document()
with doc.change("text"):
    doc.pdf[0].insert_text((40, 65), "Unfinished work")
manager = Recovery(sys.argv[1])
assert manager.sync(doc, "Private draft")
os._exit(0)
"""
    subprocess.run(
        [sys.executable, "-c", child, str(root)],
        check=True,
        cwd=Path(__file__).resolve().parents[1],
        timeout=20,
    )
    [saved] = root.glob("*.draft")
    data = saved.read_bytes()
    assert b"%PDF-" not in data and b"Private draft" not in data
    manager = Recovery(root)
    [draft] = manager.pending()
    assert draft.title == "Private draft"
    with closing(manager.restore(draft)) as doc:
        assert doc.dirty and doc.path is None and not doc.can_undo and not doc.can_redo
        assert doc.pdf[0].search_for("Unfinished work")
        assert not manager.sync(doc)
        assert Recovery(root).pending() == []
        manager.release(doc)
    other = Recovery(root)
    [draft] = other.pending()
    with closing(other.restore(draft)) as copy:
        copy.save(tmp_path / "restored.pdf")
        assert not other.sync(copy)
    assert not list(root.iterdir())
    with fitz.open(tmp_path / "restored.pdf") as check:
        assert check[0].search_for("Unfinished work")


def test_saved_file_undo_redo_and_recovery_do_not_touch_original(tmp_path):
    path = tmp_path / "原文件.pdf"
    root = tmp_path / "recovery"
    with closing(Document()) as doc:
        doc.save(path)
    original = path.read_bytes()
    manager = Recovery(root)
    with closing(Document(path)) as doc:
        assert not manager.sync(doc) and not root.exists()
        _type(doc, "NEW CONTENT")
        assert manager.sync(doc)
        [file] = root.glob("*.draft")
        assert not manager.sync(doc)
        assert doc.undo() and not doc.dirty
        assert not manager.sync(doc) and not file.exists()
        assert doc.redo() and manager.sync(doc)
        manager.release(doc)
    assert path.read_bytes() == original
    [draft] = manager.pending()
    assert draft.title == path.name
    with closing(manager.restore(draft)) as doc:
        assert doc.dirty and doc.path is None and doc.pdf[0].search_for("NEW CONTENT")
        with pytest.raises(ValueError):
            doc.save()
        manager.discard(doc)
        manager.discard(doc)
    assert not list(root.iterdir()) and path.read_bytes() == original


def test_disabled_and_multiple_windows_are_independent(tmp_path):
    a, b = Recovery(tmp_path, enabled=False), Recovery(tmp_path)
    with closing(Document()) as one, closing(Document()) as two:
        assert not a.sync(one)
        assert not list(tmp_path.iterdir())
        assert b.sync(two, "Untitled")
        a.enabled = True
        assert a.sync(one, "Untitled")
        assert len(list(tmp_path.glob("*.draft"))) == 2
        assert not a.pending() and not b.pending()
        a.enabled = False
        assert not a.sync(one)
        b.release(two)
        assert not a.pending()
        a.enabled = True
        [draft] = a.pending()
        assert not b.pending()
        b.discard(draft)
        a.release(draft)
        [draft] = b.pending()
        b.discard(draft)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("user,permissions", [("user", -4), ("", fitz.PDF_PERM_ANNOTATE), ("", -4)])
def test_protected_documents_never_create_drafts(tmp_path, user, permissions):
    path = tmp_path / "protected.pdf"
    with fitz.open() as pdf:
        pdf.new_page()
        pdf.save(
            path,
            encryption=fitz.PDF_ENCRYPT_AES_256,
            owner_pw="owner",
            user_pw=user,
            permissions=permissions,
        )
    manager = Recovery(tmp_path / "drafts")
    with closing(Document(path, user)) as doc:
        with doc.change("批注", fitz.PDF_PERM_ANNOTATE):
            doc.pdf[0].add_text_annot((50, 50), "sensitive")
        assert doc.dirty and not manager.sync(doc)
    assert not manager.directory.exists()


def test_write_failure_keeps_previous_revision(tmp_path, monkeypatch):
    manager = Recovery(tmp_path)
    with closing(Document()) as doc:
        _type(doc, "Saved")
        assert manager.sync(doc)
        with doc.change("Change"):
            doc.pdf[0].insert_text((55, 150), "Unsaved")
            assert not manager.sync(doc)

        def fail(_):
            raise OSError("write failed")

        monkeypatch.setattr(recovery, "_protect", fail)
        with pytest.raises(OSError, match="write failed"):
            manager.sync(doc)
        manager.release(doc)
    [draft] = manager.pending()
    with closing(manager.restore(draft)) as copy:
        assert copy.pdf[0].search_for("Saved")
        assert not copy.pdf[0].search_for("Unsaved")
        manager.discard(copy)


def test_corrupt_draft_does_not_block_other_drafts(tmp_path):
    manager = Recovery(tmp_path)
    damaged = tmp_path / ("a" * 32 + ".draft")
    damaged.write_bytes(b"broken")
    with closing(Document()) as doc:
        assert manager.sync(doc, "Valid")
        manager.release(doc)
    drafts = {d.title: d for d in manager.pending()}
    bad = drafts["无法读取的草稿"]
    with pytest.raises(ValueError, match="无法恢复"):
        manager.restore(bad)
    assert damaged.exists()
    manager.discard(bad)
    with closing(manager.restore(drafts["Valid"])) as doc:
        manager.discard(doc)
    assert not list(tmp_path.iterdir())

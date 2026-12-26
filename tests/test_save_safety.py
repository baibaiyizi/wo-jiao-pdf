"""Fault injection against temporary PDFs and private recovery directories only."""

import os
from contextlib import closing

import pymupdf as fitz
import pytest

from document import Document, ExternalChangeError
from recovery import Recovery


def _source(tmp_path):
    path = tmp_path / "original.pdf"
    with fitz.open() as pdf:
        pdf.new_page().insert_text((45, 60), "INITIAL")
        pdf.save(path)
    return path


def _edit(doc, text="Local change"):
    with doc.change("编辑"):
        doc.pdf[0].insert_text((45, 115), text)


def test_external_change_with_same_length_and_timestamp_preserves_both_versions(tmp_path):
    path = _source(tmp_path)
    with closing(Document(path)) as doc:
        _edit(doc)
        stamp = path.stat()
        # The two strings are the same length, encoded as hex in this PDF.
        external = path.read_bytes().replace(b"494e495449414c", b"55504441544544")
        path.write_bytes(external)
        os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        with fitz.open(path) as changed:
            assert changed[0].search_for("UPDATED")
        assert path.stat().st_size == stamp.st_size and path.stat().st_mtime_ns == stamp.st_mtime_ns
        assert doc.changed_on_disk()
        with pytest.raises(ExternalChangeError):
            doc.save()
        assert path.read_bytes() == external and doc.dirty and doc.can_undo
        assert list(tmp_path.iterdir()) == [path]
        copy = tmp_path / "local.pdf"
        doc.save(copy)
        assert not doc.dirty and not doc.changed_on_disk()
        with fitz.open(copy) as saved:
            assert saved[0].search_for("INITIAL") and saved[0].search_for("Local change")


def test_immediate_external_rewrite_does_not_become_the_saved_baseline(tmp_path, monkeypatch):
    path = _source(tmp_path)
    external = path.read_bytes() + b"\n% concurrent writer\n"
    replace = os.replace

    def concurrent_write(src, dst):
        replace(src, dst)
        path.write_bytes(external)

    with closing(Document(path)) as doc:
        _edit(doc)
        with monkeypatch.context() as patch:
            patch.setattr(os, "replace", concurrent_write)
            with pytest.raises(ExternalChangeError):
                doc.save()
        assert doc.dirty and doc.changed_on_disk() and doc.can_undo
        _edit(doc, "Another edit")
        with pytest.raises(ExternalChangeError):
            doc.save()
        assert path.read_bytes() == external and doc.dirty


@pytest.mark.skipif(os.name != "nt", reason="Windows exclusive rename semantics")
def test_save_as_refuses_new_destination_created_during_publish(tmp_path, monkeypatch):
    path = tmp_path / "mine.pdf"
    rename = os.rename

    def concurrent_create(src, dst):
        path.write_bytes(b"another document")
        rename(src, dst)

    with closing(Document()) as doc:
        _edit(doc)
        monkeypatch.setattr(os, "rename", concurrent_create)
        with pytest.raises(ExternalChangeError):
            doc.save(path)
        assert path.read_bytes() == b"another document"
        assert list(tmp_path.iterdir()) == [path]
        assert doc.dirty and doc.path is None


def test_flush_failure_keeps_original_and_recoverable_draft(tmp_path, monkeypatch):
    path = _source(tmp_path)
    original = path.read_bytes()
    manager = Recovery(tmp_path / "drafts")

    def fail_flush(_fd):
        raise OSError("disk flush failed")

    with closing(Document(path)) as doc:
        _edit(doc)
        assert manager.sync(doc)
        with monkeypatch.context() as patch:
            patch.setattr(os, "fsync", fail_flush)
            with pytest.raises(OSError, match="disk flush failed"):
                doc.save()
        assert doc.dirty and doc.can_undo and not doc.changed_on_disk()
        assert path.read_bytes() == original and list(tmp_path.glob("*.pdf")) == [path]
        manager.release(doc)
    [draft] = manager.pending()
    with closing(manager.restore(draft)) as restored:
        assert restored.path is None and restored.dirty
        assert restored.pdf[0].search_for("Local change")
        manager.discard(restored)


@pytest.mark.parametrize("removed", [True, False])
def test_sync_recreates_missing_or_truncated_active_draft(tmp_path, removed):
    manager = Recovery(tmp_path)
    with closing(Document()) as doc:
        _edit(doc)
        assert manager.sync(doc)
        [draft_file] = tmp_path.glob("*.draft")
        if removed:
            draft_file.unlink()
        else:
            draft_file.write_bytes(draft_file.read_bytes()[:14])
        assert manager.sync(doc)
        assert not manager.sync(doc)
        manager.release(doc)
    [draft] = manager.pending()
    with closing(manager.restore(draft)) as restored:
        assert restored.pdf[0].search_for("Local change")
        manager.discard(restored)


def test_corrupt_label_does_not_cost_valid_pdf(tmp_path):
    manager = Recovery(tmp_path)
    with closing(Document()) as doc:
        _edit(doc)
        manager.sync(doc)
        manager.release(doc)
    [path] = tmp_path.glob("*.draft")
    data = bytearray(path.read_bytes())
    size = int.from_bytes(data[:4], "little")
    data[4 : 4 + size] = bytes(size)
    path.write_bytes(data)
    [draft] = manager.pending()
    with closing(manager.restore(draft)) as restored:
        assert restored.pdf[0].search_for("Local change")
        manager.discard(restored)


def test_invalid_new_snapshot_cannot_replace_last_valid_draft(tmp_path, monkeypatch):
    manager = Recovery(tmp_path)
    with closing(Document()) as doc:
        _edit(doc, "Last valid revision")
        manager.sync(doc)
        [file] = tmp_path.glob("*.draft")
        valid = file.read_bytes()
        with doc.change("增加页面"):
            doc.pdf.new_page().insert_text((50, 50), "Second page")

        encode = fitz.Document.tobytes

        def lose_second_page(pdf, *args, **kwargs):
            if kwargs.get("garbage") == 1:
                pdf.delete_page(1)
            return encode(pdf, *args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(fitz.Document, "tobytes", lose_second_page)
            with pytest.raises(OSError, match="校验失败"):
                manager.sync(doc)
        assert file.read_bytes() == valid and len(doc.pdf) == 2 and doc.dirty
        manager.release(doc)
    [draft] = manager.pending()
    with closing(manager.restore(draft)) as restored:
        assert len(restored.pdf) == 1 and restored.pdf[0].search_for("Last valid revision")
        manager.discard(restored)


def test_truncated_payload_does_not_block_valid_draft_or_delete_damaged_file(tmp_path):
    manager = Recovery(tmp_path)
    with closing(Document()) as first, closing(Document()) as second:
        _edit(first, "First")
        _edit(second, "Second")
        assert manager.sync(first, "Damaged")
        [path] = tmp_path.glob("*.draft")
        assert manager.sync(second, "Intact")
        manager.release(first)
        manager.release(second)
    data = path.read_bytes()
    header_length = int.from_bytes(data[:4], "little")
    truncated = data[: 4 + header_length + 8]
    path.write_bytes(truncated)
    pending = {d.title: d for d in manager.pending()}
    with pytest.raises(ValueError, match="无法恢复"):
        manager.restore(pending["Damaged"])
    manager.release(pending["Damaged"])
    with closing(manager.restore(pending["Intact"])) as doc:
        assert doc.pdf[0].search_for("Second") and not doc.pdf[0].search_for("First")
        manager.discard(doc)
    assert path.read_bytes() == truncated

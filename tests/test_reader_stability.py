"""Reader regressions on a shared synthetic 1,000-page book, opened afresh per test."""

import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf as fitz
import pytest
from bench_stability import make_book, paint
from PySide6.QtCore import QPointF
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

import reader
from document import Document
from reader import GAP, TILE, PdfView


@pytest.fixture(scope="module")
def book(tmp_path_factory):
    path = tmp_path_factory.mktemp("reading") / "samples.pdf"
    make_book(path)
    return path


@pytest.fixture
def view(book, qtbot):
    v = PdfView(Document(book))
    qtbot.addWidget(v)
    v.resize(1000, 720)
    v.show()
    # Advance measurement explicitly to cover jumps made during startup.
    v._measure.stop()
    QApplication.processEvents()
    yield v
    v.hide()
    v.cleanup()


def _measure(view):
    while view._measured < len(view.dims):
        view._more_sizes()


def _check_marks(view, *indexes):
    paint(view)
    screen = view.viewport().grab().toImage()
    for i in indexes:
        page = view.doc.pdf[i]
        x, y = fitz.Point(26, 26) * page.rotation_matrix
        pos = view.page_rect(i).topLeft() + QPointF(x, y) * view.zoom
        assert view.page_at(pos) == i
        assert abs(view.to_pdf(i, pos) - fitz.Point(26, 26)) < 0.01
        pixel = (pos * screen.devicePixelRatio()).toPoint()
        assert screen.rect().contains(pixel)
        actual = screen.pixelColor(pixel).getRgb()[:3]
        rgb = page.get_pixmap(clip=fitz.Rect(x, y, x + 1, y + 1)).pixel(0, 0)
        assert actual == (tuple(255 - c for c in rgb) if view.night else rgb)


def test_spread_measures_both_pages_before_jump_and_keeps_left_page_visible(view):
    view.set_spread(True)
    view.set_zoom("page")
    view.jump(999)
    assert view._measured < 998
    assert view.dims[998] == (842, 595)
    _check_marks(view, 998, 999)
    _measure(view)
    assert view.current == 999
    _check_marks(view, 998, 999)
    view.jump(501)
    for mode in ("page", "width"):
        view.set_zoom(mode)
        left, right = view.page_rect(500), view.page_rect(501)
        assert left.left() == pytest.approx(GAP, abs=1)
        assert right.left() - left.right() == pytest.approx(GAP)
        assert right.right() <= view.viewport().width() - GAP + 1
        _check_marks(view, 500, 501)


def test_viewport_shows_correct_page_after_zoom_rotation_and_night_mode(view):
    _measure(view)
    for i in (0, 1, 2, 4, 18, 23, 28, 999, 0):
        view.set_zoom("page")
        view.jump(i)
        _check_marks(view, i)
        view.set_zoom(1.61, view.from_pdf(i, (26, 26)))
        _check_marks(view, i)
        view.night = True
        _check_marks(view, i)
        view.night = False


def test_scan_columns_and_ink_tiles_match_independent_page_render(view):
    for i in (0, 2, 4, 18, 23, 28):
        for zoom, x, y in ((1.7, TILE, TILE), (1.1, 0, 0)):
            tile, left, top = view._raster((i, zoom, x, y, False))
            clip = fitz.Rect(x, y, x + TILE, y + TILE) / zoom
            pix = view.doc.pdf[i].get_pixmap(
                matrix=fitz.Matrix(zoom, zoom), clip=clip, annots=True
            )
            reference = QImage(
                pix.samples_mv, pix.width, pix.height, pix.stride, QImage.Format_RGB888
            )
            assert (left, top) == (pix.x, pix.y)
            assert tile == reference


def test_adjacent_display_lists_survive_zoom_but_not_edits(view, monkeypatch):
    view.clear_cache()
    calls = []
    build = fitz.Page.get_displaylist

    def record(page, **kwargs):
        calls.append(page.number)
        return build(page, **kwargs)

    monkeypatch.setattr(fitz.Page, "get_displaylist", record)
    for zoom in (0.8, 1.2, 1.6):
        for i in (3, 4, 5):
            view._raster((i, zoom, 0, 0, False))
    assert calls == [3, 4, 5]
    key = (4, 1.6, 0, 0, False)
    original = view._raster(key)[0]
    view.doc.annotate(4, "ink", [(70, 52), (150, 54)], (0, 0, 1), 3)
    view.changed_page(4)
    assert view._raster(key)[0] != original
    assert calls == [3, 4, 5, 4]
    view.hide()
    assert not view._displays and view._tiles


def test_delayed_paint_prioritizes_current_page_and_finishes_neighbors(
    view, monkeypatch
):
    view.jump(4)
    view.set_zoom("page")
    view.set_zoom(0.68)
    assert list(view.visible_pages()) == [3, 4, 5]
    view.clear_cache()
    # Force one tile per paint without depending on CPU speed.
    ticks = iter(i * 0.02 for i in range(100))
    monkeypatch.setattr(reader, "time", SimpleNamespace(monotonic=lambda: next(ticks)))
    view.viewport().repaint()
    assert view._repaint.isActive()
    assert {key[0] for key in view._tiles} == {4}
    paint(view)
    assert {key[0] for key in view._tiles} == {3, 4, 5}


def test_many_search_hits_reuse_transforms_until_rotation_changes(view, monkeypatch):
    hits = view.doc.pdf[4].search_for("shows")
    assert len(hits) == 96
    view.clear_cache()
    calls = []
    load = fitz.Document.__getitem__

    def record(doc, key):
        calls.append(key)
        return load(doc, key)

    monkeypatch.setattr(fitz.Document, "__getitem__", record)
    for hit in hits:
        rect = view.from_rect(4, hit)
        assert abs(view.to_pdf(4, rect.topLeft()) - hit.tl) < 0.001
    assert calls == [4]
    view.doc.pdf[4].set_rotation(90)
    view.reload(4)
    view.set_zoom("page")
    _check_marks(view, 4)


def test_cache_accounting_and_eviction_across_many_pages(view):
    view.clear_cache()
    for i in range(40, 110):
        view._raster((i, 2, 0, 0, False))
        assert view._cache_bytes <= 74 * 1024**2
        assert len(view._displays) <= 3
    assert (40, 2, 0, 0, False) not in view._tiles
    assert view._cache_bytes == sum(
        image.sizeInBytes() for image, _, _ in view._tiles.values()
    )
    view.invalidate()
    assert not view._tiles and not view._displays and view._cache_bytes == 0

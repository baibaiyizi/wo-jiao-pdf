"""Reproduce reader timings with python -B tests/bench_stability.py.

The generated PDF is temporary. Measurements cover synchronous reader work
including offscreen Qt painting. They exclude generation and display latency.

Local Windows comparison against 1.3.2 (Python 3.13.14, Qt 6.12.1, 1200x800).
Median of six run medians per version, in milliseconds. Timings are sensitive
to system load, especially rasterization, and are not pass/fail thresholds.

    operation                         1.3.2    updated
    fit-width jump layout              1.84       0.37
    zoom layout                        2.36       0.39
    scan zoom and paint               22.26      22.54
    article zoom and paint            31.02      26.76
    850 strokes zoom and paint        99.21      93.39
    850 strokes and 96 search hits   168.51       7.25
    two marked pages zoom and paint  161.02     110.59
    random jump and paint             14.19      10.88

The final tile cache occupied 73.70 and 73.87 MiB respectively. This measures
QImage storage only, excluding native display lists and the MuPDF store.
"""

import math
import os
import sys
from io import BytesIO
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pymupdf as fitz
from PIL import Image, ImageDraw
from PySide6.QtWidgets import QApplication

from document import Document
from reader import PdfView


def _scan():
    # An image-only page at roughly 300 dpi, with fine details in both axes.
    paper = Image.new("RGB", (2480, 3508), "#f6f3ed")
    draw = ImageDraw.Draw(paper)
    for y in range(110, 3400, 48):
        draw.text(
            (120, y),
            f"{y:04d}  " + "Sample lines and figures. " * 6,
            fill="#343536",
            font_size=30,
        )
        draw.line((105, y + 37, 2370, y + 37), fill="#9babbc", width=2)
    data = BytesIO()
    paper.save(data, format="JPEG", quality=85)
    return data.getvalue()


def _article(page, image_xref):
    page.insert_text((35, 82), "Reading multi-column figures", fontsize=17)
    for x in (36, 310):
        page.insert_text(
            (x, 107),
            "\n".join(
                f"Figure {i:02} shows results in the dataset." for i in range(48)
            ),
            fontsize=8,
        )
    page.insert_image((36, 670, 271, 787), xref=image_xref)
    chart = page.new_shape()
    for n in range(15):
        chart.draw_polyline(
            [(310 + k, 716 + n * 3 + 18 * math.sin(k * 0.05 + n)) for k in range(240)]
        )
        chart.finish(color=(0.2, n / 18, 0.6), width=0.6)
    chart.commit()


def make_book(path):
    """1,000 mixed pages including adjacent scans, papers and heavily marked papers."""
    scan = _scan()
    with fitz.open() as pdf:
        for i in range(1000):
            width = 595 if i < 16 or i % 3 else 612
            page = pdf.new_page(width=width, height=842)
            if i < 2:
                if i == 0:
                    xref = page.insert_image(page.rect, stream=scan)
                else:
                    page.insert_image(page.rect, xref=xref)
            else:
                if i < 6:
                    _article(page, xref)
                page.insert_text((48, 46), f"Sample page {i + 1}")
            if i in (4, 5):
                for n in range(850):
                    x, y = 22 + n % 25 * 22, 86 + n // 25 * 20
                    page.add_ink_annot(
                        [[(x + k, y + 3 * math.sin(k)) for k in range(18)]]
                    )
            if i >= 16 and i % 5 == 3:
                page.set_rotation((90, 180, 270)[i % 3])
            # Page-specific registration marks catch stale tiles and rotation errors.
            color = ((i % 5 + 1) / 6, (i % 7 + 1) / 8, (i % 11 + 1) / 12)
            page.draw_rect((14, 14, 38, 38), color=None, fill=color)
        pdf.save(path)


def paint(view):
    """Drain deferred tiles as well as the first 18 ms paint budget."""
    for _ in range(32):
        view._repaint.stop()
        view.viewport().repaint()
        if not view._repaint.isActive():
            return
    raise AssertionError("viewport did not finish rendering")


def measure(label, count, action):
    samples = []
    for i in range(count):
        start = perf_counter()
        action(i)
        samples.append(1000 * (perf_counter() - start))
    print(
        f"{label:30} {median(samples):8.3f}  {max(samples):8.3f}  {count:3}", flush=True
    )


def bench(view):
    print("Reader work (ms)                 median       max    n")
    view.resize(1200, 800)
    view.show()
    view._measure.stop()
    QApplication.processEvents()

    def measure_rest(_):
        while view._measured < len(view.dims):
            view._more_sizes()

    measure("remaining page sizes", 1, measure_rest)
    measure("jump fit width, layout only", 120, lambda i: view.jump((i * 337) % 1000))
    measure("pinch, layout only", 120, lambda i: view.set_zoom(1.0 + 0.01 * i))

    def zoom(i):
        view.set_zoom(0.74 + 0.017 * i)
        paint(view)

    view.set_zoom("page")
    for i, name in ((0, "scan"), (2, "article"), (4, "850 strokes")):
        view.jump(i)
        paint(view)
        measure(f"{name}, zoom + paint", 10, zoom)
        view.set_zoom("page")

    view.search_marks[4] = view.doc.pdf[4].search_for("shows")
    assert len(view.search_marks[4]) == 96
    paint(view)
    measure("850 strokes, 96 search hits", 10, lambda _: paint(view))
    view.search_marks.clear()
    view.set_spread(True)
    view.jump(4)
    view.clear_cache()
    measure("two marked pages, zoom + paint", 12, zoom)
    view.set_spread(False)
    view.set_zoom("width")

    def flip(i):
        view.jump((i * 337 + 101) % 1000)
        paint(view)
        assert view._cache_bytes <= 74 * 1024**2

    measure("random jump + paint", 120, flip)
    print(
        f"Final tile cache: {len(view._tiles)} images, {view._cache_bytes / 1024**2:.2f} MiB"
    )


def run():
    app = QApplication([])
    with TemporaryDirectory() as folder:
        path = Path(folder) / "samples.pdf"
        make_book(path)
        view = PdfView(Document(path))
        try:
            bench(view)
        finally:
            view.hide()
            view.cleanup()
            app.processEvents()


if __name__ == "__main__":
    run()

"""Report in-process timings, not end-to-end pen latency. Run in a quiet environment."""

import math
import sys
from contextlib import closing
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

import pymupdf as fitz
from PySide6.QtCore import QPointF
from PySide6.QtGui import QPolygonF

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from document import Document
from lasso import select_ink


def measure(label, call):
    times = []
    for _ in range(3):
        t = perf_counter()
        call()
        times.append(round(1000 * (perf_counter() - t), 2))
    print(f"{label}: median {median(times)} ms, all {times}", flush=True)


def run():
    with TemporaryDirectory() as folder:
        path = Path(folder) / "dense.pdf"
        with fitz.open() as pdf:
            p = pdf.new_page()
            for j in range(850):
                x, y = 10 + j % 25 * 22, 12 + j // 25 * 22
                p.add_ink_annot([[(x + k * 0.3, y + math.sin(k * 0.3) * 4) for k in range(42)]])
            pdf.save(path)
        with closing(Document(path)) as doc:
            p = doc.pdf[0]
            polygon = QPolygonF([QPointF(27, 69), QPointF(93, 69), QPointF(93, 87), QPointF(27, 87)])

            def check_empty():
                assert not doc.hit(0, (18, 787))

            def check_ink():
                assert doc.hit(0, (16, 341))

            def check_eraser():
                assert not doc.erase_path(0, [(40, 810), (512, 804)], 6, True)

            def check_lasso():
                group = select_ink(p, polygon, QPointF(), 1)
                assert group and len(group.items) == 3

            measure("empty point", check_empty)
            measure("ink point", check_ink)
            measure("eraser empty line", check_eraser)
            measure("lasso three strokes", check_lasso)
            matrix = fitz.Matrix(3, 3)
            tiles = [fitz.Rect(x, y, x + 256, y + 256) for x in (0, 256, 512) for y in (0, 256, 512)]

            def raster():
                return [doc.pdf[0].get_pixmap(matrix=matrix, clip=t, alpha=False) for t in tiles]

            def replay():
                display = doc.pdf[0].get_displaylist(annots=True)
                return [display.get_pixmap(matrix=matrix, clip=t, alpha=False) for t in tiles]

            measure("nine independent tiles", raster)
            measure("nine tiles sharing a display list", replay)
            for angle in (0, 90, 180, 270):
                p.set_rotation(angle)
                for a, b in zip(raster(), replay()):
                    assert (a.width, a.height, a.x, a.y, a.samples) == (
                        b.width,
                        b.height,
                        b.x,
                        b.y,
                        b.samples,
                    )
            print("All nine tiles match pixel-for-pixel at four rotations.")


if __name__ == "__main__":
    run()

"""Exercise the real selection toolbar and split reader on a private Windows desktop."""

import argparse
import time

import packaged_smoke as smoke
import pymupdf as fitz
import win32con as wc
import win32gui as wg
from packaged_edit import saved_pdf, wait_for
from PIL import ImageChops


def make_sample(path):
    with fitz.open() as pdf:
        for n, color in enumerate(((0.04, 0.72, 0.16), (0.84, 0.06, 0.78), (0.25, 0.2, 0.75))):
            page = pdf.new_page(width=600, height=800)
            page.draw_rect((220, 34, 380, 58), color=None, fill=color)
            page.insert_text((220, 110), "SELECT", fontsize=32)
            page.insert_text((205, 260), f"Reading sample {n + 1}", fontsize=18)
        pdf.save(path)


def window(proc):
    hwnd = wait_for(
        proc,
        "sample window",
        lambda windows: next((w for w in windows if proc.sample.name in wg.GetWindowText(w)), None),
        timeout=20,
    )
    dpi = smoke.user.GetDpiForWindow(hwnd) / 96
    if not wg.IsWindowVisible(hwnd):
        wg.ShowWindow(hwnd, wc.SW_SHOWNOACTIVATE)
    left, top, right, bottom = wg.GetWindowRect(hwnd)
    w, h = wg.GetClientRect(hwnd)[2:]
    # Use a wide workspace to exercise the left/right, not top/bottom, layout.
    wg.SetWindowPos(
        hwnd,
        0,
        0,
        0,
        round(1260 * dpi) + right - left - w,
        round(850 * dpi) + bottom - top - h,
        wc.SWP_NOACTIVATE | wc.SWP_NOZORDER,
    )
    time.sleep(0.25)
    return hwnd, dpi


def marker(hwnd, dpi, side="main"):
    img = smoke.capture(hwnd)
    # Registered color patches on pages one and two locate PDF coordinates
    # independently of zoom, monitor DPI, margins and the selected fit mode.
    lo, hi = {"main": (0.24, 0.78), "left": (0.13, 0.48), "right": (0.62, 0.96)}[side]
    x0, y0 = round(img.width * lo), round(139 * dpi)
    r, g, b = img.crop((x0, y0, round(img.width * hi), round(img.height * 0.52))).split()
    if side == "right":
        color = ImageChops.subtract(ImageChops.darker(r, b), g)
    else:
        color = ImageChops.subtract(g, ImageChops.lighter(r, b))
    bounds = color.point(lambda x: 255 if x > 95 else 0).getbbox()
    if not bounds:
        return None
    left, top, right, bottom = bounds
    scale = (right - left) / 160
    if scale < 0.3 or abs((bottom - top) / scale - 24) > 3:
        return None
    return lambda x, y: (round(x0 + left + (x - 220) * scale), round(y0 + top + (y - 34) * scale))


def drag(hwnd, points):
    for i, (x, y) in enumerate(points):
        pos = (y << 16) | x
        if not i:
            wg.PostMessage(hwnd, wc.WM_MOUSEMOVE, 0, pos)
            wg.PostMessage(hwnd, wc.WM_LBUTTONDOWN, wc.MK_LBUTTON, pos)
        else:
            wg.PostMessage(hwnd, wc.WM_MOUSEMOVE, wc.MK_LBUTTON, pos)
        time.sleep(0.014)
    wg.PostMessage(hwnd, wc.WM_LBUTTONUP, 0, pos)
    time.sleep(0.12)


def highlight(proc, hwnd, dpi, point):
    smoke.click(hwnd, 170 * dpi, 75 * dpi)  # Select on the top toolbar
    time.sleep(0.1)
    drag(hwnd, [point(x, 99) for x in range(224, 345, 8)])

    def highlighter(_):
        # The yellow highlighter glyph is the second button of the floating
        # selection bar. Detect the actual button rather than a fixed delay.
        x, y = point(283, 110)
        r = round(134 * dpi)
        red, green, blue = smoke.capture(hwnd).crop((x - r, y, x + r, y + round(90 * dpi))).split()
        yellow = ImageChops.subtract(ImageChops.darker(red, green), blue)
        box = yellow.point(lambda v: 255 if v > 82 else 0).getbbox()
        if box:
            x0, y0, x1, y1 = box
            return x - r + (x0 + x1) // 2, y + (y0 + y1) // 2

    smoke.click(hwnd, *wait_for(proc, "selection highlighter button", highlighter))
    time.sleep(0.18)
    smoke.click(hwnd, 259 * dpi, 75 * dpi)  # Pen
    time.sleep(0.12)


def verify(pdf):
    assert len(pdf) == 3
    for i, page in enumerate(pdf):
        assert f"Reading sample {i + 1}" in page.get_text() and page.search_for("SELECT")
        annotations = list(page.annots())
        types = sorted(a.type[1] for a in annotations)
        assert types == [["Highlight", "Ink"], ["Ink"], []][i], (i + 1, types)
        for annot in annotations:
            if annot.type[1] == "Highlight":
                target = page.search_for("SELECT")[0]
                assert annot.bounds.contains((target.tl + target.br) / 2)
            else:
                (line,) = annot.vertices
                assert len(line) >= 3 and abs(line[0][0] - 235) < 5
                assert abs(line[-1][0] - 355) < 5 and abs(line[0][1] - (155 + 35 * i)) < 5
                assert max(y for x, y in line) - line[0][1] > 15
                assert annot.get_pixmap().samples


def exercise(proc, reopen):
    hwnd, dpi = window(proc)
    w, h = wg.GetClientRect(hwnd)[2:]
    point = wait_for(proc, "first page", lambda _: marker(hwnd, dpi))
    if not reopen:
        original = proc.sample.read_bytes()
        highlight(proc, hwnd, dpi, point)
        smoke.click(hwnd, w - 62 * dpi, h - 22 * dpi)  # Pin current page into reference pane
        time.sleep(0.35)
        smoke.click(hwnd, w - 302 * dpi, 121 * dpi)  # Reference pane, next page
        right = wait_for(proc, "reference page two", lambda _: marker(hwnd, dpi, "right"))
        left = wait_for(proc, "main page one", lambda _: marker(hwnd, dpi, "left"))
        for point, y in ((left, 155), (right, 190)):
            drag(hwnd, [point(235 + 10 * i, y + 4 * (6 - abs(6 - i))) for i in range(13)])
        smoke.click(hwnd, w - 148 * dpi, 24 * dpi)
        data = wait_for(proc, "saved PDF", lambda _: saved_pdf(proc.sample, original))
    else:
        data = proc.sample.read_bytes()
    with fitz.open(stream=data, filetype="pdf") as pdf:
        verify(pdf)
        if reopen:
            # Page one has no original content in this region. Look for the
            # saved stroke in the reopened application, independently of MuPDF.
            ink_region = (*point(228, 147), *point(363, 187))
            expected = pdf[0].get_pixmap(clip=fitz.Rect(228, 147, 363, 187))
            if min(expected.samples) < 225:

                def visible_ink(_):
                    area = smoke.capture(hwnd).crop(ink_region)
                    return any(low < 252 for low, high in area.getextrema())

                wait_for(proc, "saved ink visible after application restart", visible_ink)
    wg.PostMessage(hwnd, wc.WM_CLOSE, 0, 0)


def exercise_desktop(desktop, folder, source):
    make_sample(folder / smoke.SAMPLE_NAME)
    # Only the two launches of this test share the same temporary profile.
    for reopen in (False, True):
        with smoke.launch(desktop, folder, source) as proc:
            exercise(proc, reopen)


def run(source=False):
    smoke.run_private(exercise_desktop, source)
    print(
        "Source" if source else "Packaged",
        "reader: selected and highlighted text, drew on both panes,"
        " saved and reopened. Page 1 Highlight+Ink, page 2 Ink, page 3 unchanged.",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", action="store_true", help="Run main.py with isolated preferences")
    run(parser.parse_args().source)

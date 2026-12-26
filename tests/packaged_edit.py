"""Test inline Windows editing on a private desktop. Use --source before packaging."""

import argparse
import time

import pymupdf as fitz
from pypdf import PdfReader
import win32api
import win32con as wc
import win32event
import win32gui as wg
import win32process
from PIL import ImageChops

import packaged_smoke as smoke


ORIGINAL = "待审核稿"


def make_sample(path):
    with fitz.open() as pdf:
        page = pdf.new_page()
        page.insert_text((75, 100), ORIGINAL, fontname="china-s", fontsize=30, color=(0.08, 0.65, 0.21))
        page.insert_text((75, 160), "Keep this line", fontsize=17)
        pdf.new_page().insert_text((70, 80), "Another page")
        pdf.save(path)


def wait_for(proc, description, check, timeout=6):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if win32event.WaitForSingleObject(proc.handle, 0) == win32event.WAIT_OBJECT_0:
            raise AssertionError(f"Application exited while waiting for {description}")
        windows = smoke.get_windows(proc)
        if any("找回上次修改" in wg.GetWindowText(h) for h in windows):
            raise RuntimeError("Recovery pending. No recovery action taken.")
        value = check(windows)
        if value:
            return value
        time.sleep(0.045)
    raise AssertionError(f"Timed out waiting for {description}: {[wg.GetWindowText(h) for h in windows]}")


def find_title(windows):
    for hwnd in windows:
        if smoke.SAMPLE_NAME not in wg.GetWindowText(hwnd):
            continue
        if not wg.IsWindowVisible(hwnd):
            wg.ShowWindow(hwnd, wc.SW_SHOWNOACTIVATE)
        # Detect the green glyphs themselves, so fit-to-width, fit-to-page and
        # Windows DPI scaling all lead to a click inside the original text.
        img = smoke.capture(hwnd)
        # Exclude the tool row. A pen preset can also be green.
        top = round(106 * smoke.user.GetDpiForWindow(hwnd) / 96)
        r, g, b = img.crop((0, top, img.width, img.height)).split()
        marker = ImageChops.subtract(g, ImageChops.lighter(r, b)).point(lambda x: 255 if x > 64 else 0)
        rect = marker.getbbox()
        if rect and rect[2] - rect[0] > 25:
            x0, y0, x1, y1 = rect
            return hwnd, x0, x1, top + (y0 + y1) // 2


def send_key_event(hwnd, message, key, flags):
    # Qt can consume an already queued WM_CHAR with the preceding Delete.
    # Deliver in order to our own window, with no desktop-wide keyboard input.
    wg.SendMessageTimeout(hwnd, message, key, flags, wc.SMTO_ABORTIFHUNG, 4000)


def press_key(hwnd, key):
    flags = 1 | (win32api.MapVirtualKey(key, 0) << 16)
    if key in (wc.VK_HOME, wc.VK_DELETE):
        flags |= 1 << 24
    send_key_event(hwnd, wc.WM_KEYDOWN, key, flags)
    send_key_event(hwnd, wc.WM_KEYUP, key, flags | 0xC0000000)


def wait_for_inline(proc, hwnd, rect, visible):
    def matches(windows):
        if not wg.IsWindowEnabled(hwnd) or any("编辑原文" in wg.GetWindowText(h) for h in windows):
            raise AssertionError("Expected inline editing, but a modal window appeared")
        # The synthetic title is green. The inline editor adds a saturated blue
        # border, distinct from the faint dashed outline of editable text.
        red, _, blue = smoke.capture(hwnd).crop(rect).split()
        # Two adjacent dashed boxes may overlap after a partial replacement.
        blue_area = ImageChops.subtract(blue, red).point(lambda x: 255 if x > 149 else 0).getbbox()
        return bool(blue_area and blue_area[2] - blue_area[0] > 20) == visible

    wait_for(proc, "on-page editor" if visible else "inline editor to close", matches)


def verify_menu(proc, page, width, dpi):
    button_x = round(width - 28 * dpi)
    smoke.click(page, button_x, 24 * dpi)

    def popup(windows):
        for hwnd in windows:
            # The menu also has a separate Windows SysShadow window.
            if "QWindowPopup" in wg.GetClassName(hwnd) and wg.GetClientRect(hwnd)[3] > 120 * dpi:
                return hwnd

    menu = wait_for(proc, "top-right menu", popup)
    left, top, right, bottom = wg.GetWindowRect(menu)
    x0, y0 = wg.ScreenToClient(page, (left, top))
    x1, _ = wg.ScreenToClient(page, (right, bottom))
    wg.PostMessage(menu, wc.WM_CLOSE, 0, 0)
    wait_for(proc, "menu to close", lambda windows: menu not in windows)
    print(f"Window width {width}px, ellipsis x={button_x}, menu x={x0}..{x1}, y={y0}")
    assert x0 <= button_x <= x1 and abs(width - x1) <= 24 * dpi, "Menu is not anchored on the right"
    assert abs(y0) < 80 * dpi, "Menu is not next to the top toolbar"


def saved_pdf(sample, original):
    # Windows may briefly deny access while replacing the destination.
    # Retry only inside the existing bounded wait. Reopen and verify below.
    try:
        data = sample.read_bytes()
    except PermissionError:
        return False
    return data if data != original else False


def exercise(proc, case):
    sample = proc.sample
    original = sample.read_bytes()
    page, x0, x1, y = wait_for(proc, "rendered original text", find_title, timeout=15)
    dpi = smoke.user.GetDpiForWindow(page) / 96
    width = wg.GetClientRect(page)[2]
    verify_menu(proc, page, width, dpi)
    smoke.click(page, width - 227 * dpi, 24 * dpi)
    time.sleep(0.15)
    margin = round((x1 - x0) / len(ORIGINAL))
    region = (x0 - margin, y - margin, x1 + margin, y + margin)
    if case == "drag":
        replacement, expected = "签字", "待签字稿"
        for n in range(11):
            pos = (y << 16) | round(x0 + (x1 - x0) * (0.3 + n * 0.04))
            wg.PostMessage(page, wc.WM_LBUTTONDOWN if n == 0 else wc.WM_MOUSEMOVE, wc.MK_LBUTTON, pos)
            time.sleep(0.015)
        wg.PostMessage(page, wc.WM_LBUTTONUP, 0, pos)
    else:
        smoke.click(page, (x0 + x1) // 2, y)
    wait_for_inline(proc, page, region, True)
    if case == "caret":
        # The glyph midpoint is between 审 and 核. This can only work if a
        # click puts the caret there without selecting the entire sentence.
        press_key(page, wc.VK_DELETE)
        replacement, expected = "定", "待审定稿"
    elif case == "line":
        send_key_event(page, wc.WM_CHAR, ord("错"), 1)
        press_key(page, wc.VK_ESCAPE)
        wait_for_inline(proc, page, region, False)
        assert sample.read_bytes() == original
        smoke.click(page, (x0 + x1) // 2, y)
        wait_for_inline(proc, page, region, True)
        press_key(page, wc.VK_HOME)
        for _ in ORIGINAL:
            press_key(page, wc.VK_DELETE)
        replacement = expected = "正式文件"
    for char in replacement:
        send_key_event(page, wc.WM_CHAR, ord(char), 1)
    press_key(page, wc.VK_RETURN)
    # Save also commits a live editor. Check Enter closed it before clicking.
    wait_for_inline(proc, page, region, False)
    smoke.click(page, width - 148 * dpi, 24 * dpi)
    wait_for(proc, "saved PDF", lambda _: saved_pdf(sample, original))
    wg.PostMessage(page, wc.WM_CLOSE, 0, 0)
    assert win32event.WaitForSingleObject(proc.handle, 5000) == win32event.WAIT_OBJECT_0
    assert win32process.GetExitCodeProcess(proc.handle) == 0
    with fitz.open(sample) as saved, fitz.open(stream=original, filetype="pdf") as before:
        assert len(saved) == 2
        page = saved[0]
        assert sorted(page.get_text().splitlines()) == sorted([expected, "Keep this line"]), repr(
            page.get_text()
        )
        assert page.search_for(expected) and not page.search_for(ORIGINAL)
        if case == "drag":
            assert abs(page.search_for("稿")[0].x0 - before[0].search_for("稿")[0].x0) < 0.1
        assert expected in PdfReader(sample).pages[0].extract_text()
        assert not saved.page_annot_xrefs(0)
        assert saved[1].get_text().strip() == "Another page"
        clip = fitz.Rect(60, 50, 250, 115)
        pixels = page.get_pixmap(clip=clip).samples
        assert min(pixels) < 180 and pixels != before[0].get_pixmap(clip=clip).samples
    print(f"Inline {case}: verified visible and searchable replacement in both PDF readers.")


def exercise_desktop(desktop, folder, source):
    for case in ("caret", "line", "drag"):
        work = folder / case
        work.mkdir()
        make_sample(work / smoke.SAMPLE_NAME)
        with smoke.launch(desktop, work, source) as proc:
            exercise(proc, case)


def run(source=False):
    smoke.run_private(exercise_desktop, source)
    print("Windows editor: menu, click-to-edit, selection, save and reopen checks passed.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", action="store_true", help="Run main.py with temporary preferences.")
    run(parser.parse_args().source)

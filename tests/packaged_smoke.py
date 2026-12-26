"""Real Windows PDF smoke checks, isolated from the user's desktop and settings."""

import argparse
import ctypes
import io
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import pymupdf as f
import win32api
import win32con as wc
import win32event
import win32gui as wg
import win32process
import win32service
import win32ui
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from diagnostics import VERSION
from style import BRAND

APP = ROOT / "dist" / "releases" / VERSION / BRAND / f"{BRAND}.exe"
SAMPLE_NAME = "试读.pdf"
user = ctypes.windll.user32


def command_args(source, sample):
    if not source:
        if not APP.is_file():
            raise FileNotFoundError(f"Build {BRAND} {VERSION} first: {APP}")
        return [str(APP), str(sample)]
    # Avoid the venv redirector: our process handle must own the inspected windows.
    interpreter = Path(sys._base_executable).with_name("pythonw.exe")
    bootstrap = """
import runpy, site, sys
from pathlib import Path
root = Path(sys.argv.pop(1))
site.addsitedir(sys.argv.pop(1))
sys.path.insert(0, str(root))
runpy.run_path(str(root / "main.py"), run_name="__main__")
"""
    packages = Path(sys.prefix) / "Lib" / "site-packages"
    return [str(interpreter), "-B", "-c", bootstrap, str(ROOT), str(packages), str(sample)]


@contextmanager
def launch(desktop, folder, source):
    sample = folder / SAMPLE_NAME
    profile = folder / "profile"
    profile.mkdir(exist_ok=True)
    env = {**os.environ, "INKSTONE_TEST_PROFILE": str(profile)}
    args = command_args(source, sample)
    info = win32process.STARTUPINFO()
    info.lpDesktop = desktop
    handle, thread, pid, _ = win32process.CreateProcess(
        args[0],
        subprocess.list2cmdline(args),
        None,
        None,
        False,
        wc.CREATE_UNICODE_ENVIRONMENT,
        env,
        str(folder),
        info,
    )
    thread.Close()
    try:
        yield SimpleNamespace(pid=pid, handle=handle, sample=sample)
        assert win32event.WaitForSingleObject(handle, 5000) == win32event.WAIT_OBJECT_0
        assert win32process.GetExitCodeProcess(handle) == 0
        assert (profile / "InkstoneTest" / "InkstonePDF.ini").is_file(), "Isolated profile not written"
    finally:
        if win32event.WaitForSingleObject(handle, 0) == win32event.WAIT_TIMEOUT:
            win32api.TerminateProcess(handle, 1)
            win32event.WaitForSingleObject(handle, 3000)
        handle.Close()


def run_private(test, source):
    """Use a fresh thread on a private desktop. Never switch the input desktop."""
    user.SetProcessDPIAware()
    name = f"InkstoneTest-{os.getpid()}"
    access = (
        wc.DESKTOP_CREATEWINDOW
        | wc.DESKTOP_CREATEMENU
        | wc.DESKTOP_ENUMERATE
        | wc.DESKTOP_READOBJECTS
        | wc.DESKTOP_WRITEOBJECTS
    )
    desktop = win32service.CreateDesktop(name, 0, access, None)

    def exercise():
        desktop.SetThreadDesktop()
        with TemporaryDirectory(prefix="InkstoneTest-") as folder:
            test(name, Path(folder), source)

    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(exercise).result()
    finally:
        desktop.CloseDesktop()


def get_windows(proc):
    wins = []

    def check(h, _):
        if win32process.GetWindowThreadProcessId(h)[1] == proc.pid and (
            wg.IsWindowVisible(h) or SAMPLE_NAME in wg.GetWindowText(h)
        ):
            wins.append(h)

    wg.EnumWindows(check, None)
    return wins


def capture(hwnd):
    _, _, w, h = wg.GetClientRect(hwnd)
    dc = wg.GetWindowDC(hwnd)
    src = win32ui.CreateDCFromHandle(dc)
    dst = src.CreateCompatibleDC()
    bmp = win32ui.CreateBitmap()
    bmp.CreateCompatibleBitmap(src, w, h)
    old = dst.SelectObject(bmp)
    try:
        user.PrintWindow(hwnd, dst.GetSafeHdc(), 3)
        return Image.frombuffer("RGB", (w, h), bmp.GetBitmapBits(True), "raw", "BGRX", 0, 1)
    finally:
        dst.SelectObject(old)
        wg.DeleteObject(bmp.GetHandle())
        dst.DeleteDC()
        src.DeleteDC()
        wg.ReleaseDC(hwnd, dc)


def click(hwnd, x, y):
    pos = int(y) * 65536 + int(x)
    wg.PostMessage(hwnd, wc.WM_LBUTTONDOWN, wc.MK_LBUTTON, pos)
    wg.PostMessage(hwnd, wc.WM_LBUTTONUP, 0, pos)


def draw_and_save(hwnd, w, h, dpi, sample):
    # The first tool on a newly opened PDF is the pen. Post a V-shaped
    # stroke directly to our process without moving the user's cursor.
    for i in range(17):
        x = round(w * (0.46 + i * 0.008))
        y = round(h * (0.64 - abs(i - 8) * 0.008))
        pos = (y << 16) | x
        wg.PostMessage(hwnd, wc.WM_MOUSEMOVE, wc.MK_LBUTTON if i else 0, pos)
        if not i:
            wg.PostMessage(hwnd, wc.WM_LBUTTONDOWN, wc.MK_LBUTTON, pos)
        time.sleep(0.012)
    wg.PostMessage(hwnd, wc.WM_LBUTTONUP, 0, pos)
    time.sleep(0.1)
    click(hwnd, w - 148 * dpi, 24 * dpi)  # Save in the top row
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        time.sleep(0.08)
        # Open from an immutable snapshot so Windows can atomically replace
        # the output while this test is checking whether Save has completed.
        with f.open(stream=sample.read_bytes(), filetype="pdf") as pdf:
            if not pdf.page_annot_xrefs(0):
                continue
            assert len(pdf) == 15 and "INKSTONE PDF" in pdf[0].get_text()
            page = pdf[0]
            (line,) = page.annots()
            assert line.type[1] == "Ink"
            (stroke,) = line.vertices
            assert len(stroke) >= 3 and stroke[-1][0] - stroke[0][0] > 20
            assert max(y for x, y in stroke) - max(stroke[0][1], stroke[-1][1]) > 5
            assert line.get_pixmap().samples
            return len(stroke)
    raise RuntimeError("No native ink annotation was saved")


def verify_ocr(proc, tools, page, w, dpi):
    def confirm(title):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            windows = get_windows(proc)
            for hwnd in windows:
                if title in wg.GetWindowText(hwnd):
                    time.sleep(0.2)
                    wg.PostMessage(hwnd, wc.WM_KEYDOWN, wc.VK_RETURN, 0)
                    wg.PostMessage(hwnd, wc.WM_KEYUP, wc.VK_RETURN, 0)
                    return
            time.sleep(0.06)
        raise AssertionError((title, [wg.GetWindowText(x) for x in windows]))

    with f.open(stream=proc.sample.read_bytes(), filetype="pdf") as original:
        assert not original[0].search_for("document preview")
        visible = original[0].get_pixmap().samples
    click(tools, 590 * dpi, 302 * dpi)
    confirm("识别扫描件文字")
    confirm("识别完成")
    time.sleep(0.25)
    click(page, w - 148 * dpi, 24 * dpi)
    for _ in range(50):
        time.sleep(0.1)
        with f.open(stream=proc.sample.read_bytes(), filetype="pdf") as result:
            if not result[0].search_for("document preview"):
                continue
            assert "手写笔记" in "".join(result[0].get_text().split())
            assert result[0].get_pixmap().samples == visible
            assert result.page_annot_xrefs(0)
            print("OCR: searchable Chinese and English, original pixels and ink preserved")
            return
    raise AssertionError("OCR result not saved")


def verify_library(page, w, h, dpi):
    def wait_for_title(title):
        # Saving OCR and refreshing the home list finish asynchronously.
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            if wg.GetWindowText(page) == title:
                return
            time.sleep(0.05)
        raise AssertionError(f"Expected {title!r}, got {wg.GetWindowText(page)!r}")

    document_title = wg.GetWindowText(page)
    assert SAMPLE_NAME in document_title and BRAND in document_title
    click(page, 28 * dpi, 79 * dpi)
    wait_for_title(BRAND)
    if w / dpi >= 940 and h / dpi >= 650:
        click(page, 413 * dpi, 177 * dpi)
        time.sleep(0.2)
        click(page, 233 * dpi, 311 * dpi)
        for _ in range(25):
            time.sleep(0.08)
            img = capture(page)
            sample = img.crop((w - int(275 * dpi), int(230 * dpi), w, h - int(100 * dpi)))
            if any(
                g > 135 and g - r > 70 and g - b > 52
                for r, g, b in sample.resize((96, 110)).get_flattened_data()
            ):
                break
        else:
            raise AssertionError("The file preview did not show the sample page")
        print("Windows file manager: switched to the open files list and verified the page preview")
    click(page, 240 * dpi, 23 * dpi)
    wait_for_title(document_title)


def exercise_desktop(desktop, folder, source):
    with f.open() as d:
        p = d.new_page()
        p.draw_rect((105, 42, 480, 160), color=None, fill=(0.1, 0.64, 0.23))
        p.insert_text((155, 109), "INKSTONE PDF", fontsize=35, color=(1, 1, 1))
        scan = Image.new("RGB", (1600, 800), "white")
        pen = ImageDraw.Draw(scan)
        pen.text(
            (60, 100), "Inkstone document preview", font=ImageFont.truetype("arial.ttf", 80), fill="black"
        )
        pen.text((60, 300), "文献阅读与手写笔记", font=ImageFont.truetype("msyh.ttc", 84), fill="black")
        stream = io.BytesIO()
        scan.save(stream, "PNG")
        p.insert_image((0, 260, 580, 550), stream=stream.getvalue())
        for i in range(14):
            d.new_page().insert_text((65, 70), "Test page %d" % (i + 2))
        d.save(folder / SAMPLE_NAME)
    t0 = time.perf_counter()
    with launch(desktop, folder, source) as proc:
        page = None
        while time.perf_counter() - t0 < 15:
            wins = get_windows(proc)
            if win32event.WaitForSingleObject(proc.handle, 0) == win32event.WAIT_OBJECT_0:
                code = win32process.GetExitCodeProcess(proc.handle)
                raise RuntimeError(f"Application exited prematurely, code {code}")
            for hwnd in wins:
                caption = wg.GetWindowText(hwnd)
                if SAMPLE_NAME in caption:
                    if not wg.IsWindowVisible(hwnd):
                        wg.ShowWindow(hwnd, wc.SW_SHOWNOACTIVATE)
                    page = hwnd
                    break
            if page:
                image = capture(page)
                if any(
                    g > 135 and g - r > 70 and g - b > 52
                    for r, g, b in image.resize((72, 60)).get_flattened_data()
                ):
                    break
            time.sleep(0.018)
        else:
            for i, h in enumerate(get_windows(proc)):
                capture(h).save(folder / f"error{i}.png")
            raise RuntimeError([wg.GetWindowText(h) for h in get_windows(proc)])
        shown = time.perf_counter() - t0
        image.thumbnail((1150, 850))
        image.save(folder / "first.png")
        dpi = user.GetDpiForWindow(page) / 96
        w, h = wg.GetClientRect(page)[2:]
        samples = draw_and_save(page, w, h, dpi, proc.sample)
        print(f"PDF visibly rendered after {shown:.3f}s, verified saved Ink stroke ({samples} points)")
        wg.PostMessage(page, wc.WM_KEYDOWN, ord("E"), 0)
        wg.PostMessage(page, wc.WM_KEYUP, ord("E"), 0)
        time.sleep(0.05)
        click(page, w - 59 * dpi, 75 * dpi)
        for _ in range(50):
            tools = [x for x in get_windows(proc) if "全部工具" in wg.GetWindowText(x)]
            if tools:
                break
            time.sleep(0.03)
        assert tools, "Tools dialog did not open"
        for _ in range(40):
            time.sleep(0.055)
            img = capture(tools[0])
            if any(r - g > 50 and r - b > 50 for r, g, b in img.resize((480, 480)).get_flattened_data()):
                break
        else:
            raise AssertionError("Tools dialog did not finish rendering")
        img.thumbnail((760, 730))
        img.save(folder / "tools.png")
        print("Windows tools dialog responding")
        verify_ocr(proc, tools[0], page, w, dpi)
        verify_library(page, w, h, dpi)
        time.sleep(0.16)
        wg.PostMessage(page, wc.WM_CLOSE, 0, 0)


def run(source=False):
    run_private(exercise_desktop, source)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", action="store_true", help="Run main.py with isolated preferences")
    run(parser.parse_args().source)

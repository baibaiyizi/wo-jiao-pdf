"""Build an offline Windows folder with local OCR, Qt and the application icon."""

from importlib import metadata
import hashlib
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import shutil
import subprocess
import sys
import os

from PIL import Image
from PyInstaller.utils.win32.winmanifest import create_application_manifest
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer
from diagnostics import VERSION
from style import BRAND, LOGO_SIZES

ROOT = Path(__file__).resolve().parent
RELEASE = ROOT / "dist" / "releases" / VERSION
OUT = RELEASE / BRAND
DOCUMENTS = {
    "docs/guide.md": "README.md",
    "NOTICE.md": "NOTICE.md",
    "SOURCES.md": "SOURCES.md",
    "LICENSE": "LICENSE",
}


def collect_notices(out):
    """Collect license texts from the build environment and local source files."""
    info = out / "licenses"
    info.mkdir(parents=True, exist_ok=True)
    versions = [f"Python {sys.version.split()[0]}"]
    for name in (
        "pymupdf",
        "pypdf",
        "PySide6_Essentials",
        "shiboken6",
        "pillow",
        "python-docx",
        "lxml",
        "openpyxl",
        "pywin32",
        "et-xmlfile",
        "numpy",
        "networkx",
        "python-pptx",
        "xlsxwriter",
        "typing-extensions",
        "psutil",
        "PyYAML",
        "pyinstaller",
        "pyinstaller-hooks-contrib",
    ):
        dist = metadata.distribution(name)
        versions.append(f"{dist.name} {dist.version}")
        copied = False
        for f in dist.files or []:
            if len(f.parts) < 2 or not f.parts[0].endswith(".dist-info"):
                continue
            # Preserve subdirectories. NumPy and pywin32 each ship multiple LICENSE files.
            if f.parts[1] == "licenses":
                rel = f.parts[2:]
            elif f.name.lower().startswith(("copying", "licence", "license", "notice")):
                rel = f.parts[1:]
            else:
                continue
            dst = info / name / Path(*rel)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(f.locate(), dst)
            copied = True
        if not copied:
            raise RuntimeError(f"No license text found for {name} {dist.version}")
    (info / "versions.txt").write_text("\n".join(versions) + "\n", encoding="utf-8")
    shutil.copyfile(Path(sys.base_prefix) / "LICENSE.txt", info / "Python.txt")
    shutil.copyfile(ROOT / "icons" / "LICENSE-Lucide", info / "LICENSE-Lucide")
    shutil.copyfile(ROOT / "tessdata" / "LICENSE", info / "LICENSE-tessdata_fast")
    shutil.copytree(ROOT / "third_party", info, dirs_exist_ok=True)
    for source, target in DOCUMENTS.items():
        shutil.copyfile(ROOT / source, out / target)


def write_version(path):
    components = (*map(int, VERSION.split(".")), 0)
    path.write_text(
        f"""VSVersionInfo(
        ffi=FixedFileInfo(filevers={components}, prodvers={components}, flags=0, OS=0x40004, fileType=1),
        kids=[StringFileInfo([StringTable('080404B0', [
            StringStruct('FileDescription', '{BRAND}'),
            StringStruct('FileVersion', '{VERSION}'),
            StringStruct('OriginalFilename', '{BRAND}.exe'),
            StringStruct('ProductName', '{BRAND}'),
            StringStruct('ProductVersion', '{VERSION}')
        ])]), VarFileInfo([VarStruct('Translation', [2052, 1200])])])""",
        encoding="utf-8",
    )


def write_icon(path):
    art = QSvgRenderer(str(ROOT / "icons/logo.svg"))
    if not art.isValid():
        raise ValueError("Invalid logo.svg")
    frames = []
    for n in LOGO_SIZES:
        surface = QImage(n, n, QImage.Format_RGBA8888)
        surface.fill(0)
        painter = QPainter(surface)
        art.render(painter)
        painter.end()
        frames.append(Image.frombytes("RGBA", (n, n), surface.constBits()))
    frames[-1].save(path, sizes=[im.size for im in frames], append_images=frames[:-1])


def build():
    os.chdir(ROOT)
    build_dir = ROOT / "build"
    out = OUT
    if out.resolve() != out or build_dir.resolve() != build_dir:
        raise ValueError("Unexpected output path")
    if out.exists():
        raise FileExistsError(f"已有同版本程序，构建已停止，未覆盖 {out}")
    build_dir.mkdir(exist_ok=True)
    write_version(build_dir / "version.txt")
    app_icon = build_dir / f"{BRAND}.ico"
    write_icon(app_icon)
    # Tesseract opens language data through narrow Windows paths passed as UTF-8.
    manifest = build_dir / "app.manifest"
    manifest.write_bytes(
        create_application_manifest().replace(
            b"</windowsSettings>",
            b'<activeCodePage xmlns="http://schemas.microsoft.com/SMI/2019/WindowsSettings">'
            b"UTF-8</activeCodePage></windowsSettings>",
        )
    )
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--name",
        BRAND,
        "--onedir",
        "--noconsole",
        "--version-file",
        str(build_dir / "version.txt"),
        "--manifest",
        str(manifest),
        "--specpath",
        str(build_dir),
        "--distpath",
        str(out.parent),
        "--workpath",
        str(build_dir),
        "--icon",
        str(app_icon),
        "--noupx",
        "--additional-hooks-dir",
        str(ROOT / "hooks"),
        "--add-data",
        str(ROOT / "icons") + ";icons",
        "--add-data",
        str(ROOT / "tessdata") + ";tessdata",
    ]
    for mod in (
        "docx",
        "openpyxl",
        "pptx",
        "win32com.client",
        "pythoncom",
        "pywintypes",
        "pymupdf._extra",
        "pymupdf._mupdf",
    ):
        cmd.extend(["--hidden-import", mod])
    for pkg in ("docx", "pptx"):
        cmd.extend(["--collect-data", pkg])
    for pkg in (
        "pytest",
        "tkinter",
        "unittest.mock",
        "PySide6.QtQuick",
        "PySide6.QtQml",
        "pymupdf4llm",
        "pymupdf.layout",
        "pymupdf_layout",
        "onnxruntime",
        "scipy",
        "matplotlib",
        "pandas",
        "IPython",
    ):
        cmd.extend(["--exclude-module", pkg])
    subprocess.run([*cmd, str(ROOT / "main.py")], check=True)
    collect_notices(out)


def package():
    for rel in (
        f"{BRAND}.exe",
        "licenses/versions.txt",
        "_internal/tessdata/chi_sim.traineddata",
        "_internal/tessdata/eng.traineddata",
    ):
        if not (OUT / rel).is_file():
            raise FileNotFoundError(rel)
    for src, dest in DOCUMENTS.items():
        if (OUT / dest).read_bytes() != (ROOT / src).read_bytes():
            raise ValueError(f"Release file differs from source: {src}")
    source = [
        ROOT / name
        for name in ("requirements.txt", ".gitignore", "LICENSE", "README.md", "NOTICE.md", "SOURCES.md")
    ]
    for pattern in (
        "*.py",
        "docs/*.md",
        "docs/press/*.png",
        "tests/*.py",
        "hooks/*.py",
        "tessdata/**/*",
        "icons/**/*",
        "third_party/**/*",
    ):
        source.extend(ROOT.glob(pattern))
    hashes = []
    for name, base, files in (("Windows-x64", OUT, OUT.rglob("*")), ("Source", ROOT, source)):
        archive = RELEASE / f"{BRAND}-{name}.zip"
        with ZipFile(archive, "x", ZIP_DEFLATED) as z:
            for file in sorted(files):
                if file.is_file():
                    if file.resolve() != file:
                        raise ValueError(f"Unexpected link: {file}")
                    z.write(file, Path(BRAND) / file.relative_to(base))
        with ZipFile(archive) as z:
            if z.testzip() is not None:
                raise OSError(f"Damaged package: {name}")
        with archive.open("rb") as data:
            hashes.append(f"{hashlib.file_digest(data, 'sha256').hexdigest()}  {archive.name}\n")
    (RELEASE / "SHA256SUMS.txt").write_text("".join(hashes), encoding="utf-8")
    print("".join(hashes))


if __name__ == "__main__":
    if sys.argv[1:] == ["--package"]:
        package()
    elif not sys.argv[1:]:
        build()
    else:
        raise SystemExit("Usage: python build.py [--package]")

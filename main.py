"""Windows entry point. PDF files may also be opened with Open with / drag & drop."""

if __name__ == "__main__":
    import multiprocessing

    multiprocessing.freeze_support()

import os
import sys
import traceback

from PySide6.QtCore import Qt, QTranslator, QLibraryInfo, QTimer, QSettings
from PySide6.QtWidgets import QApplication, QMessageBox

from style import install_style, BRAND
from window import Window
from diagnostics import VERSION, record_error


def main():
    QApplication.setAttribute(Qt.AA_CompressHighFrequencyEvents, False)
    QApplication.setAttribute(Qt.AA_CompressTabletEvents, False)
    app = QApplication(sys.argv[:1])
    profile = os.environ.get("INKSTONE_TEST_PROFILE")
    if profile:
        QSettings.setDefaultFormat(QSettings.IniFormat)
        QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, profile)
    app.setOrganizationName("InkstoneTest" if profile else "Inkstone")
    app.setApplicationName("InkstonePDF")
    app.setApplicationVersion(VERSION)
    app.setApplicationDisplayName(BRAND)
    translator = QTranslator()
    if translator.load("qtbase_zh_CN", QLibraryInfo.path(QLibraryInfo.TranslationsPath)):
        app.installTranslator(translator)
    install_style(app)

    def display_error(kind, exc, tb):
        if sys.stderr:
            traceback.print_exception(kind, exc, tb)
        record_error("程序异常", exc)
        QMessageBox.warning(app.activeWindow(), "操作未完成", str(exc) or kind.__name__)

    sys.excepthook = display_error
    win = Window()
    if profile:
        from pathlib import Path

        win.recovery.directory = Path(profile) / "Recovery"
    available = win.screen().availableGeometry()
    win.resize(min(1260, int(0.92 * available.width())), min(900, int(0.90 * available.height())))
    win.show()
    for path in sys.argv[1:]:
        if path.lower().endswith(".pdf"):
            win.open_file(path)
    QTimer.singleShot(150, win.startup)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())

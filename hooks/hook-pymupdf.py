"""Bundle the PDF runtime without C++ development files or unused layout models."""

from PyInstaller.utils.hooks import collect_data_files

datas = collect_data_files("pymupdf", excludes=["layout", "mupdf-devel"])

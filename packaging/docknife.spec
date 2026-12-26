# Build with:  pyinstaller packaging/docknife.spec
from pathlib import Path

ROOT = Path(SPECPATH).parent

# Not used by the app. PyMuPDF and Qt would otherwise drag these in.
UNUSED = [
    "numpy", "pandas", "matplotlib", "tkinter", "pytest", "reportlab", "onnxruntime", "networkx",
    "pymupdf4llm", "pymupdf.layout", "pymupdf_fonts", "setuptools",
    "PySide6.QtNetwork", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtOpenGL", "PySide6.QtTest",
]  # fmt: skip
UNUSED_FILES = (
    "qt6quick", "qt6qml", "qt6pdf", "qt6virtualkeyboard", "qt6network", "qt6opengl", "opengl32sw",
    "d3dcompiler", "libqt6quick", "libqt6qml", "libqt6pdf", "libqt6virtualkeyboard", "/translations/",
    # AI layout models, headers and codecs the app never loads.
    "pymupdf/layout/", "pymupdf/mupdf-devel", "pil/_avif", "qdirect2d",
    # Part of Windows 10 and later.
    "ucrtbase.dll", "api-ms-win-",
    "plugins/tls", "plugins/networkinformation", "qpdf.dll", "platforminputcontexts",
)  # fmt: skip


COMPONENTS = ["PyMuPDF", "pypdfium2", "pikepdf", "Pillow", "lxml", "platformdirs",
              "packaging", "pyinstaller"]  # fmt: skip


def licence_files():
    from importlib import metadata

    for f in (ROOT / "packaging" / "licenses").iterdir():  # Qt (LGPL, builds on the GPL) and Python
        yield str(f), "licenses"
    for name in COMPONENTS:
        for f in metadata.files(name) or []:
            # Only the files in the package's own metadata folder.
            if ".dist-info" in str(f) and any(w in str(f).lower() for w in ("licen", "copying", "affero")):
                if f.locate().is_file():
                    yield str(f.locate()), f"licenses/{name}"


def wanted(entry):
    name = entry[0].replace("\\", "/").lower()
    return not any(part in name for part in UNUSED_FILES)


a = Analysis(
    [str(ROOT / "packaging" / "launch.py")],
    pathex=[str(ROOT)],
    datas=[(str(p), "docknife/tessdata") for p in (ROOT / "docknife" / "tessdata").glob("*.traineddata")]
    + [(str(ROOT / "LICENSE"), "."), (str(ROOT / "THIRD-PARTY.md"), ".")]
    + list(licence_files()),
    hiddenimports=["PySide6.QtSvg"],
    excludes=UNUSED,
)
a.binaries = [b for b in a.binaries if wanted(b)]
a.datas = [d for d in a.datas if wanted(d)]
exe = EXE(
    PYZ(a.pure),
    a.scripts,
    exclude_binaries=True,
    name="DocKnife",
    icon=str(ROOT / "packaging" / "docknife.ico"),
    console=False,
    upx=False,
)
COLLECT(exe, a.binaries, a.datas, name="DocKnife", upx=False)

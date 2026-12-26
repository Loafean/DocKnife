# Android wheels

DocKnife's engine is plain Python, but three of its dependencies contain C or
C++ code and have no Android builds on PyPI: **Pillow**, **pikepdf** (with
qpdf) and **PyMuPDF** (with MuPDF and Tesseract). pypdfium2 and numpy publish
Android wheels already.

`.github/workflows/android-wheels.yml` builds the three with
[cibuildwheel](https://cibuildwheel.pypa.io/en/stable/platforms/#android) for
Python 3.13 on `arm64_v8a` (phones) and `x86_64` (the emulator), and runs
DocKnife's engine tests (everything except the Qt UI tests) on an Android
emulator.

| File | Does |
| --- | --- |
| `build-native-deps.sh` | Builds static libjpeg-turbo and qpdf with the NDK, for Pillow and pikepdf |
| `pillow.toml`, `pikepdf.toml`, `pymupdf.toml` | cibuildwheel settings per package |
| `android_smoke.py` | Short checks per library, including OCR with the bundled tessdata |
| `fetch-sdist.py` | Downloads a source release from PyPI |

The jobs run in order (Pillow, then pikepdf, then PyMuPDF) because each one's
tests install the wheels built before it.

pikepdf is built without its `lxml` requirement: lxml is only imported for
editing XMP metadata, which DocKnife doesn't do, and it has no Android build.

Status: all four engine libraries build for x86_64 and arm64_v8a (pypdfium2 has its own arm64 wheel on PyPI), and the DocKnife engine tests run on the x86_64 emulator.

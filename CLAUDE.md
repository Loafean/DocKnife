# Project notes

Background for anyone (person or AI assistant) picking up work on DocKnife. README.md has the user-facing documentation; this file explains how the app came about, why it works the way it does, and what is still open.

## Goals

1. A standalone, open-source desktop tool for arranging PDF pages, in the spirit of PDF Arranger.
2. Redact configured text: names, numbers or patterns. The list of rules is remembered between runs.
3. Redaction removes the text from the file. It never just lays a black box over it.
4. Its own app icon in the taskbar and title bar.

## Status: version 0.3.0

- Done: arranging, rules (saved in the user's config folder as `settings.json`), groups of rules that switch on and off as one, live match preview, hand-drawn boxes, OCR for scans, redacted and plain export, single-page export, the icon, a Windows build made with PyInstaller.
- 125 tests pass on Linux; 105 of them were also run natively on Windows 11 (Python 3.13, PyMuPDF 1.28.2). The engine tests also pass on an Android emulator in CI.
- Android app in `android/` (see its README): same engine through Chaquopy, Kotlin/Compose interface, updates itself from GitHub releases.
- Not yet tried by hand on real-world PDFs (scanner-app scans, Word exports, bank statements).
- Not in the app: editing document properties, page scaling, signing or encrypting output, a macOS/Linux package, a code-signed `.exe` (Windows SmartScreen will warn).

## Open decisions

- **Licence:** AGPL-3.0-or-later is forced by PyMuPDF. A more permissive licence means replacing PyMuPDF.
- **Name:** "DocKnife", with the line "Redact and arrange PDFs". A quick search found no app with that name; not a trademark check.
- **Icon colour:** teal chosen; pink was the runner-up.

## Layout

| File | Does |
| --- | --- |
| `docknife/rules.py` | Rule and RuleGroup dataclasses, presets (e-mail, IBAN, Dutch phone, postcode, BSN), compiling to regex: dash/quote families, hyphenated line breaks, "ignore spacing", plain letters also match accented ones |
| `docknife/textmap.py` | Reads a page as glyphs with positions; several readings (stored order, visual order, with and without ActualText); loose TeX accents attached to their letter; finds hits and builds thin "core" strips for removal |
| `docknife/second_reader.py` | The same search with PDFium (pypdfium2), used when finding and when verifying |
| `docknife/source.py` | Opens PDFs and images; drops encryption, hidden OCG layers, rotation and crop into "base space"; imports unapplied Redact annotations as boxes; caches hits; judges pages as text, pictures, scan or garbled; OCR |
| `docknife/ink.py` | Grows boxes on scans until their edges are free of ink, so letter tips don't show |
| `docknife/export.py` | Assembles pages, redacts, sanitizes, verifies, falls back to a blacked-out picture per page; atomic file write |
| `docknife/api.py` | What both apps call: a `Session` with rules, page searching, page kinds, OCR, export checks and the export report text; page geometry as plain numbers. Logic that isn't about drawing goes here, not in a UI, so desktop and Android stay the same. Must not import Qt (a test checks) |
| `docknife/workspace.py` | Page list (immutable `PageItem`s) and undo/redo |
| `docknife/settings.py` | Saves rules and window state; keeps an unreadable settings file aside instead of overwriting it |
| `docknife/ui/` | Qt window: thumbnail grid with drag and drop, rules panel, page viewer for drawing boxes, crop dialog, app icon |
| `packaging/` | PyInstaller spec, `make_icon.py` (writes `docknife.ico` from `ui/app_icon.py`), licence texts |

Coordinates everywhere are "base space": points from the top-left of the unrotated media box. Rotation and crop are put back only on export.

## How redaction works, and why

1. **Remove.** Pictures and drawings first with full boxes (`PDF_REDACT_IMAGE_PIXELS`, line art removed only if fully covered). Then text with thin strips through the middle of each line, because glyph boxes overlap and full boxes delete neighbouring letters and lines. Repeated with ever larger rectangles (insets 0.35, 0.15, 0) until neither engine finds the text.
2. **Sanitize** with pikepdf: only `Pages` and `Outlines` stay in the catalog; Info, XMP, attachments, scripts, structure tree, AcroForm, PieceInfo, thumbnails, ActualText/Alt (also inside content streams and property lists), non-link annotations and JPEG EXIF/XMP are removed. Comments and form fields are baked into the page first, so they can be redacted. Links and bookmarks that match a rule go.
3. **Verify** the finished bytes with MuPDF and PDFium: no rule matches, no text under a hand-drawn box, no leftover metadata, no rule match in any string in the file.
4. **Compare** each changed page before and after at 100 dpi, outside the boxes plus a 3 px margin. More than 100 changed pixels means the engine damaged the page (measured: good pages at most 46, damaged ones over 1,700). Such pages, pages that fail verification and pages where a box half-covers a curved drawing are rebuilt from the untouched original as a 200 dpi picture with the boxes painted in.
5. Nothing is written unless verification passes. A redacted export can't overwrite an open source file.

## Things that bit us, keep them in mind

- **PyMuPDF 2.x has a bug**: after removing a word it shifts the following text in TJ arrays, as written by Word and LibreOffice. Pinned to `<2`. `test_text_behind_a_removed_word_stays_put` shows when it is fixed. Still broken in 2.3 (checked December 2026); the app's page comparison catches it and falls back to a picture, so it fails safe but loses selectable text.
- MuPDF alone missed text in a TeX file (OT1 fonts), which PDFium and poppler read fine. That is why there is a second reader.
- `PageGrid` uses ListMode with wrapping, not IconMode, so the model keeps control of the order.
- `QPen(..., cap=...)` as a keyword crashes inside paint events, and Qt swallows the error. A test fixture turns such errors into failures.
- Tesseract on Windows can't open a tessdata path with accents (`C:\Users\José`). OCR changes directory first.
- The OCR text layer of a scan is often a few points off. `ink.py` exists because of that.
- A rule is in force when it is on and its group is not off. Always go through `Settings.active_rules()`; `rule.enabled` alone says too little. When in doubt (unknown group, damaged setting) a rule counts as on, because redacting too little is the worse mistake. Older versions ignore groups, so they redact more, not less.
- Delete and Ctrl+V are widget-scoped shortcuts, so typing in the rule field doesn't delete pages.
- Starting the app for a test uses the real `settings.json` and saves it on close. Point it at a separate settings file when testing on a machine where the app is in real use.

- The Android app ID and Kotlin package are `app.breadknife`, and the signing key's alias is `breadknife`: the app's earlier name. Don't change them. Android sees another ID as another app, so installed copies would stop updating and lose their rules.

## Develop on Windows

```
py -3.13 -m venv .venv
.venv\Scripts\activate
pip install -e .[dev]
pytest
python -m docknife
```

Optional: poppler's `pdftotext` and `qpdf` on PATH make the tests judge with more engines; without them the tests use PDFium only.

Build: `pyinstaller packaging/docknife.spec`, result in `dist\DocKnife`. After changing the icon drawing: `python packaging/make_icon.py` (a test fails if you forget).

Release: raising `__version__` in `docknife/__init__.py` on main makes `.github/workflows/release.yml` publish the signed APK and the Windows zip together. Pull requests run its Windows half: tests, build and `packaging/smoke_test.py`.

## Good next steps

1. Use the app by hand on copies of harmless real-world PDFs (a Word export, a scan); fix whatever differs.
2. Try the released Windows app by hand (GitHub Actions builds it and only checks that it starts, opens a PDF and closes).
3. Decide licence and name, then publish (GitHub release with the zip, ideally a signed installer).

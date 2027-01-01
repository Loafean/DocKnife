# DocKnife

**Redact and arrange PDFs.** An app for Windows and Android that deletes text from PDFs for real, and puts their pages in order.

- **Arrange:** merge PDFs and images, drag pages into order, rotate, crop, duplicate, delete, insert blank pages, undo everything, export all pages, a selection or one file per page.
- **Redact:** list the text that must go: names, numbers, or patterns such as e-mail addresses and IBANs. The list is remembered, and can be split into groups that you switch on or off as one, such as "Family" or the name of a client. Every file you open shows straight away what will be removed. You can also draw boxes by hand.
- **Check:** text is deleted from the file, not covered. The result is then searched again with two different PDF engines, and is only written if neither finds anything.

Everything runs on your own computer. Nothing is uploaded.

## Run it

**Windows:** download `docknife-<version>-windows.zip` from the [releases page](https://github.com/Loafean/DocKnife/releases), unzip it, then start `DocKnife.exe`. Keep the `_internal` folder next to it.

The app isn't code-signed, because a certificate costs money. Windows may therefore warn about an unknown publisher the first time: choose "More info", then "Run anyway". Only do that for a copy from the releases page. The Windows app doesn't check for updates; get new versions from the same page.

**Android:** see [android/README.md](android/README.md).

**From source** (Windows, macOS, Linux; Python 3.11 or newer):

```
pip install .
docknife
```

## How redaction works

1. Glyphs, image pixels and drawings under each box are deleted from the page.
2. Copies of text outside the visible page are deleted too: document properties, hidden alternate text, comments, form data, attachments, scripts, old revisions, thumbnails, hidden layers, text beyond the page edge, matching links and bookmarks.
3. The finished file is reopened and searched again by MuPDF and by PDFium (the engine in Chrome).
4. Outside the boxes, each page must look the same as before. If it doesn't, or if text can't be deleted cleanly, that page becomes a blacked-out picture instead.

The app only writes where you tell it to, and a redacted export can't overwrite a file you have open.

A redacted file loses its fillable form fields, accessibility tags, digital signatures and password.

## What it can't do

- **Pictures of text.** Rules can't see text in scans, photos or text drawn as shapes. Scanned pages are marked and an export asks before continuing. OCR helps, but misreads things: check those pages by eye.
- **Other spellings.** A rule for "De Boer" doesn't find "deboer" in an e-mail address, or "J. d. Boer". "Zoe" does find "Zoë", not the other way round.
- **Matches across pages.** A name split over two pages isn't found.
- **The size of the box.** The width of a black box says something about the word that was there. With a short list of candidates, that can be enough to guess it. See Bland, Iyer and Levchenko, [Story Beyond the Eye](https://doi.org/10.56553/popets-2023-0069) (PoPETs 2023). If that matters, draw a larger box by hand over the whole line.
- **Fonts.** An embedded font can still show which letters were used in the original document, not where. "Turn redacted pages into images" avoids that for those pages.

## Your rules are stored unencrypted

They are kept in `settings.json`: on Windows in `%APPDATA%\DocKnife`, on Linux in `~/.config/DocKnife`, on macOS in `~/Library/Application Support/DocKnife`. That file lists exactly what you want to keep private, the names of your groups included. For anything too sensitive, untick "Remember after closing the app".

## Development

```
pip install -e .[dev]
pytest
pyinstaller packaging/docknife.spec
```

| File | Does |
| --- | --- |
| `rules.py` | turns rules into search patterns |
| `textmap.py` | makes a page searchable while tracking where each letter is |
| `second_reader.py` | the PDFium search |
| `ink.py` | makes boxes on scans cover whole words |
| `source.py` | opens files, removes hidden layers, OCR |
| `export.py` | builds, redacts, cleans and verifies the output |
| `workspace.py` | page order and undo |
| `ui/` | the window |

The app icon is drawn in `ui/app_icon.py`. After changing it, run `python packaging/make_icon.py`.

Stay on PyMuPDF 1.x for now: 2.0 to 2.2 move the text behind a removed word. `test_text_behind_a_removed_word_stays_put` tells you when that is fixed.

## Licence

GNU AGPL 3.0 or later, because PyMuPDF is. If you pass the app on, or let others use a modified version over a network, they must be able to get the source. See `THIRD-PARTY.md` for the components.

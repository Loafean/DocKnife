"""Quick checks that the native libraries DocKnife needs work on Android.

Run with pytest on the emulator by cibuildwheel; each wheel job selects its
own test with -k. The full engine tests in tests/ run in the PyMuPDF job.
"""

import io
import os

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
TESSDATA = os.path.join(HERE, "..", "..", "docknife", "tessdata")


def test_pillow():
    Image = pytest.importorskip("PIL.Image")
    picture = Image.new("RGB", (64, 32), "white")
    for kind in ("JPEG", "PNG"):
        data = io.BytesIO()
        picture.save(data, kind)
        assert Image.open(io.BytesIO(data.getvalue())).size == (64, 32)


def test_pikepdf():
    pikepdf = pytest.importorskip("pikepdf")
    pdf = pikepdf.new()
    pdf.add_blank_page()
    data = io.BytesIO()
    pdf.save(data)
    assert len(pikepdf.open(io.BytesIO(data.getvalue())).pages) == 1
    print("pikepdf", pikepdf.__version__, "qpdf", pikepdf.__libqpdf_version__)


def test_pymupdf_removes_text():
    pymupdf = pytest.importorskip("pymupdf")
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Call Jan de Vries at 0612345678 today")
    hits = page.search_for("0612345678")
    assert hits
    page.add_redact_annot(hits[0], fill=(0, 0, 0))
    page.apply_redactions()
    text = pymupdf.open("pdf", doc.tobytes())[0].get_text()
    assert "0612345678" not in text and "Jan de Vries" in text
    print("pymupdf", pymupdf.VersionBind, "mupdf", pymupdf.VersionFitz)


def test_pymupdf_ocr():
    pymupdf = pytest.importorskip("pymupdf")
    if not os.path.isdir(TESSDATA):
        pytest.skip("no tessdata")
    text_doc = pymupdf.open()
    text_doc.new_page().insert_text((72, 100), "DocKnife redacts scans", fontsize=28)
    scan = pymupdf.open()
    page = scan.new_page()
    page.insert_image(page.rect, pixmap=text_doc[0].get_pixmap(dpi=200))
    assert not page.get_text().strip()
    seen = page.get_textpage_ocr(language="eng", dpi=300, full=True, tessdata=TESSDATA).extractText()
    assert "redacts" in seen, seen


def test_pypdfium2():
    pdfium = pytest.importorskip("pypdfium2")
    data = (
        b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
        b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
        b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>endobj\n"
        b"trailer<</Root 1 0 R>>\n%%EOF\n"
    )
    pdf = pdfium.PdfDocument(data)
    assert len(pdf) == 1
    print("pypdfium2", pdfium.PYPDFIUM_INFO, "pdfium", pdfium.PDFIUM_INFO)

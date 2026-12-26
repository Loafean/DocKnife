"""Building blocks for nasty PDFs, and judges that don't share code with the app."""

import functools
import io
import shutil
import subprocess

import pikepdf
import pypdfium2
from pikepdf import Array, Dictionary, Name

from docknife.export import PageItem, Redaction, build
from docknife.rules import Rule, compile_rules
from docknife.source import load_pdf


def make_pdf(content=b"", pages=1, resources=None, finish=None, **page_keys):
    """A minimal PDF. ``resources(pdf, font)`` and ``finish(pdf, font)`` add the odd parts."""
    pdf = pikepdf.new()
    font = pdf.make_indirect(
        Dictionary(Type=Name.Font, Subtype=Name.Type1, BaseFont=Name.Helvetica, Encoding=Name.WinAnsiEncoding)
    )
    extra = resources(pdf, font) if resources else {}
    for number in range(pages):
        res = Dictionary(Font=Dictionary(F1=font))
        for key, value in extra.items():
            res[key] = value
        body = content[number] if isinstance(content, list) else content
        page = Dictionary(
            Type=Name.Page, MediaBox=Array([0, 0, 400, 400]), Resources=res, Contents=pdf.make_stream(body)
        )
        for key, value in page_keys.items():
            page[Name("/" + key)] = value
        pdf.pages.append(pikepdf.Page(pdf.make_indirect(page)))
    if finish:
        finish(pdf, font)
    out = io.BytesIO()
    pdf.save(out, fix_metadata_version=False)  # the XMP fix-up needs lxml, which Android lacks
    return out.getvalue()


def text(string, x=50, y=300, size=20, extra=b""):
    return b"\nBT /F1 %d Tf %s %d %d Td (%s) Tj ET\n" % (size, extra, x, y, string.encode("cp1252"))


def rules(*texts, **options):
    return compile_rules([Rule(t, **options) for t in texts])


def items_of(source, boxes=None):
    boxes = boxes or {}
    return [
        PageItem(source.id, i, p.rotation, p.crop, p.width, p.height, tuple(boxes.get(i, ())) + p.boxes)
        for i, p in enumerate(source.pages)
    ]


def redact(data, *texts, boxes=None, flatten=False, **options):
    source = load_pdf("test.pdf", data)
    return build(items_of(source, boxes), {source.id: source}, Redaction(rules(*texts, **options), flatten))


@functools.cache
def has_poppler():
    """Git for Windows brings another pdftotext, from Xpdf, that can't read from a pipe."""
    if not shutil.which("pdftotext"):
        return False
    return b"poppler" in subprocess.run(["pdftotext", "-v"], capture_output=True).stderr.lower()


def poppler(data, raw=False):
    """What a different PDF engine reads."""
    if not has_poppler():
        return pdfium(data)
    command = ["pdftotext", "-raw" if raw else "-layout", "-", "-"]
    return subprocess.run(command, input=data, capture_output=True, check=True).stdout.decode()


def pdfium(data):
    """And what Chrome's engine reads."""
    doc = pypdfium2.PdfDocument(data)
    return "\f".join(page.get_textpage().get_text_range() for page in doc)


def everything(data):
    """Every byte in the file after decompression, images excluded."""
    parts = [data]
    with pikepdf.open(io.BytesIO(data)) as pdf:
        parts.append(repr(dict(pdf.trailer)).encode())
        for obj in pdf.objects:
            parts.append(obj.unparse(resolved=False) if not isinstance(obj, pikepdf.Stream) else b"")
            if isinstance(obj, pikepdf.Stream):
                parts.append(Dictionary({k: v for k, v in obj.items()}).unparse())
                try:
                    parts.append(obj.read_bytes())
                except pikepdf.PdfError:
                    parts.append(obj.read_raw_bytes())
    return b"\n".join(parts)


def assert_gone(data, *words):
    blob = everything(data)
    readable = poppler(data) + poppler(data, raw=True) + pdfium(data)
    for word in words:
        assert word.lower() not in readable.lower(), f"{word!r} can still be read"
        for encoding in ("latin-1", "utf-16-be", "utf-16-le"):
            needle = word.encode(encoding)
            assert needle.lower() not in blob.lower(), f"{word!r} is still in the file as {encoding}"
        assert word.encode().hex() not in blob.decode("latin-1").lower(), f"{word!r} is still in the file as hex"
    if shutil.which("qpdf"):
        check = subprocess.run(["qpdf", "--check", "-"], input=data, capture_output=True)
        assert check.returncode in (0, 3) or b"can't" in check.stderr or b"open -" in check.stderr, check.stderr

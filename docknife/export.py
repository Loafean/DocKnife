"""Building the output file, with or without redaction.

Redaction is done in four steps, in this order:

1. ``_redact_page``  deletes glyphs, pixels and drawings under every box.
2. ``sanitize``      deletes copies of the text that are not on the page:
                     metadata, alternate text, private application data, ...
3. ``verify``        reopens the finished bytes and searches them again, with a
                     second PDF library as well.
4. Pages that can't be cleaned with certainty, or that look different outside
   the boxes afterwards, are replaced by a blacked-out picture of the page, and
   everything is checked again.

Nothing is written to disk unless step 3 finds nothing.
"""

from __future__ import annotations

import io
import os
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field

import pikepdf
import pymupdf
from pikepdf import Name

from .ink import cover_ink
from .rules import CompiledRule
from .second_reader import SecondReader, only_new
from .source import Source
from .textmap import Box, PageText, count_places, covered_share, find_hits, glyph_core, read_page

Progress = Callable[[int, int, str], None]
FLATTEN_DPI = 200
COMPARE_DPI = 100
_REDACTED_TITLE = "[redacted]"


class ExportError(Exception):
    pass


class Cancelled(Exception):
    pass


@dataclass(frozen=True)
class PageItem:
    """One page in the arrangement. Immutable, so undo can just keep old lists."""

    source: int | None  # None is a blank page
    page: int
    rotation: int
    crop: Box
    width: float
    height: float
    boxes: tuple[Box, ...] = ()
    uid: int = 0


@dataclass
class Redaction:
    rules: list[CompiledRule]
    flatten: bool = False  # turn every page with redactions into an image


@dataclass
class Report:
    pages: int = 0
    redacted_pages: list[int] = field(default_factory=list)  # 1-based, output order
    removed: int = 0
    boxes: int = 0
    flattened: list[int] = field(default_factory=list)
    verified: bool = False


def build(
    items: list[PageItem],
    sources: dict[int, Source],
    redaction: Redaction | None = None,
    progress: Progress | None = None,
) -> tuple[bytes, Report]:
    """Assemble the pages into one PDF. With ``redaction``, only returns verified bytes."""
    if not items:
        raise ExportError("There are no pages to export.")
    step = progress or (lambda done, total, what: None)
    doc = _assemble(items, sources, step)
    report = Report(pages=len(items))
    if redaction is None:
        _restore_view(doc, items, sources)
        _write_toc(doc, items, sources, [])
        doc.set_metadata(_carry_metadata(items, sources))
        return doc.tobytes(garbage=3, deflate=True), report

    _bake(doc)
    pictures: set[int] = set()  # pages to replace by a picture
    black: dict[int, list[Box]] = {}
    for number, item in enumerate(items):
        step(number, len(items), "Redacting")
        before = _look(doc[number])
        source = sources.get(item.source)
        count, trusted, black[number] = _redact_page(doc, number, item, redaction.rules, source)
        report.removed += count
        report.boxes += len(item.boxes)
        if count or item.boxes:
            report.redacted_pages.append(number + 1)
            if redaction.flatten:
                pictures.add(number)
        touched = black[number] or _outside(doc[number], item.crop)
        if not trusted or (touched and _damaged(before, _look(doc[number]), black[number], item.crop)):
            pictures.add(number)

    _write_toc(doc, items, sources, redaction.rules)
    done: set[int] = set()
    for _ in range(3):
        for number in sorted(pictures):
            _replace_by_picture(doc, number, items[number], sources, black[number])
        done |= pictures
        _restore_view(doc, items, sources)
        step(len(items), len(items), "Cleaning")
        data, unclean = sanitize(doc.tobytes(garbage=4, deflate=True))
        step(len(items), len(items), "Verifying")
        problems = verify(data, redaction.rules, items)
        problems += [Problem(number, f"content of page {number + 1} that can't be parsed") for number in unclean]
        if not problems:
            report.verified = True
            report.flattened = sorted(number + 1 for number in done)
            return data, report
        pictures = {p.page for p in problems if p.page is not None} - done
        for p in problems:
            if p.page is not None:
                black[p.page].extend(p.boxes)
        if not pictures or any(p.page is None for p in problems):
            break
        _straighten_again(doc)
    where = "; ".join(sorted({p.what for p in problems}))
    raise ExportError(f"The check after redaction still found something, so no file was written: {where}.")


def write_file(path: str, data: bytes) -> None:
    """Write next to the target first, so a crash can't leave half a file."""
    folder = os.path.dirname(os.path.abspath(path))
    handle, temporary = tempfile.mkstemp(prefix=".docknife-", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(handle, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, path)
    except BaseException:
        if os.path.exists(temporary):
            os.unlink(temporary)
        raise


# --- Assembling ---------------------------------------------------------------


def _assemble(items: list[PageItem], sources: dict[int, Source], step: Progress) -> pymupdf.Document:
    out = pymupdf.open()
    # Pages copied through one handle share their content. A page that is used
    # twice needs its own copy, or a box on one would also change the other.
    handles: dict[tuple[int, int], pymupdf.Document] = {}
    used: dict[tuple[int, int], int] = {}
    plan: list[tuple[tuple[int, int] | None, int, int]] = []
    for item in items:
        if item.source is None:
            plan.append((None, 0, 0))
            continue
        copy = used.get((item.source, item.page), 0)
        used[(item.source, item.page)] = copy + 1
        key = (item.source, copy)
        if plan and plan[-1][0] == key and plan[-1][2] == item.page - 1:
            plan[-1] = (key, plan[-1][1], item.page)
        else:
            plan.append((key, item.page, item.page))
    last = {key: i for i, (key, _, _) in enumerate(plan)}
    blank = iter([item for item in items if item.source is None])
    for i, (key, first, final) in enumerate(plan):
        step(out.page_count, len(items), "Collecting pages")
        if key is None:
            item = next(blank)
            out.new_page(width=item.width, height=item.height)
            continue
        if key not in handles:
            handles[key] = pymupdf.open(stream=sources[key[0]].data, filetype="pdf")
        out.insert_pdf(handles[key], from_page=first, to_page=final, links=0, final=int(last[key] == i))
    if out.page_count != len(items):
        raise ExportError("Some pages could not be copied.")
    _write_links(out, items, sources)
    return out


def _first_positions(items: list[PageItem]) -> dict[tuple[int, int], int]:
    positions: dict[tuple[int, int], int] = {}
    for number, item in enumerate(items):
        if item.source is not None:
            positions.setdefault((item.source, item.page), number)
    return positions


def _write_links(out: pymupdf.Document, items: list[PageItem], sources: dict[int, Source]) -> None:
    positions = _first_positions(items)
    for number, item in enumerate(items):
        if item.source is None:
            continue
        links = sources[item.source].doc[item.page].get_links()
        if not links:
            continue
        page = out[number]
        for link in links:
            rect = pymupdf.Rect(link["from"])
            if rect.is_empty or rect.is_infinite:
                continue
            if link["kind"] == pymupdf.LINK_URI and link.get("uri"):
                page.insert_link({"kind": pymupdf.LINK_URI, "from": rect, "uri": link["uri"]})
            elif link["kind"] == pymupdf.LINK_GOTO and (item.source, link.get("page")) in positions:
                page.insert_link(
                    {
                        "kind": pymupdf.LINK_GOTO,
                        "from": rect,
                        "page": positions[(item.source, link["page"])],
                        "to": pymupdf.Point(link.get("to") or (0, 0)),
                        "zoom": 0,
                    }
                )


def _write_toc(
    out: pymupdf.Document, items: list[PageItem], sources: dict[int, Source], rules: list[CompiledRule]
) -> None:
    positions = _first_positions(items)
    toc: list[list] = []
    for source_id in dict.fromkeys(item.source for item in items if item.source is not None):
        for entry in sources[source_id].toc:
            level, title, page = entry[0], entry[1], entry[2]
            target = positions.get((source_id, page - 1))
            if target is None:
                continue
            for rule in rules:
                if rule.pattern.search(title):
                    title = _REDACTED_TITLE
                    break
            deepest = toc[-1][0] + 1 if toc else 1
            toc.append([min(level, deepest), title or " ", target + 1])
    if toc:
        toc[0][0] = 1
        out.set_toc(toc)


def _restore_view(out: pymupdf.Document, items: list[PageItem], sources: dict[int, Source]) -> None:
    for number, item in enumerate(items):
        page = out[number]
        media = page.mediabox
        x0, y0, x1, y1 = item.crop
        full = abs(x0) < 0.01 and abs(y0) < 0.01 and abs(x1 - media.width) < 0.01 and abs(y1 - media.height) < 0.01
        if full:
            box = "null"
        else:
            box = f"[{media.x0 + x0:g} {media.y1 - y1:g} {media.x0 + x1:g} {media.y1 - y0:g}]"
        out.xref_set_key(page.xref, "CropBox", box)
        out.xref_set_key(page.xref, "Rotate", str(item.rotation % 360))
        if item.source is not None:
            unit = sources[item.source].pages[item.page].user_unit
            if unit != 1.0:
                out.xref_set_key(page.xref, "UserUnit", f"{unit:g}")


def _straighten_again(out: pymupdf.Document) -> None:
    for number in range(out.page_count):
        page = out[number]
        media = page.mediabox
        out.xref_set_key(page.xref, "Rotate", "0")
        out.xref_set_key(page.xref, "UserUnit", "null")
        out.xref_set_key(page.xref, "CropBox", f"[{media.x0:g} {media.y0:g} {media.x1:g} {media.y1:g}]")


def _carry_metadata(items: list[PageItem], sources: dict[int, Source]) -> dict:
    ids = list(dict.fromkeys(item.source for item in items if item.source is not None))
    keep = ("title", "author", "subject", "keywords", "creator", "creationDate")
    if len(ids) != 1:
        return {}
    return {k: v for k, v in sources[ids[0]].metadata.items() if k in keep and v}


# --- Redacting ----------------------------------------------------------------


def _bake(doc: pymupdf.Document) -> None:
    """Make comments and form fields part of the page, so they can be redacted."""
    invisible = [
        pymupdf.PDF_ANNOT_TEXT,
        pymupdf.PDF_ANNOT_POPUP,
        pymupdf.PDF_ANNOT_FILE_ATTACHMENT,
        pymupdf.PDF_ANNOT_SOUND,
        pymupdf.PDF_ANNOT_MOVIE,
        pymupdf.PDF_ANNOT_RICH_MEDIA,
        pymupdf.PDF_ANNOT_SCREEN,
        pymupdf.PDF_ANNOT_3D,
    ]
    for page in doc:
        for annot in list(page.annots(types=invisible)):
            page.delete_annot(annot)
    doc.bake()


def _redact_page(
    doc: pymupdf.Document, number: int, item: PageItem, rules: list[CompiledRule], source: Source | None
) -> tuple[int, bool, list[Box]]:
    """Returns the number of matches, whether the result can be trusted, and what is blacked out."""
    page = doc.reload_page(doc[number])
    black: list[Box] = list(item.boxes)
    trusted = not _half_covered_artwork(page, item.boxes)

    texts = read_page(page)
    ocr = source.ocr_text(item.page) if source else None
    hits = find_hits(texts + ([ocr] if ocr else []), rules)
    if source:
        hits += only_new(hits, source.second_opinion(item.page, rules))
    hits = cover_ink(page, hits)
    count = count_places(hits)
    for hit in hits:
        black.extend(hit.boxes)
    outside = _outside(page, item.crop)

    if black or outside:
        # Pixels and drawings first, text separately: text needs thinner boxes.
        for box in black + outside:
            page.add_redact_annot(pymupdf.Rect(box), fill=False, cross_out=False)
        page.apply_redactions(
            images=pymupdf.PDF_REDACT_IMAGE_PIXELS,
            graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED,
            text=pymupdf.PDF_REDACT_TEXT_NONE,
        )

    # Look again until it's clean. Some fonts give the engine wrong letter sizes,
    # so what survives the thin strips gets ever larger rectangles.
    for inset in (None, 0.35, 0.15, 0.0):
        if inset is None:
            strips = [core for hit in hits for core in hit.cores]
        else:
            strips = [_shrink(box, inset) for hit in hits for box in hit.boxes]
        strips += _glyphs_to_drop(texts, item)
        if not strips:
            break
        for strip in strips:
            page.add_redact_annot(pymupdf.Rect(strip), fill=False, cross_out=False)
        page.apply_redactions(
            images=pymupdf.PDF_REDACT_IMAGE_NONE,
            graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
            text=pymupdf.PDF_REDACT_TEXT_REMOVE,
        )
        page = doc.reload_page(page)
        texts = read_page(page)
        hits = find_hits(texts, rules)
        for hit in hits:
            black.extend(hit.boxes)
    else:
        trusted = False

    _drop_links(page, black, rules)
    if black:
        page.wrap_contents()
        shape = page.new_shape()
        for box in black:
            shape.draw_rect(pymupdf.Rect(box))
        shape.finish(color=None, fill=(0, 0, 0))
        shape.commit(overlay=True)
    return count, trusted, black


def _shrink(box: Box, share: float) -> Box:
    inset = share * min(box[2] - box[0], box[3] - box[1])
    return (box[0] + inset, box[1] + inset, box[2] - inset, box[3] - inset)


def _look(page: pymupdf.Page) -> pymupdf.Pixmap:
    return page.get_pixmap(dpi=COMPARE_DPI, alpha=False)


def _damaged(before: pymupdf.Pixmap, after: pymupdf.Pixmap, black: list[Box], crop: Box) -> bool:
    """Did anything change that should not have?"""
    from PIL import Image, ImageChops, ImageDraw

    scale = COMPARE_DPI / 72
    a, b = (Image.frombytes("RGB", (p.width, p.height), p.samples) for p in (before, after))
    if a.size != b.size:
        return True
    change = ImageChops.difference(a, b).convert("L").point(lambda v: 255 if v > 40 else 0)
    draw = ImageDraw.Draw(change)
    for x0, y0, x1, y1 in black:
        # Letters may stick out of their box a little, so leave a margin.
        draw.rectangle((x0 * scale - 3, y0 * scale - 3, x1 * scale + 3, y1 * scale + 3), fill=0)
    visible = change.crop(tuple(round(v * scale) for v in crop))
    return visible.histogram()[255] > 100


def _replace_by_picture(
    doc: pymupdf.Document, number: int, item: PageItem, sources: dict[int, Source], black: list[Box]
) -> None:
    """Start over from the untouched page: render it, blacken the pixels, keep only that."""
    original = _assemble([item], sources, lambda *a: None)
    _bake(original)
    scale = FLATTEN_DPI / 72
    picture = original[0].get_pixmap(dpi=FLATTEN_DPI, alpha=False)
    for boxes, color in ((_outside(original[0], item.crop), (255, 255, 255)), (black, (0, 0, 0))):
        for x0, y0, x1, y1 in boxes:
            area = pymupdf.IRect(int(x0 * scale) - 1, int(y0 * scale) - 1, int(x1 * scale) + 2, int(y1 * scale) + 2)
            picture.set_rect(area & picture.irect, color)
    _put_picture(doc, number, picture)


def _outside(page: pymupdf.Page, crop: Box) -> list[Box]:
    """Everything beyond the visible part of a cropped page."""
    w, h = page.rect.width, page.rect.height
    x0, y0, x1, y1 = crop
    strips = [(-w, -h, x0, 2 * h), (x1, -h, 2 * w, 2 * h), (x0, -h, x1, y0), (x0, y1, x1, 2 * h)]
    if x0 < 0.5 and y0 < 0.5 and x1 > w - 0.5 and y1 > h - 0.5:
        return []
    return [s for s in strips if s[2] - s[0] > 0.1 and s[3] - s[1] > 0.1]


def _glyphs_to_drop(texts: list[PageText], item: PageItem) -> list[Box]:
    strips: list[Box] = []
    for text in texts:
        for glyph in text.glyphs:
            x0, y0, x1, y1 = glyph.box
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            off_page = not (item.crop[0] <= cx <= item.crop[2] and item.crop[1] <= cy <= item.crop[3])
            if glyph.synthetic:
                continue
            if off_page or any(covered_share(glyph, box) > 0.2 for box in item.boxes):
                strips.append(glyph_core(glyph))
    return strips


def _half_covered_artwork(page: pymupdf.Page, boxes: tuple[Box, ...]) -> bool:
    """Is there a drawing that sticks out from under a hand-drawn box?

    The engine only deletes drawings a box covers completely. Straight lines and
    plain rectangles (tables, backgrounds) give nothing away, but a signature or
    text drawn as outlines does.
    """
    if not boxes:
        return False
    for drawing in page.get_drawings():
        area = pymupdf.Rect(drawing["rect"])
        telling = len(drawing["items"]) > 12 or any(i[0] in ("c", "qu") for i in drawing["items"])
        if not telling:
            continue
        for box in boxes:
            rect = pymupdf.Rect(box)
            if rect.intersects(area) and not rect.contains(area):
                return True
    return False


def _drop_links(page: pymupdf.Page, black: list[Box], rules: list[CompiledRule]) -> None:
    for link in page.get_links():
        target = " ".join(str(link.get(k) or "") for k in ("uri", "file", "name", "nameddest"))
        covered = any(pymupdf.Rect(link["from"]).intersects(pymupdf.Rect(box)) for box in black)
        if covered or any(rule.pattern.search(_unquote(target)) or rule.pattern.search(target) for rule in rules):
            page.delete_link(link)


def _unquote(text: str) -> str:
    from urllib.parse import unquote

    return unquote(text)


def _put_picture(doc: pymupdf.Document, number: int, picture: pymupdf.Pixmap) -> None:
    page = doc[number]
    rect = page.rect
    links = page.get_links()
    image = picture.tobytes("jpeg", jpg_quality=88)
    doc.new_page(number, width=rect.width, height=rect.height)
    fresh = doc[number]
    fresh.insert_image(fresh.rect, stream=image)
    doc.delete_page(number + 1)
    fresh = doc[number]
    for link in links:
        if link["kind"] == pymupdf.LINK_URI:
            fresh.insert_link({"kind": pymupdf.LINK_URI, "from": link["from"], "uri": link["uri"]})


# --- Cleaning what is not on the page -------------------------------------------

_ROOT_KEYS = {"/Type", "/Pages", "/Outlines"}
_PAGE_KEYS = {
    "/Type", "/Parent", "/MediaBox", "/CropBox", "/BleedBox", "/TrimBox", "/ArtBox",
    "/Rotate", "/Resources", "/Contents", "/Annots", "/UserUnit", "/Group",
}  # fmt: skip
_PRIVATE_KEYS = (
    "/PieceInfo", "/Metadata", "/Alternates", "/OPI", "/Thumb", "/LastModified",
    "/AA", "/StructParent", "/StructParents", "/ActualText", "/Alt", "/OC", "/Measure", "/PtData",
)  # fmt: skip


def sanitize(data: bytes) -> tuple[bytes, list[int]]:
    """Remove every place where text can live besides the visible page.

    Returns the new file and the 0-based pages whose content couldn't be parsed.
    """
    unclean: list[int] = []
    with pikepdf.open(io.BytesIO(data)) as pdf:
        for key in list(pdf.Root.keys()):
            if key not in _ROOT_KEYS:
                del pdf.Root[key]
        if Name.Info in pdf.trailer:
            del pdf.trailer[Name.Info]
        for number, page in enumerate(pdf.pages):
            for key in list(page.obj.keys()):
                if key not in _PAGE_KEYS:
                    del page.obj[key]
            annots = page.obj.get(Name.Annots)
            if annots is not None:
                page.obj[Name.Annots] = pikepdf.Array([a for a in annots if a.get(Name.Subtype) == Name.Link])
            try:
                content = _strip_marks(page)
            except pikepdf.PdfError:
                unclean.append(number)
                continue
            if content is not None:
                page.obj[Name.Contents] = pdf.make_stream(content)
        for obj in pdf.objects:
            if not isinstance(obj, (pikepdf.Dictionary, pikepdf.Stream)):
                continue
            _scrub_dictionary(obj)
            if isinstance(obj, pikepdf.Stream):
                _scrub_stream(obj)
        out = io.BytesIO()
        pdf.save(
            out,
            object_stream_mode=pikepdf.ObjectStreamMode.generate,
            compress_streams=True,
            fix_metadata_version=False,  # needs lxml (absent on Android); XMP is removed above anyway
        )
    return out.getvalue(), unclean


def _scrub_dictionary(obj) -> None:
    for key in _PRIVATE_KEYS:
        if key in obj:
            del obj[key]
    for key in list(obj.keys()):
        value = obj.get(key)
        if key == "/Properties" and isinstance(value, pikepdf.Dictionary):
            # Named property lists; the page only needs the names to exist.
            obj[key] = pikepdf.Dictionary({name: pikepdf.Dictionary() for name in value})
        elif isinstance(value, pikepdf.Dictionary) and not value.is_indirect:
            _scrub_dictionary(value)


def _scrub_stream(obj: pikepdf.Stream) -> None:
    subtype = obj.get(Name.Subtype)
    if subtype == Name.Form or obj.get(Name.PatternType) == 1:
        try:
            content = _strip_marks(obj)
        except pikepdf.PdfError:
            content = b""  # unparsable and not shown reliably anyway
        if content is not None:
            obj.write(content)
    elif subtype == Name.Image and obj.get(Name.Filter) == Name.DCTDecode:
        raw = obj.read_raw_bytes()
        clean = strip_jpeg_metadata(raw)
        if clean != raw:
            params = obj.get(Name.DecodeParms)
            obj.write(clean, filter=Name.DCTDecode, decode_parms=params)


def _strip_marks(stream) -> bytes | None:
    """Drop ActualText, Alt and friends written inside the page content."""
    out = []
    changed = False
    for item in pikepdf.parse_content_stream(stream):
        operator = str(item.operator)
        if operator in ("BDC", "DP") and len(item.operands) == 2 and isinstance(item.operands[1], pikepdf.Dictionary):
            out.append(([item.operands[0]], pikepdf.Operator("BMC" if operator == "BDC" else "MP")))
            changed = True
            continue
        out.append(item)
    return pikepdf.unparse_content_stream(out) if changed else None


def strip_jpeg_metadata(data: bytes) -> bytes:
    """Remove EXIF, XMP, IPTC and comments from a JPEG without re-encoding it."""
    if data[:2] != b"\xff\xd8":
        return data
    out = bytearray(b"\xff\xd8")
    at = 2
    while at + 4 <= len(data) and data[at] == 0xFF:
        marker = data[at + 1]
        if marker == 0xFF:  # padding
            at += 1
            continue
        if marker == 0xDA:  # picture data starts
            out += data[at:]
            return bytes(out)
        length = int.from_bytes(data[at + 2 : at + 4], "big")
        # Keep JFIF (E0), colour profile (E2) and Adobe colour info (EE).
        if not (marker == 0xFE or (0xE0 <= marker <= 0xEF and marker not in (0xE0, 0xE2, 0xEE))):
            out += data[at : at + 2 + length]
        at += 2 + length
    return data  # unusual structure: leave it alone


# --- Verifying ------------------------------------------------------------------


@dataclass(frozen=True)
class Problem:
    page: int | None  # 0-based
    what: str
    boxes: tuple[Box, ...] = ()  # where, if known


def verify(data: bytes, rules: list[CompiledRule], items: list[PageItem]) -> list[Problem]:
    """Search the finished file as if it came from someone else."""
    problems: list[Problem] = []
    doc = pymupdf.open(stream=data, filetype="pdf")
    if doc.page_count != len(items):
        return [Problem(None, "pages are missing")]
    if any(v for k, v in (doc.metadata or {}).items() if k not in ("format", "encryption")):
        problems.append(Problem(None, "document properties"))
    if doc.embfile_count():
        problems.append(Problem(None, "attachments"))
    second = SecondReader(data)
    for number, item in enumerate(items):
        page = doc[number]
        page.set_rotation(0)
        texts = read_page(page)
        # Reading is relative to the crop box; boxes are relative to the media box.
        dx, dy = item.crop[0], item.crop[1]
        left = [(b[0] + dx, b[1] + dy, b[2] + dx, b[3] + dy) for hit in find_hits(texts, rules) for b in hit.boxes]
        try:
            left += [b for hit in second.hits(number, rules) for b in hit.boxes]
            under = second.text_under(number, list(item.boxes)) if item.boxes else False
        except Exception:
            problems.append(Problem(number, f"page {number + 1}, which the second reader can't open"))
            continue
        if left:
            problems.append(Problem(number, f"text on page {number + 1}", tuple(left)))
        moved = [(b[0] - dx, b[1] - dy, b[2] - dx, b[3] - dy) for b in item.boxes]
        under = under or any(
            covered_share(g, b) > 0.35 for t in texts for g in t.glyphs if not g.char.isspace() for b in moved
        )
        if under:
            problems.append(Problem(number, f"text under a box on page {number + 1}"))
    second.close()
    with pikepdf.open(io.BytesIO(data)) as pdf:
        for key in ("/Names", "/AcroForm", "/StructTreeRoot", "/Metadata", "/OpenAction"):
            if key in pdf.Root:
                problems.append(Problem(None, f"leftover {key[1:]} data"))
        for number, page in enumerate(pdf.pages):
            if b"ActualText" in _all_content(page):
                problems.append(Problem(number, f"alternate text on page {number + 1}"))
        for text in _strings(pdf):
            if any(rule.pattern.search(text) for rule in rules):
                problems.append(Problem(None, "a link, bookmark or other hidden text"))
                break
    return problems


def _all_content(page: pikepdf.Page) -> bytes:
    content = page.obj.get(Name.Contents)
    if content is None:
        return b""
    parts = content if isinstance(content, pikepdf.Array) else [content]
    return b"\n".join(p.read_bytes() for p in parts)


# Technical strings that are required and never hold document text.
_TECHNICAL = {"/Registry", "/Ordering", "/ID", "/CharSet", "/Lang", "/DA", "/Lookup", "/Info", "/OutputCondition"}


def _strings(pdf: pikepdf.Pdf):
    def walk(obj, depth: int):
        if depth > 40:
            return
        if isinstance(obj, pikepdf.String):
            yield str(obj)
        elif isinstance(obj, pikepdf.Array):
            if len(obj) == 4 and obj[0] == Name.Indexed:
                return  # a colour palette, stored as a string
            for value in obj:
                if not getattr(value, "is_indirect", False):
                    yield from walk(value, depth + 1)
        elif isinstance(obj, (pikepdf.Dictionary, pikepdf.Stream)):
            for key in obj:
                value = obj.get(key)
                if key not in _TECHNICAL and not getattr(value, "is_indirect", False):
                    yield from walk(value, depth + 1)

    for obj in pdf.objects:
        yield from walk(obj, 0)

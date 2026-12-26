"""Opening files.

Whatever comes in is turned into a plain PDF held in memory: no password, no
switched-off layers, every page upright and uncropped. The original rotation and
crop are kept beside it. All coordinates in the program are therefore "base
space": points from the top-left corner of the unrotated media box.
"""

from __future__ import annotations

import io
import itertools
import os
from dataclasses import dataclass, field

import pikepdf
import pymupdf
from pikepdf import Name

from .ink import cover_ink
from .rules import CompiledRule
from .second_reader import SecondReader, only_new
from .textmap import Box, Hit, PageText, find_hits, read_page, read_page_ocr

pymupdf.TOOLS.mupdf_display_errors(False)
pymupdf.TOOLS.mupdf_display_warnings(False)

IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp")
A4 = (595.276, 841.89)
_ids = itertools.count(1)


class PasswordNeeded(Exception):
    def __init__(self, wrong: bool) -> None:
        super().__init__("password needed")
        self.wrong = wrong


class UnreadableFile(Exception):
    pass


@dataclass(frozen=True)
class PageInfo:
    width: float
    height: float
    rotation: int
    crop: Box
    boxes: tuple[Box, ...]  # redaction marks another program left unapplied
    user_unit: float = 1.0  # large-format drawings scale their points


@dataclass
class Source:
    path: str
    data: bytes
    pages: list[PageInfo]
    toc: list
    metadata: dict
    hidden_layers: int = 0
    was_encrypted: bool = False
    id: int = field(default_factory=lambda: next(_ids))

    def __post_init__(self) -> None:
        self.doc = pymupdf.open(stream=self.data, filetype="pdf")
        self._texts: dict[int, list[PageText]] = {}
        self._ocr: dict[int, PageText] = {}
        self._hits: dict[int, tuple[tuple, list[Hit]]] = {}
        self._kind: dict[int, str] = {}
        self._second: SecondReader | None = None

    @property
    def name(self) -> str:
        return os.path.basename(self.path)

    def texts(self, page: int) -> list[PageText]:
        if page not in self._texts:
            self._texts[page] = read_page(self.doc[page])
        ocr = self._ocr.get(page)
        return self._texts[page] + ([ocr] if ocr else [])

    def second_opinion(self, page: int, rules: list[CompiledRule]) -> list[Hit]:
        """What the other engine finds. Never fatal here: the export checks again."""
        try:
            if self._second is None:
                self._second = SecondReader(self.data)
            return self._second.hits(page, rules)
        except Exception:
            return []

    def ocr_text(self, page: int) -> PageText | None:
        return self._ocr.get(page)

    def run_ocr(self, page: int, language: str, tessdata: str) -> None:
        self._ocr[page] = read_page_ocr(self.doc[page], language, tessdata)
        self._hits.pop(page, None)

    def hits(self, page: int, rules: list[CompiledRule], key: tuple) -> list[Hit]:
        cached = self._hits.get(page)
        if cached is None or cached[0] != key:
            found = find_hits(self.texts(page), rules)
            found += only_new(found, self.second_opinion(page, rules))
            cached = (key, cover_ink(self.doc[page], found))
            self._hits[page] = cached
        return cached[1]

    def has_hits(self, page: int, key: tuple) -> bool:
        """Whether hits() would answer from cache."""
        cached = self._hits.get(page)
        return cached is not None and cached[0] == key

    def kind(self, page: int) -> str:
        """How far text rules can be trusted on this page.

        "text"     fine
        "pictures" readable text, but also pictures that may show text
        "scan"     (nearly) no text, only a picture or drawing
        "garbled"  text whose letters can't be identified
        """
        if page not in self._kind:
            self._kind[page] = self._judge(page)
        return self._kind[page]

    def _judge(self, page: int) -> str:
        text = self.texts(page)[0]
        pdf_page = self.doc[page]
        info = self.pages[page]
        x0, y0, x1, y1 = info.crop
        area = max((x1 - x0) * (y1 - y0), 1.0)
        biggest = 0.0
        for image in pdf_page.get_image_info():
            r = pymupdf.Rect(image["bbox"]) & pymupdf.Rect(info.crop)
            if not r.is_empty:
                biggest = max(biggest, r.width * r.height / area)
        if text.visible_count and text.unreadable_share > 0.05:
            return "garbled"
        if text.visible_count < 20 and biggest > 0.4:
            return "scan"
        if not text.visible_count:
            if biggest > 0 or pdf_page.get_drawings():
                return "scan"
            return "text"  # blank
        return "pictures" if biggest > 0.03 else "text"


def open_source(path: str, password: str | None = None) -> Source:
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError as exc:
        raise UnreadableFile(exc.strerror or str(exc)) from exc
    if path.lower().endswith(IMAGE_SUFFIXES):
        data = _image_to_pdf(data)
    elif b"%PDF" not in data[:4096]:
        raise UnreadableFile("This is not a PDF or a supported image.")
    return load_pdf(path, data, password)


def load_pdf(path: str, data: bytes, password: str | None = None) -> Source:
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise UnreadableFile("The file is damaged or not a PDF.") from exc
    encrypted = bool(doc.needs_pass)
    if encrypted and (password is None or not doc.authenticate(password)):
        raise PasswordNeeded(wrong=password is not None)
    if doc.page_count == 0:
        raise UnreadableFile("The file has no pages.")
    metadata = dict(doc.metadata or {})
    toc = doc.get_toc(simple=False)
    plain = doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_NONE, garbage=1)
    doc.close()

    plain, hidden_layers = drop_hidden_layers(plain)
    doc = pymupdf.open(stream=plain, filetype="pdf")
    pages = [_straighten(doc, number) for number in range(doc.page_count)]
    return Source(
        path=path,
        data=doc.tobytes(garbage=1),
        pages=pages,
        toc=toc,
        metadata=metadata,
        hidden_layers=hidden_layers,
        was_encrypted=encrypted or bool(metadata.get("encryption")),
    )


def _straighten(doc: pymupdf.Document, number: int) -> PageInfo:
    page = doc[number]
    rotation = page.rotation % 360
    media, crop = page.mediabox, page.cropbox
    page.set_rotation(0)
    # An explicit value also overrides boxes inherited from the page tree.
    box = f"[{media.x0:g} {media.y0:g} {media.x1:g} {media.y1:g}]"
    doc.xref_set_key(page.xref, "MediaBox", box)
    doc.xref_set_key(page.xref, "CropBox", box)
    kind, value = doc.xref_get_key(page.xref, "UserUnit")
    user_unit = float(value) if kind in ("int", "real", "float") else 1.0
    doc.xref_set_key(page.xref, "UserUnit", "null")
    page = doc.reload_page(page)
    marks = []
    for annot in list(page.annots(types=[pymupdf.PDF_ANNOT_REDACT])):
        marks.append(tuple(annot.rect))
        page.delete_annot(annot)
    return PageInfo(
        width=page.rect.width,
        height=page.rect.height,
        rotation=rotation,
        crop=(crop.x0 - media.x0, crop.y0, crop.x1 - media.x0, crop.y1),
        boxes=tuple(marks),
        user_unit=user_unit,
    )


def _image_to_pdf(data: bytes) -> bytes:
    from PIL import Image, ImageOps, ImageSequence

    try:
        image = Image.open(io.BytesIO(data))
        frames = [ImageOps.exif_transpose(f.copy()) for f in ImageSequence.Iterator(image)]
    except Exception as exc:
        raise UnreadableFile("The image can't be read.") from exc
    out = pymupdf.open()
    for frame in frames:
        # Re-encoding also leaves camera data such as GPS position behind.
        buffer = io.BytesIO()
        if image.format == "JPEG" and frame.mode in ("RGB", "L"):
            frame.save(buffer, "JPEG", quality=95, subsampling=0)
        else:
            if frame.mode not in ("1", "L", "RGB", "RGBA"):
                frame = frame.convert("RGBA" if "transparency" in frame.info else "RGB")
            frame.info = {}
            frame.save(buffer, "PNG")
        dpi = image.info.get("dpi", (96, 96))[0]
        dpi = float(dpi) if dpi and float(dpi) > 1 else 96.0
        w, h = frame.width * 72 / dpi, frame.height * 72 / dpi
        limit = A4 if h >= w else A4[::-1]
        scale = min(1.0, limit[0] / w, limit[1] / h)
        page = out.new_page(width=w * scale, height=h * scale)
        page.insert_image(page.rect, stream=buffer.getvalue())
    return out.tobytes(garbage=1, deflate=True)


# --- Layers -----------------------------------------------------------------

_SHOWS = {"Tj", "TJ", "Do", "sh", "INLINE IMAGE"}
_PAINTS = {"f", "F", "f*", "B", "B*", "b", "b*", "S", "s"}


def drop_hidden_layers(data: bytes) -> tuple[bytes, int]:
    """Delete content in layers that are switched off.

    Copying a page to a new file loses the on/off state, so content the author
    had hidden would suddenly be visible.
    """
    with pikepdf.open(io.BytesIO(data)) as pdf:
        props = pdf.Root.get(Name.OCProperties)
        if not isinstance(props, pikepdf.Dictionary):
            return data, 0
        config = props.get(Name.D, pikepdf.Dictionary())
        default = config.get(Name.BaseState, Name.ON) != Name.OFF
        state = {g.objgen: default for g in props.get(Name.OCGs, [])}
        state.update({g.objgen: True for g in config.get(Name.ON, [])})
        state.update({g.objgen: False for g in config.get(Name.OFF, [])})
        hidden = sum(1 for on in state.values() if not on)
        if not hidden:
            return data, 0
        cleaner = _LayerCleaner(pdf, state)
        for page in pdf.pages:
            cleaner.page(page)
        del pdf.Root[Name.OCProperties]
        out = io.BytesIO()
        # No XMP fix-up: it needs lxml, which Android lacks, and export drops XMP anyway.
        pdf.save(out, fix_metadata_version=False)
        return out.getvalue(), hidden


class _LayerCleaner:
    def __init__(self, pdf: pikepdf.Pdf, state: dict) -> None:
        self.pdf = pdf
        self.state = state
        self.done: set = set()

    def visible(self, oc) -> bool:
        if not isinstance(oc, (pikepdf.Dictionary, pikepdf.Object)) or oc is None:
            return True
        try:
            if oc.get(Name.Type) == Name.OCMD:
                members = oc.get(Name.OCGs)
                if members is None:
                    return True
                if not isinstance(members, pikepdf.Array):
                    members = [members]
                states = [self.state.get(m.objgen, True) for m in members if m is not None]
                if not states:
                    return True
                policy = str(oc.get(Name.P, Name.AnyOn))
                return {
                    "/AllOn": all(states),
                    "/AnyOff": not all(states),
                    "/AllOff": not any(states),
                }.get(policy, any(states))
            return self.state.get(oc.objgen, True)
        except (AttributeError, TypeError, ValueError):
            return True

    def page(self, page: pikepdf.Page) -> None:
        resources = page.obj.get(Name.Resources) or getattr(page, "resources", None) or pikepdf.Dictionary()
        if Name.Contents in page.obj:
            content = self._filter(page, resources)
            if content is not None:
                page.obj[Name.Contents] = self.pdf.make_stream(content)
        annots = page.obj.get(Name.Annots)
        if annots is not None:
            keep = [a for a in annots if self.visible(a.get(Name.OC))]
            if len(keep) != len(annots):
                page.obj[Name.Annots] = pikepdf.Array(keep)

    def _filter(self, stream, resources) -> bytes | None:
        properties = resources.get(Name.Properties, {})
        xobjects = resources.get(Name.XObject, {})
        out = []
        stack: list[bool] = []  # one entry per open marked section: does it hide?
        changed = False
        for item in pikepdf.parse_content_stream(stream):
            operator = str(item.operator)
            operands = item.operands
            if operator in ("BDC", "BMC"):
                hides = False
                if operator == "BDC" and len(operands) == 2 and operands[0] == Name.OC:
                    target = operands[1]
                    if isinstance(target, pikepdf.Name):
                        target = properties.get(target)
                    hides = not self.visible(target)
                stack.append(hides)
            elif operator == "EMC" and stack:
                stack.pop()
            drop = any(stack)
            if operator == "Do" and not drop:
                target = xobjects.get(operands[0])
                if target is not None:
                    drop = not self.visible(target.get(Name.OC))
                    if not drop:
                        self._xobject(target, resources)
            if drop:
                # Only painting goes; anything that moves the pen must stay.
                if operator in _SHOWS:
                    changed = True
                    continue
                if operator in _PAINTS:
                    changed = True
                    out.append(([], pikepdf.Operator("n")))
                    continue
                if operator == "'":
                    changed = True
                    out.append(([], pikepdf.Operator("T*")))
                    continue
                if operator == '"':
                    changed = True
                    out.append(([operands[0]], pikepdf.Operator("Tw")))
                    out.append(([operands[1]], pikepdf.Operator("Tc")))
                    out.append(([], pikepdf.Operator("T*")))
                    continue
            out.append(item)
        return pikepdf.unparse_content_stream(out) if changed else None

    def _xobject(self, target, parent_resources) -> None:
        if target.get(Name.Subtype) != Name.Form or target.objgen in self.done:
            return
        self.done.add(target.objgen)
        content = self._filter(target, target.get(Name.Resources, parent_resources))
        if content is not None:
            target.write(content)

"""Each test hides a secret in a different corner of a PDF and checks it is really gone."""

import io
import sys

import numpy as np
import pikepdf
import pymupdf
import pytest
from helpers import assert_gone, items_of, make_pdf, poppler, redact, rules, text
from pikepdf import Array, Dictionary, Name, String

from docknife.export import PageItem, Redaction, build, strip_jpeg_metadata
from docknife.source import PasswordNeeded, load_pdf


def pixel(data, x, y, page=0):
    return pymupdf.open(stream=data)[page].get_pixmap().pixel(int(x), int(y))


def test_text_is_deleted_and_neighbours_stay():
    out, report = redact(make_pdf(text("Dear Mr SECRET, hello")), "secret")
    assert_gone(out, "SECRET")
    assert "Dear Mr" in poppler(out) and ", hello" in poppler(out)
    assert report.verified and report.removed == 1 and report.redacted_pages == [1]
    assert pixel(out, 160, 95) == (0, 0, 0)


def test_tight_lines_keep_their_text():
    lines = b"".join(text(f"line {i} SECRET tail{i}" if i == 5 else f"line {i} normal tail{i}", y=350 - i * 15) for i in range(12))
    out, _ = redact(make_pdf(lines), "SECRET")
    assert_gone(out, "SECRET")
    for i in range(12):
        assert f"tail{i}" in poppler(out)
    assert poppler(out).count("normal") == 11


def test_kerned_and_split_strings():
    body = b"BT /F1 20 Tf 50 300 Td [(S) 80 (E) -40 (CR) 30 (ET)] TJ ET BT /F1 20 Tf 50 200 Td (SE) Tj (CR) Tj (ET) Tj ET"
    out, report = redact(make_pdf(body), "secret")
    assert report.removed == 2
    assert_gone(out, "SECRET")
    content = b"".join(pymupdf.open(stream=out)[0].read_contents().split())
    for piece in (b"(S)", b"(E)", b"CR", b"ET)"):
        assert piece not in content


def test_letters_stored_in_random_order():
    body = b"".join(text(c, x=50 + 14 * i) for i, c in sorted(enumerate("SECRET"), key=lambda p: p[0] * 7 % 5))
    out, report = redact(make_pdf(body), "secret")
    assert report.removed == 1
    assert not pymupdf.open(stream=out)[0].get_text().strip()


def test_hyphenated_over_two_lines():
    out, _ = redact(make_pdf(text("call SEC-") + text("RET now", y=276)), "secret")
    words = poppler(out).split()
    assert words == ["call", "now"]


def test_superscript_inside_a_match():
    body = b"BT /F1 20 Tf 50 300 Td (SEC) Tj /F1 6 Tf 12 Ts (R) Tj 0 Ts /F1 20 Tf (ET) Tj ( rest) Tj ET"
    out, report = redact(make_pdf(body), "secret")
    # The engine misplaces what follows here, so the page may become a picture.
    assert pymupdf.open(stream=out)[0].get_text().split() == ([] if report.flattened else ["rest"])


def test_fake_bold_printed_twice():
    out, _ = redact(make_pdf(text("SECRET") + text("SECRET", x=51)), "secret")
    assert_gone(out, "SECRET")


def test_invisible_text():
    out, _ = redact(make_pdf(text("SECRET", extra=b"3 Tr")), "secret")
    assert_gone(out, "SECRET")


@pytest.mark.parametrize("matrix", ["0 1 -1 0 200 100", "0 -1 1 0 200 300", "-1 0 0 -1 300 200", "0.7 0.7 -0.7 0.7 100 100"])
def test_turned_text(matrix):
    body = f"BT /F1 20 Tf {matrix} Tm (keep SECRET this) Tj ET".encode()
    out, _ = redact(make_pdf(body), "secret")
    assert_gone(out, "SECRET")
    left = pymupdf.open(stream=out)[0].get_text()
    assert "keep" in left and "this" in left


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_rotated_and_cropped_page(rotation):
    data = make_pdf(text("SECRET here", x=150), MediaBox=Array([50, 20, 400, 400]), CropBox=Array([100, 100, 380, 380]), Rotate=rotation)
    out, _ = redact(data, "secret")
    assert_gone(out, "SECRET")
    page = pymupdf.open(stream=out)[0]
    assert "here" in page.get_text() and page.rotation == rotation
    assert (round(page.rect.width), round(page.rect.height)) == (280, 280)
    black = np.frombuffer(page.get_pixmap().samples, np.uint8).reshape(280, 280, 3).sum(axis=2) == 0
    assert 1000 < black.sum() < 4000  # the box is on the visible page


def test_text_outside_the_page_and_the_crop():
    data = make_pdf(text("SECRET", y=600) + text("OTHERHIDDEN", y=20) + text("visible"), CropBox=Array([0, 100, 400, 400]))
    out, _ = redact(data, "secret")
    assert_gone(out, "SECRET", "OTHERHIDDEN")
    assert "visible" in poppler(out)


def test_actual_text_and_alt():
    body = b"/Span <</ActualText (SECRET)>> BDC BT /F1 20 Tf 50 300 Td (SECRET) Tj ET EMC /Span <</ActualText <FEFF005300450043005200450054>>> BDC " + text("x", y=100) + b"EMC /P <</Alt (SECRET)/E (SECRET)>> BDC " + text("fine", y=200) + b"EMC"
    out, _ = redact(make_pdf(body), "secret")
    assert_gone(out, "SECRET", "ActualText")
    assert "fine" in poppler(out)


def test_named_property_list():
    props = lambda pdf, font: {"/Properties": Dictionary(P1=Dictionary(ActualText=String("SECRET"), MCID=0))}
    out, _ = redact(make_pdf(b"/Span /P1 BDC " + text("abc") + b"EMC", resources=props), "secret")
    assert_gone(out, "SECRET")


def nested_form(pdf, font):
    inner = pdf.make_stream(text("inner SECRET end", x=0, y=0))
    outer = pdf.make_stream(b"q 1 0 0 1 10 10 cm /In Do Q")
    for s in (inner, outer):
        s.Type, s.Subtype, s.BBox = Name.XObject, Name.Form, Array([0, -10, 400, 400])
    inner.Resources = Dictionary(Font=Dictionary(F1=font))
    inner.PieceInfo = Dictionary(App=Dictionary(Private=String("SECRET")))
    outer.Resources = Dictionary(XObject=Dictionary(In=pdf.make_indirect(inner)))
    return {"/XObject": Dictionary(Fm=pdf.make_indirect(outer))}


def test_nested_forms_shared_by_pages():
    out, report = redact(make_pdf(b"q 1 0 0 1 40 200 cm /Fm Do Q", pages=3, resources=nested_form), "secret")
    assert_gone(out, "SECRET")
    assert report.removed == 3 and poppler(out).count("inner") == 3 and poppler(out).count("end") == 3


def test_hidden_layer_stays_hidden_and_is_deleted():
    layer = {}

    def res(pdf, font):
        layer["off"] = pdf.make_indirect(Dictionary(Type=Name.OCG, Name=String("SECRETLAYER")))
        layer["on"] = pdf.make_indirect(Dictionary(Type=Name.OCG, Name=String("ok")))
        return {"/Properties": Dictionary(A=layer["off"], B=layer["on"])}

    def finish(pdf, font):
        pdf.Root.OCProperties = Dictionary(OCGs=Array([layer["off"], layer["on"]]), D=Dictionary(OFF=Array([layer["off"]])))

    body = b"/OC /A BDC " + text("SECRETHIDDEN") + b"0 0 400 50 re f EMC /OC /B BDC " + text("shown", y=200) + b"EMC"
    data = make_pdf(body, resources=res, finish=finish)
    for wanted in (None, Redaction(rules("nothing"))):
        source = load_pdf("x", data)
        assert source.hidden_layers == 1
        out, _ = build(items_of(source), {source.id: source}, wanted)
        assert_gone(out, "SECRETHIDDEN")
        assert "shown" in poppler(out) and pixel(out, 200, 380) == (255, 255, 255)


def test_layers_and_xmp_work_without_lxml(monkeypatch):
    """pikepdf reads XMP through lxml, which has no Android build. Loading and export must not need it."""
    layer = {}

    def res(pdf, font):
        layer["off"] = pdf.make_indirect(Dictionary(Type=Name.OCG, Name=String("hidden")))
        return {"/Properties": Dictionary(A=layer["off"])}

    def finish(pdf, font):
        pdf.Root.OCProperties = Dictionary(OCGs=Array([layer["off"]]), D=Dictionary(OFF=Array([layer["off"]])))
        pdf.Root.Metadata = pdf.make_stream(XMP_WITH_SECRET, Type=Name.Metadata, Subtype=Name.XML)

    data = make_pdf(b"/OC /A BDC " + text("SECRETHIDDEN") + b"EMC " + text("SECRET shown", y=200), resources=res, finish=finish)
    monkeypatch.setitem(sys.modules, "lxml", None)
    source = load_pdf("x", data)
    assert source.hidden_layers == 1
    out, _ = build(items_of(source), {source.id: source}, Redaction(rules("secret")))
    assert_gone(out, "SECRET")


def comments(pdf, font):
    def annot(kind, rect, **keys):
        return pdf.make_indirect(Dictionary(Type=Name.Annot, Subtype=Name("/" + kind), Rect=Array(rect), **keys))

    field = annot("Widget", [50, 100, 250, 120], FT=Name.Tx, T=String("fieldSECRET"), V=String("my SECRET value"), DA=String("/F1 12 Tf 0 g"), F=4)
    pdf.pages[0].obj.Annots = Array([
        annot("FreeText", [50, 50, 250, 80], Contents=String("typed SECRET"), DA=String("/Helv 12 Tf 0 g")),
        annot("Text", [300, 50, 320, 70], Contents=String("note SECRET"), T=String("SECRET author")),
        annot("FreeText", [50, 150, 250, 180], F=2, Contents=String("hidden SECRET"), DA=String("/Helv 12 Tf 0 g")),
        annot("Highlight", [50, 290, 120, 320], Contents=String("SECRET remark"), QuadPoints=Array([50, 320, 120, 320, 50, 290, 120, 290]), C=Array([1, 1, 0])),
        field,
    ])  # fmt: skip
    pdf.Root.AcroForm = Dictionary(Fields=Array([field]), NeedAppearances=True, DR=Dictionary(Font=Dictionary(F1=font)))


def test_comments_and_form_fields():
    out, report = redact(make_pdf(text("body"), finish=comments), "secret")
    assert_gone(out, "SECRET")
    left = poppler(out)
    assert "typed" in left and "value" in left and "body" in left
    assert report.removed == 2


XMP_WITH_SECRET = b"""<?xpacket begin="\xef\xbb\xbf" id="W5M0MpCehiHzreSzNTczkc9d"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/">
 <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
  <rdf:Description rdf:about="" xmlns:dc="http://purl.org/dc/elements/1.1/">
   <dc:creator><rdf:Seq><rdf:li>SECRET person</rdf:li></rdf:Seq></dc:creator>
  </rdf:Description>
 </rdf:RDF>
</x:xmpmeta>
<?xpacket end="w"?>"""


def test_hidden_data_around_the_page():
    def finish(pdf, font):
        pdf.docinfo["/Title"] = "SECRET title"
        # Written by hand: pikepdf's open_metadata() needs lxml, which has no Android build.
        pdf.Root.Metadata = pdf.make_stream(XMP_WITH_SECRET, Type=Name.Metadata, Subtype=Name.XML)
        pdf.attachments["SECRET.txt"] = b"SECRET attachment"
        pdf.Root.OpenAction = Dictionary(S=Name.JavaScript, JS=String("app.alert('SECRET')"))
        pdf.Root.StructTreeRoot = pdf.make_indirect(Dictionary(Type=Name.StructTreeRoot, K=Dictionary(S=Name.P, Alt=String("SECRET"), T=String("SECRET"))))
        page = pdf.pages[0].obj
        page.PieceInfo = Dictionary(App=Dictionary(Private=pdf.make_stream(b"SECRET")))
        page.Thumb = pdf.make_stream(b"SECRET", Type=Name.XObject)
        page.AA = Dictionary(O=Dictionary(S=Name.JavaScript, JS=String("SECRET")))
        page.Annots = Array([
            Dictionary(Type=Name.Annot, Subtype=Name.Link, Rect=Array([10, 10, 60, 30]), A=Dictionary(S=Name.URI, URI=String("mailto:SECRET@example.com"))),
            Dictionary(Type=Name.Annot, Subtype=Name.Link, Rect=Array([10, 40, 60, 60]), A=Dictionary(S=Name.URI, URI=String("https://e.com/%53ECRET"))),
            Dictionary(Type=Name.Annot, Subtype=Name.Link, Rect=Array([10, 70, 60, 90]), A=Dictionary(S=Name.URI, URI=String("https://fine.example"))),
        ])  # fmt: skip
        with pdf.open_outline() as outline:
            outline.root.append(pikepdf.OutlineItem("About SECRET", 0))
            outline.root.append(pikepdf.OutlineItem("Chapter two", 1))

    out, _ = redact(make_pdf([text("a"), text("b")], pages=2, finish=finish), "secret")
    assert_gone(out, "SECRET", "%53ECRET")
    doc = pymupdf.open(stream=out)
    assert [t[1:] for t in doc.get_toc()] == [["[redacted]", 1], ["Chapter two", 2]]
    assert [link["uri"] for link in doc[0].get_links()] == ["https://fine.example"]


def test_old_revisions_are_not_carried_along(tmp_path):
    path = tmp_path / "old.pdf"
    path.write_bytes(make_pdf(text("SECRETOLD version")))
    doc = pymupdf.open(path)
    doc.update_stream(doc[0].get_contents()[0], text("new version"))
    doc.save(path, incremental=True, encryption=0)
    assert len(path.read_bytes().split(b"%%EOF")) > 2
    out, _ = redact(path.read_bytes(), "nothing")
    assert_gone(out, "SECRETOLD")


def picture(pdf, font, **extra):
    noise = np.random.default_rng(1).integers(90, 200, (200, 200, 3), dtype=np.uint8)
    image = pdf.make_stream(noise.tobytes())
    image.Type, image.Subtype, image.ColorSpace = Name.XObject, Name.Image, Name.DeviceRGB
    image.Width = image.Height = 200
    image.BitsPerComponent = 8
    return {"/XObject": Dictionary(Im=pdf.make_indirect(image))}


def images_in(data):
    doc = pymupdf.open(stream=data)
    for xref in range(1, doc.xref_length()):
        if doc.xref_is_image(xref):
            pix = pymupdf.Pixmap(doc, xref)
            yield np.frombuffer(pix.samples, np.uint8).reshape(pix.h, pix.w, pix.n)


def test_pixels_under_a_box_are_wiped():
    data = make_pdf(b"q 200 0 0 200 100 100 cm /Im Do Q", resources=picture)
    out, report = redact(data, boxes={0: [(150, 150, 200, 180)]})
    found = list(images_in(out))
    assert len(found) == 1 and report.verified
    assert (found[0][52:78, 52:98] == 255).all()  # wiped in the picture itself
    assert found[0][100:].std() > 10  # and only there


def shape_pdf(kind):
    """A picture whose shapes live in a mask, as compressed scans do."""
    blocks = np.random.default_rng(3).integers(0, 2, (20, 20)) * 255
    shape = np.kron(blocks, np.ones((10, 10))).astype(np.uint8)
    bits = np.packbits(shape > 0, axis=1).tobytes()
    if kind == "inline stencil":
        return shape, make_pdf(b"q 200 0 0 200 100 100 cm BI /W 200 /H 200 /BPC 1 /IM true /D [1 0] ID " + bits + b"\nEI Q")

    def res(pdf, font):
        def image(data, **keys):
            stream = pdf.make_stream(data)
            stream.Type, stream.Subtype, stream.Width, stream.Height = Name.XObject, Name.Image, 200, 200
            for key, value in keys.items():
                stream[Name("/" + key)] = value
            return pdf.make_indirect(stream)

        flat = dict(data=bytes(200 * 200 * 3), ColorSpace=Name.DeviceRGB, BitsPerComponent=8)
        if kind == "soft mask":
            picture = image(**flat, SMask=image(shape.tobytes(), ColorSpace=Name.DeviceGray, BitsPerComponent=8))
        elif kind == "hard mask":
            picture = image(**flat, Mask=image(bits, ImageMask=True, BitsPerComponent=1))
        else:
            picture = image(bits, ImageMask=True, BitsPerComponent=1)
        return {"/XObject": Dictionary(Im=picture)}

    return shape, make_pdf(b"q 200 0 0 200 100 100 cm /Im Do Q", resources=res)


@pytest.mark.parametrize("kind", ["soft mask", "hard mask", "stencil", "inline stencil"])
def test_shapes_hidden_in_image_masks(kind):
    _shape, data = shape_pdf(kind)
    out, report = redact(data, boxes={0: [(150, 150, 250, 200)]})
    for image in images_in(out):
        h, w = image.shape[:2]
        if (w, h) == (200, 200):
            assert image[52:98, 52:148].std() == 0  # nothing left under the box
    # ... and the rest of the picture still looks the way it did.
    before, after = (
        np.frombuffer(pymupdf.open(stream=d)[0].get_pixmap().samples, np.uint8).reshape(400, 400, 3).astype(int)
        for d in (data, out)
    )
    assert abs(before - after)[210:295, 105:295].mean() < (20 if report.flattened else 1)
    assert report.flattened == ([1] if kind == "inline stencil" else [])


def test_text_used_as_a_mask_is_flattened():
    def res(pdf, font):
        group = pdf.make_stream(b"1 g " + text("SECRET", y=200, size=40))
        group.Type, group.Subtype, group.BBox = Name.XObject, Name.Form, Array([0, 0, 400, 400])
        group.Group = Dictionary(S=Name.Transparency, CS=Name.DeviceGray)
        group.Resources = Dictionary(Font=Dictionary(F1=font))
        mask = Dictionary(Type=Name.Mask, S=Name.Luminosity, G=pdf.make_indirect(group))
        return {"/ExtGState": Dictionary(G=Dictionary(Type=Name.ExtGState, SMask=mask))}

    out, report = redact(make_pdf(b"/G gs 0 0 400 400 re f", resources=res), "secret")
    assert_gone(out, "SECRET")
    assert report.flattened == [1] and report.verified


def test_ocr_layer_on_a_scan_takes_the_pixels_along():
    body = b"q 200 0 0 200 100 100 cm /Im Do Q" + text("SECRET", x=120, y=200, extra=b"3 Tr")
    out, _ = redact(make_pdf(body, resources=picture), "secret")
    assert_gone(out, "SECRET")
    assert (next(images_in(out))[88:100, 25:90] == 255).all()


def scanned(words, layer=None, shift=(0, 0)):
    """A page that is only a picture of text, optionally with a sloppy hidden text layer."""
    sheet = pymupdf.open(stream=make_pdf(words))[0].get_pixmap(dpi=200)
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=400)
    page.insert_image(page.rect, pixmap=sheet)
    if layer:
        page.insert_text((layer[1] + shift[0], layer[2] + shift[1]), layer[0], fontsize=20, render_mode=3)
    return doc.tobytes()


def ink_left(data, area):
    """Dark pixels in an area of page 1, the black box itself not counted."""
    shot = pymupdf.open(stream=data)[0].get_pixmap(dpi=200)
    page = np.frombuffer(shot.samples, np.uint8).reshape(shot.height, shot.width, 3)[:, :, 0]
    x0, y0, x1, y1 = (round(v * 200 / 72) for v in area)
    part = page[y0:y1, x0:x1]
    solid = part == 0
    # One pixel extra, because the edge of the box itself is blurred.
    rows, columns = (np.convolve(solid.mean(axis=i) > 0.3, [1, 1, 1], "same") > 0 for i in (1, 0))
    return int(((part < 200) & ~(rows[:, None] & columns[None, :])).sum())


@pytest.mark.parametrize("shift", [(0, 0), (0, 4), (0, -4), (3, 3), (-3, -3), (5, 0), (-5, 2), (8, -2)])
def test_no_letter_tips_stick_out_on_scans(shift):
    """Text layers made by scanners are often a few points off."""
    words = text("Jansen", x=120) + text("x", x=90) + text("other line", x=120, y=250)
    data = scanned(words, layer=("Jansen", 120, 100), shift=shift)
    assert ink_left(data, (110, 70, 230, 115)) > 500
    out, report = redact(data, "jansen")
    assert report.removed == 1 and report.verified
    assert ink_left(out, (110, 70, 230, 115)) == 0
    assert ink_left(out, (88, 70, 102, 115)) > 50  # and so is the word before
    assert ink_left(out, (90, 130, 230, 160)) > 500  # the next line is untouched


def test_box_on_one_copy_of_a_page_leaves_the_other_alone():
    source = load_pdf("x", make_pdf(text("SECRET words"), resources=picture))
    item = items_of(source)[0]
    boxed = PageItem(**{**item.__dict__, "boxes": ((40, 80, 130, 110),)})
    out, _ = build([item, boxed, item], {source.id: source}, Redaction([]))
    pages = [page.get_text() for page in pymupdf.open(stream=out)]
    assert "SECRET" in pages[0] and "SECRET" in pages[2] and "SECRET" not in pages[1] and "words" in pages[1]


def test_signature_sticking_out_of_a_box_is_flattened():
    curve = b"50 300 m " + b"".join(b"%d 350 %d 250 %d 300 c " % (60 + i, 70 + i, 80 + i) for i in range(0, 200, 30)) + b"S"
    out, report = redact(make_pdf(curve + text("body", y=100)), boxes={0: [(40, 50, 150, 150)]})
    assert report.flattened == [1] and report.verified
    assert not pymupdf.open(stream=out)[0].get_drawings()


def test_signature_fully_under_a_box_is_deleted():
    out, report = redact(make_pdf(b"50 300 m 60 350 70 250 80 300 c S" + text("body", y=100)), boxes={0: [(40, 40, 150, 180)]})
    assert report.flattened == []
    assert all(d["type"] == "f" and d["fill"] == (0, 0, 0) for d in pymupdf.open(stream=out)[0].get_drawings())


def test_redaction_marks_from_other_programs_are_applied():
    def finish(pdf, font):
        pdf.pages[0].obj.Annots = Array([pdf.make_indirect(Dictionary(Type=Name.Annot, Subtype=Name.Redact, Rect=Array([45, 290, 140, 325])))])

    out, report = redact(make_pdf(text("SECRET stays?") , finish=finish))
    assert_gone(out, "SECRET")
    assert report.boxes == 1


def test_type3_font():
    def res(pdf, font):
        glyph = pdf.make_stream(b"1000 0 0 0 750 750 d1 0 0 750 750 re f")
        chars = {c: i for i, c in enumerate("SECRTxyz")}
        t3 = Dictionary(
            Type=Name.Font, Subtype=Name.Type3, FontBBox=Array([0, 0, 750, 750]), FontMatrix=Array([0.001, 0, 0, 0.001, 0, 0]),
            FirstChar=0, LastChar=127, Widths=Array([1000] * 128), CharProcs=Dictionary({f"/g{c}": glyph for c in chars}),
            Encoding=Dictionary(Type=Name.Encoding, Differences=Array([x for c in chars for x in (ord(c), Name(f"/g{c}"))])),
            ToUnicode=pdf.make_stream(b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap /CMapName /X def 1 begincodespacerange <00> <FF> endcodespacerange 1 beginbfrange <20> <7E> <0020> endbfrange endcmap end end"),
        )  # fmt: skip
        return {"/Font": Dictionary(T3=pdf.make_indirect(t3), F1=font)}

    out, report = redact(make_pdf(b"BT /T3 20 Tf 20 300 Td (xyzSECRETxyz) Tj ET", resources=res), "secret")
    assert report.removed == 1
    assert_gone(out, "SECRET")
    assert poppler(out).count("xyz") == 2


def test_text_in_a_tiling_pattern_does_not_survive():
    def res(pdf, font):
        tile = pdf.make_stream(text("SECRET", x=0, y=10))
        tile.Type, tile.PatternType, tile.PaintType, tile.TilingType = Name.Pattern, 1, 1, 1
        tile.BBox, tile.XStep, tile.YStep = Array([0, 0, 100, 40]), 100, 40
        tile.Resources = Dictionary(Font=Dictionary(F1=font))
        return {"/Pattern": Dictionary(P1=pdf.make_indirect(tile))}

    out, _report = redact(make_pdf(b"/Pattern cs /P1 scn 50 50 300 300 re f", resources=res), "secret")
    assert_gone(out, "SECRET")


def test_flatten_option_leaves_no_text():
    out, report = redact(make_pdf([text("one SECRET"), text("two")], pages=2), "secret", flatten=True)
    doc = pymupdf.open(stream=out)
    assert report.flattened == [1] and not doc[0].get_text().strip() and "two" in doc[1].get_text()
    assert pixel(out, 130, 95) == (0, 0, 0)


def test_jpeg_metadata_is_stripped():
    from PIL import Image

    buffer = io.BytesIO()
    exif = Image.Exif()
    exif[0x013B] = "SECRET photographer"
    Image.new("RGB", (64, 64), (10, 200, 30)).save(buffer, "JPEG", exif=exif, comment=b"SECRET comment")
    assert b"SECRET" in buffer.getvalue()
    clean = strip_jpeg_metadata(buffer.getvalue())
    assert b"SECRET" not in clean
    assert Image.open(io.BytesIO(clean)).getpixel((5, 5)) == Image.open(buffer).getpixel((5, 5))


def test_password_protected_file():
    doc = pymupdf.open(stream=make_pdf(text("SECRET inside")))
    locked = doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="pw", owner_pw="own")
    with pytest.raises(PasswordNeeded) as first:
        load_pdf("x", locked)
    with pytest.raises(PasswordNeeded) as second:
        load_pdf("x", locked, "nope")
    assert not first.value.wrong and second.value.wrong
    source = load_pdf("x", locked, "pw")
    out, _ = build(items_of(source), {source.id: source}, Redaction(rules("secret")))
    assert_gone(out, "SECRET")
    assert "inside" in poppler(out)


@pytest.mark.parametrize("seed", range(12))
def test_random_documents(seed):
    """Only the configured words disappear; every other word survives."""
    import random

    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import Paragraph, SimpleDocTemplate

    rng = random.Random(seed)
    if "Vera" not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont("Vera", "Vera.ttf"))
    secrets = ["Jan", "Jansen", "NL12ABNA0123456789", "06-12345678", "José"]
    filler = ["invoice", "wijzigen", "office", "flow", "AVATAR", "tótal", "1234", "kl.", "(see)", "e.g.", "Waalwijk"]
    words = [rng.choice(secrets) if rng.random() < 0.1 else rng.choice(filler) for _ in range(700)]
    style = ParagraphStyle("x", fontName=rng.choice(["Helvetica", "Times-Roman", "Vera", "Courier"]), fontSize=rng.choice([6, 9, 12]), leading=rng.choice([7, 10, 13]), alignment=rng.choice([0, 1, 2, 4]))
    buffer = io.BytesIO()
    SimpleDocTemplate(buffer, pagesize=A4).build([Paragraph(" ".join(words), style)])
    out, report = redact(buffer.getvalue(), *secrets)
    assert_gone(out, *secrets)
    assert report.removed == sum(w in secrets for w in words)
    assert not report.flattened
    expected = [w for w in words if w not in secrets]
    # Readers disagree about spaces, so compare the letters.
    assert "".join(poppler(out, raw=True).split()) == "".join(expected)


def test_the_verifier_itself_notices_leaks():
    """If the checker were blind, "verified" would mean nothing."""
    from docknife.export import verify

    def problems(data, boxes=None):
        source = load_pdf("x", data)
        return [p.what for p in verify(data, rules("secret"), items_of(source, boxes))]

    def titled(pdf, font):
        pdf.docinfo["/Title"] = "SECRET"

    def linked(pdf, font):
        pdf.pages[0].obj.Annots = Array([Dictionary(Type=Name.Annot, Subtype=Name.Link, Rect=Array([1, 1, 9, 9]), A=Dictionary(S=Name.URI, URI=String("http://SECRET")))])

    assert problems(make_pdf(text("fine"))) == []
    assert problems(make_pdf(text("a SECRET"))) == ["text on page 1"]
    assert "document properties" in problems(make_pdf(text("a"), finish=titled))
    assert "a link, bookmark or other hidden text" in problems(make_pdf(text("a"), finish=linked))
    assert "alternate text on page 1" in problems(make_pdf(b"/S <</ActualText (x)>> BDC " + text("a") + b"EMC"))
    assert problems(make_pdf(text("other")), {0: [(45, 80, 110, 110)]}) == ["text under a box on page 1"]


@pytest.mark.parametrize("rule", ["Zoë", "Zoe"])
@pytest.mark.parametrize("accent_first", [True, False])
def test_accents_drawn_as_loose_characters(rule, accent_first):
    """TeX files draw ë as ¨ and e on top of each other."""
    accent, letter = b"1 0 0 1 %d 300 Tm (\xa8) Tj ", b"1 0 0 1 %d 300 Tm (e) Tj "
    pair = (accent % 85 + letter % 83) if accent_first else (letter % 83 + accent % 85)
    body = b"BT /F1 20 Tf 1 0 0 1 35 300 Tm (Hi Z) Tj 1 0 0 1 72 300 Tm (o) Tj " + pair + b"1 0 0 1 100 300 Tm (bye) Tj ET"
    out, report = redact(make_pdf(body), rule)
    assert report.removed == 1 and report.verified
    assert poppler(out).split() == ["Hi", "bye"]


def test_text_behind_a_removed_word_stays_put():
    """PyMuPDF 2.0 to 2.2 shift it. Word and LibreOffice write text exactly like this."""
    body = b"BT /F1 12 Tf 50 300 Td [(Dear SECRET and)1( others) 1(, hello there)] TJ ET"
    before = make_pdf(body)
    out, report = redact(before, "secret")
    where = [
        [round(w[0], 1) for w in pymupdf.open(stream=d)[0].get_text("words") if w[4] in ("and", "others,", "there")]
        for d in (before, out)
    ]
    assert not report.flattened and len(where[0]) == 3 and where[0] == pytest.approx(where[1], abs=0.2)


def test_accented_rule_does_not_find_the_plain_word():
    out, report = redact(make_pdf(text("een of één")), "één")
    assert report.removed == 1 and "een of" in poppler(out)


def test_second_engine_covers_for_the_first(monkeypatch):
    """Blind the main engine completely: the text must still be found, and not slip through."""
    from docknife import export, source

    monkeypatch.setattr(source, "find_hits", lambda *a: [])
    monkeypatch.setattr(export, "find_hits", lambda *a: [])
    out, report = redact(make_pdf(text("Dear SECRET, hello")), "secret")
    assert_gone(out, "SECRET")
    assert report.verified and pixel(out, 130, 95) == (0, 0, 0)

    # And if it is only noticed at the very end, the page becomes a blacked-out picture.
    monkeypatch.setattr(source.Source, "second_opinion", lambda *a: [])
    out, report = redact(make_pdf(text("Dear SECRET, hello")), "secret")
    assert_gone(out, "SECRET")
    assert report.flattened == [1] and pixel(out, 130, 95) == (0, 0, 0) and pixel(out, 60, 92) != (0, 0, 0)

"""The engine as both apps see it: docknife.api, used without any UI toolkit."""

import ast
from pathlib import Path

import pymupdf
import pytest
from helpers import assert_gone, make_pdf, poppler, text

from docknife import api
from docknife.export import PageItem
from docknife.rules import Rule, RuleError
from docknife.settings import Settings

PACKAGE = Path(api.__file__).parent
UI_MODULES = ("PySide6", "PyQt5", "PyQt6", "docknife.ui")


def test_engine_never_imports_a_ui():
    """Android runs the same engine without Qt. Only docknife/ui and the desktop start-up may import it."""
    for path in PACKAGE.rglob("*.py"):
        relative = path.relative_to(PACKAGE)
        if relative.parts[0] == "ui" or relative.name == "__main__.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [("." * node.level) + (node.module or "")]
            else:
                continue
            for name in names:
                assert not name.startswith(UI_MODULES) and not name.lstrip(".").startswith("ui"), f"{relative}: {name}"


def session_with(tmp_path, *texts, pages=1):
    path = tmp_path / "letter.pdf"
    path.write_bytes(make_pdf([text(t) for t in texts], pages=pages))
    session = api.Session(Settings(path=tmp_path / "settings.json"))
    session.add([session.open(str(path))])
    return session, str(path)


def scan_all(session):
    while session.scan_next():
        pass


def test_rules_matches_and_export(tmp_path):
    session, original = session_with(tmp_path, "Call SECRET now", "nothing here", pages=2)
    session.settings.rules = [Rule("secret")]
    session.update_rules()
    assert session.marks().complete is False
    scan_all(session)
    marks = session.marks()
    first = session.workspace.items[0].uid
    assert marks.complete and marks.something and marks.found == (1, 1) and list(marks.per_page) == [first]
    assert sum(marks.counts.values()) == 1 and marks.black[first]

    items = list(session.workspace.items)
    redaction = session.redaction(items)
    assert redaction is not None and session.blind_pages(items, redaction) == []
    assert session.is_open_file(original)
    assert session.suggested_stem(items, True) == "letter_redacted"
    assert session.name_gives_away("my_secret_file.pdf", redaction)
    assert not session.name_gives_away("letter_redacted.pdf", redaction)

    out = tmp_path / "out.pdf"
    report = session.export(items, redaction, str(out))
    data = out.read_bytes()
    assert_gone(data, "SECRET")
    assert "nothing here" in poppler(data) and report.removed == 1
    assert "1 match removed on page 1." in api.describe(report, redaction, [])


def test_a_broken_rule_stops_export_but_not_the_others(tmp_path):
    session, _ = session_with(tmp_path, "SECRET")
    session.settings.rules = [Rule("secret"), Rule("(", regex=True)]
    session.update_rules()
    assert not session.rules_ok and len(session.rules) == 1
    scan_all(session)
    assert session.marks().found == (1, 1)
    with pytest.raises(RuleError):
        session.redaction(list(session.workspace.items))


def test_plain_export_when_redaction_is_off(tmp_path):
    session, _ = session_with(tmp_path, "SECRET")
    session.settings.rules = [Rule("secret")]
    session.settings.redact = False
    session.update_rules()
    scan_all(session)
    assert session.marks().black == {} and session.redaction(list(session.workspace.items)) is None


def test_render_png_is_the_page_as_shown(tmp_path):
    session, _ = session_with(tmp_path, "hello")
    session.workspace.rotate({session.workspace.items[0].uid}, 90)
    item = session.workspace.items[0]
    picture = pymupdf.Pixmap(api.render_png(item, session.workspace.sources, 0.5))
    assert (picture.width, picture.height) == (200, 200)  # 400 x 400 pt page
    blank = PageItem(None, 0, 90, (0, 0, 100, 300), 100, 300)
    picture = pymupdf.Pixmap(api.render_png(blank, {}, 1))
    assert (picture.width, picture.height) == (300, 100) and set(picture.samples) == {255}


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_geometry_round_trip(rotation):
    item = PageItem(1, 0, rotation, (10, 20, 210, 320), 400, 400)
    m = api.base_to_view(item, 2)
    w, h = api.view_size(item)
    corners = api.map_box(m, item.crop)
    assert corners == pytest.approx((0, 0, 2 * w, 2 * h))
    box = (30, 40, 60, 100)
    assert api.map_box(api.invert(m), api.map_box(m, box)) == pytest.approx(box)


def test_turned_page_maps_like_the_reader_sees_it():
    item = PageItem(1, 0, 90, (0, 0, 200, 100), 200, 100)
    # Turned clockwise: the top-left corner of the page ends up top-right.
    assert api.map_box(api.base_to_view(item), (0, 0, 10, 10)) == pytest.approx((90, 0, 100, 10))


def test_crop_margins_follow_the_turned_page(tmp_path):
    session, _ = session_with(tmp_path, "hello")
    uid = session.workspace.items[0].uid
    session.workspace.rotate({uid}, 90)
    item = session.workspace.items[0]
    session.workspace.set_crop(session.crops([item], (10, 20, 30, 40)))
    assert session.crop_margins(session.workspace.items[0]) == pytest.approx((10, 20, 30, 40))
    # Never crop a page away entirely.
    session.workspace.set_crop(session.crops([item], (900, 900, 900, 900)))
    w, h = api.view_size(session.workspace.items[0])
    assert w >= 10 and h >= 10


def test_page_list_words():
    assert api.pages_text([3]) == "Page 3"
    assert api.pages_text([1, 2, 3, 7]) == "Pages 1–3 and 7"
    assert api.count_text(1, "match", "matches") == "1 match" and api.count_text(2, "page") == "2 pages"


def test_adding_rules_like_both_apps_do(tmp_path):
    settings = Settings(path=tmp_path / "settings.json")
    assert api.add_typed_rule(settings, "   ") is None
    first = api.add_typed_rule(settings, " Jan ")
    first.enabled = False
    assert api.add_typed_rule(settings, "Jan") is first and first.enabled and len(settings.rules) == 1
    iban = api.add_preset_rule(settings, "IBAN")
    assert iban.regex and iban.match_case and iban.label == "IBAN"
    assert api.add_preset_rule(settings, "IBAN") is iban and len(settings.rules) == 2
    assert api.rule_problem(settings.rules) == ""
    settings.rules.append(Rule("(", regex=True))
    assert api.rule_problem(settings.rules).startswith("“(” can't be used")

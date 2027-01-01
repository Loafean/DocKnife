"""The Android app's JSON layer over docknife.api, run on the desktop."""

import json
import sys
from pathlib import Path

import pymupdf
import pytest
from helpers import assert_gone, make_pdf, text

BRIDGE = Path(__file__).resolve().parent.parent / "android" / "app" / "src" / "main" / "python"
if not BRIDGE.is_dir():
    pytest.skip("Android sources not here", allow_module_level=True)
sys.path.insert(0, str(BRIDGE))
from docknife_bridge import Bridge  # noqa: E402


class Steps:
    def __init__(self, cancel=False):
        self.cancel, self.seen = cancel, []

    def step(self, done, total, what):
        self.seen.append((done, total, what))
        return self.cancel


def test_open_rules_boxes_and_export(tmp_path):
    pdf = tmp_path / "letter.pdf"
    pdf.write_bytes(make_pdf([text("Call SECRET now"), text("page two")], pages=2))
    bridge = Bridge(str(tmp_path / "files"))
    opened = json.loads(bridge.open(str(pdf), None, -1))
    assert opened["status"] == "ok" and len(opened["added"]) == 2
    first, second = opened["added"]

    assert bridge.add_rule("secret")
    while bridge.scan_next():
        pass
    state = json.loads(bridge.state())
    assert [p["count"] for p in state["pages"]] == [1, 0] and state["complete"] and state["places"] == 1
    assert [(p["origin"], p["file"]) for p in state["pages"]] == [("1/2", ""), ("2/2", "")]
    assert json.loads(bridge.static_info())["presets"][0][0] == "Any country"
    assert state["rules"][0]["found"] == 1 and state["rules"][0]["whole_word"] is False
    assert (tmp_path / "files" / "settings.json").exists()

    # A box drawn on the turned page lands where it was drawn.
    bridge.rotate(json.dumps([second]), 90)
    bridge.set_boxes(second, json.dumps([[10, 20, 110, 60]]), "Draw box")
    assert json.loads(bridge.page_boxes(second))["boxes"] == [pytest.approx([10, 20, 110, 60])]

    picture = pymupdf.Pixmap(bridge.render(first, 0.25))
    assert (picture.width, picture.height) == (100, 100)

    ready = json.loads(bridge.prepare_export("[]"))
    assert ready == {"status": "ok", "redacting": True, "blind": "", "name": "letter_redacted", "pages": 2}
    assert bridge.name_gives_away("secret.pdf") and not bridge.name_gives_away("letter_redacted.pdf")
    steps = Steps()
    out = tmp_path / "out.pdf"
    done = json.loads(bridge.export("[]", str(out), steps))
    assert done["status"] == "ok" and done["pages"] == 2 and "1 match removed" in done["summary"]
    assert steps.seen and not json.loads(bridge.state())["modified"]
    assert_gone(out.read_bytes(), "SECRET")

    cancelled = json.loads(bridge.export("[]", str(tmp_path / "no.pdf"), Steps(cancel=True)))
    assert cancelled["status"] == "cancelled" and not (tmp_path / "no.pdf").exists()


def test_password_and_broken_files(tmp_path):
    import pikepdf

    locked = tmp_path / "locked.pdf"
    with pikepdf.open(__import__("io").BytesIO(make_pdf(text("x")))) as pdf:
        pdf.save(locked, encryption=pikepdf.Encryption(owner="o", user="pw"))
    bridge = Bridge(str(tmp_path / "files"))
    assert json.loads(bridge.open(str(locked), None, -1)) == {"status": "password", "wrong": False}
    assert json.loads(bridge.open(str(locked), "nope", -1)) == {"status": "password", "wrong": True}
    assert json.loads(bridge.open(str(locked), "pw", -1))["status"] == "ok"
    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"%PDF-1.4 rubbish")
    assert json.loads(bridge.open(str(broken), None, -1))["status"] == "error"


def test_broken_rule_blocks_export(tmp_path):
    bridge = Bridge(str(tmp_path / "files"))
    rule = bridge.add_rule("(")
    bridge.set_rule(rule, "regex", True)
    assert "can't be used" in json.loads(bridge.state())["ruleProblem"]
    pdf = tmp_path / "a.pdf"
    pdf.write_bytes(make_pdf(text("x")))
    bridge.open(str(pdf), None, -1)
    assert json.loads(bridge.prepare_export("[]"))["status"] == "rule"
    with pytest.raises(ValueError):
        bridge.set_rule(rule, "text", True)


def test_groups(tmp_path):
    bridge = Bridge(str(tmp_path / "files"))
    jan, piet = bridge.add_rule("Jan"), bridge.add_rule("Piet")
    group = bridge.save_group("", "Family", json.dumps([jan]))
    assert group and bridge.save_group("", "family", "[]") == ""
    anna = bridge.add_rule("Anna", group)
    state = json.loads(bridge.state())
    assert state["groups"] == [{"id": group, "name": "Family", "enabled": True, "collapsed": False}]
    assert [(r["id"], r["group"]) for r in state["rules"]] == [(piet, ""), (jan, group), (anna, group)]

    assert bridge.save_group(group, "Relatives", json.dumps([piet, anna])) == group
    bridge.move_rule(anna, "")
    bridge.set_group(group, "enabled", False)
    again = json.loads(Bridge(str(tmp_path / "files")).state())
    assert again["groups"][0]["name"] == "Relatives" and not again["groups"][0]["enabled"]
    assert {r["text"]: r["group"] for r in again["rules"]} == {"Jan": "", "Anna": "", "Piet": group}
    with pytest.raises(ValueError):
        bridge.set_group(group, "name", True)
    bridge.remove_group(group)
    assert json.loads(bridge.state())["groups"] == [] and len(json.loads(bridge.state())["rules"]) == 3

"""Operate the real window, off screen."""

import json
import os
import sys
from pathlib import Path

import pikepdf
import pymupdf
import pytest
from helpers import assert_gone, make_pdf, poppler, text
from pikepdf import Array, Dictionary, Name
from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QDropEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMessageBox
from test_redaction import picture

from docknife.rules import PRESETS
from docknife.settings import Settings
from docknife.ui import main_window as mw
from docknife.ui.grid import PAGES_MIME
from docknife.ui.viewer import PageViewer


@pytest.fixture(scope="session")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def said(monkeypatch):
    """Message boxes answer themselves and leave a note of what they said."""
    notes = []

    def static(answer):
        return lambda parent, title, body, *a, **k: (notes.append(f"{title}: {body}"), answer)[1]

    for name in ("warning", "critical", "information"):
        monkeypatch.setattr(QMessageBox, name, static(QMessageBox.StandardButton.Ok))
    monkeypatch.setattr(QMessageBox, "question", static(QMessageBox.StandardButton.Yes))
    monkeypatch.setattr(QMessageBox, "exec", lambda self: notes.append(f"{self.windowTitle()}: {self.text()} {self.informativeText()}"))
    return notes


@pytest.fixture(autouse=True)
def no_errors_behind_the_scenes(monkeypatch):
    """Qt swallows exceptions raised while painting or handling events."""
    errors = []
    monkeypatch.setattr(sys, "excepthook", lambda *a: errors.append(a))
    yield
    assert not errors, errors


@pytest.fixture
def window(app, tmp_path, said):
    w = mw.MainWindow(Settings.load(tmp_path / "cfg" / "settings.json"))
    w.show()
    w.activateWindow()
    QTest.qWaitForWindowActive(w)
    yield w
    w.workspace.mark_saved()
    w.close()


def settle(w):
    for _ in range(500):
        QTest.qWait(5)
        if w.session.unscanned() is None and not w.grid.busy() and not w._scan_timer.isActive():
            return
    raise AssertionError("never finished scanning")


def write(path, data):
    path.write_bytes(data)
    return str(path)


def three(tmp_path, name="three.pdf"):
    return write(tmp_path / name, make_pdf([text(f"page {n} SECRET") for n in "abc"], pages=3))


def order(w):
    out = []
    for item in w.workspace.items:
        out.append("blank" if item.source is None else f"{w.workspace.sources[item.source].name[0]}{item.page}")
    return out


def add_rule(w, string):
    w.panel.entry.setText(string)
    QTest.keyClick(w.panel.entry, Qt.Key.Key_Return)


def save_to(monkeypatch, *paths):
    answers = iter(map(str, paths))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (next(answers), ""))


def test_rules_survive_a_restart(app, tmp_path, said):
    path = tmp_path / "cfg" / "settings.json"
    first = mw.MainWindow(Settings.load(path))
    add_rule(first, "Jan Jansen")
    first.panel.checks["whole_word"].setChecked(True)
    add_rule(first, "only today")
    first.panel.checks["remember"].setChecked(False)
    first.panel._add_preset("IBAN")
    first.close()

    second = mw.MainWindow(Settings.load(path))
    assert [(r.text, r.whole_word, r.enabled) for r in second.settings.rules] == [("Jan Jansen", True, True), (PRESETS["IBAN"], False, True)]
    assert second.panel.list.topLevelItem(1).text(0) == "IBAN"
    assert "only today" not in path.read_text()
    second.close()


def test_damaged_settings_are_kept_aside(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text('{"rules": [{"text": "precious"')
    settings = Settings.load(path)
    assert settings.rules == [] and settings.problem
    settings.save()
    assert any("precious" in p.read_text() for p in tmp_path.glob("settings-unreadable-*.json"))


def test_arrange_undo_redo(window, tmp_path):
    w = window
    w.open_files([three(tmp_path, "a.pdf"), three(tmp_path, "b.pdf")])
    uid = {name: item.uid for name, item in zip(order(w), w.workspace.items, strict=True)}
    w.grid.pages_moved.emit({uid["a0"], uid["b2"]}, 4)
    assert order(w) == ["a1", "a2", "b0", "a0", "b2", "b1"]
    assert w.grid.selected_uids() == {uid["a0"], uid["b2"]}
    w.a_right.trigger()
    assert [i.rotation for i in w.workspace.items] == [0, 0, 0, 90, 90, 0]
    w.grid.setFocus()
    QTest.keyClick(w.grid, Qt.Key.Key_Delete)
    assert order(w) == ["a1", "a2", "b0", "b1"]
    for _ in range(3):
        w.a_undo.trigger()
    assert order(w) == ["a0", "a1", "a2", "b0", "b1", "b2"]
    for _ in range(3):
        w.a_redo.trigger()
    assert order(w) == ["a1", "a2", "b0", "b1"]
    w.grid.select_uids({uid["a1"]})
    w.a_cut.trigger()
    w.grid.select_uids({uid["b0"]})
    w.a_paste.trigger()
    w.a_duplicate.trigger()
    w.a_blank.trigger()
    assert order(w) == ["a2", "b0", "a1", "a1", "blank", "b1"]
    w.grid.selectAll()
    w.a_reverse.trigger()
    assert order(w) == ["b1", "blank", "a1", "a1", "b0", "a2"]


def test_delete_key_in_the_rule_field_spares_the_pages(window, tmp_path):
    window.open_files([three(tmp_path)])
    window.grid.selectAll()
    window.panel.entry.setText("abc")
    window.panel.entry.setFocus()
    window.panel.entry.selectAll()
    QTest.keyClick(window.panel.entry, Qt.Key.Key_Delete)
    assert len(window.workspace.items) == 3 and window.panel.entry.text() == ""


def drop(w, mime, point):
    event = QDropEvent(QPointF(point), Qt.DropAction.MoveAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    w.grid.dropEvent(event)


def test_drop_position(window, tmp_path):
    w = window
    w.open_files([write(tmp_path / "many.pdf", make_pdf([text(str(i)) for i in range(9)], pages=9))])
    settle(w)
    rects = [w.grid.visualRect(w.grid.pages.index(i)) for i in range(9)]
    columns = w.grid._columns()
    assert columns > 1 and rects[columns].top() > rects[0].top()
    assert w.grid.position_at(rects[1].center() + QPoint(-20, 0)) == 1
    assert w.grid.position_at(rects[1].center() + QPoint(20, 0)) == 2
    assert w.grid.position_at(rects[columns].center() + QPoint(-20, 0)) == columns
    assert w.grid.position_at(rects[8].center() + QPoint(400, 0)) == 9

    for at in range(10):  # the marker that shows where pages will land
        w.grid._drop_at = at
        w.grid.viewport().repaint()
    assert not w.grid._drag_picture(3).isNull()

    mime = QMimeData()
    mime.setData(PAGES_MIME, str(w.workspace.items[0].uid).encode())
    drop(w, mime, rects[2].center() + QPoint(30, 0))
    assert [i.page for i in w.workspace.items[:4]] == [1, 2, 0, 3]

    files = QMimeData()
    files.setUrls([QUrl.fromLocalFile(three(tmp_path, "x.pdf"))])
    drop(w, files, rects[0].center() + QPoint(-30, 0))
    assert order(w)[:4] == ["x0", "x1", "x2", "m1"]


def test_export_redacted(window, tmp_path, monkeypatch, said):
    w = window
    w.open_files([three(tmp_path)])
    add_rule(w, "secret")
    settle(w)
    assert w.panel.list.topLevelItem(0).text(1) == "3"
    assert "3 places to redact on 3 pages" in w.status.text()
    assert w.a_export.iconText() == "Export redacted"
    w.grid.select_uids({w.workspace.items[0].uid})
    w.a_delete.trigger()
    target = tmp_path / "out.pdf"
    save_to(monkeypatch, target)
    assert w.workspace.modified
    w.a_export.trigger()
    assert not w.workspace.modified
    assert_gone(target.read_bytes(), "SECRET")
    assert poppler(target.read_bytes()).split() == ["page", "b", "page", "c"]
    assert "scan" not in said[-1]
    assert "2 matches removed on pages 1, 2" in said[-1] and "find nothing" in said[-1]
    assert not list(tmp_path.glob(".docknife-*"))


def test_plain_export_keeps_text_links_bookmarks_and_forms(window, tmp_path, monkeypatch):
    def finish(pdf, font):
        pages = pdf.pages
        pdf.docinfo["/Title"] = "My title"
        pages[0].obj.Annots = Array([
            Dictionary(Type=Name.Annot, Subtype=Name.Link, Rect=Array([10, 10, 60, 30]), A=Dictionary(S=Name.URI, URI=pikepdf.String("https://e.com"))),
            Dictionary(Type=Name.Annot, Subtype=Name.Link, Rect=Array([10, 40, 60, 60]), Dest=Array([pages[2].obj, Name.Fit])),
        ])  # fmt: skip
        field = pdf.make_indirect(Dictionary(Type=Name.Annot, Subtype=Name.Widget, FT=Name.Tx, T=pikepdf.String("f"), V=pikepdf.String("val"), Rect=Array([50, 100, 200, 120]), DA=pikepdf.String("/F1 12 Tf 0 g"), F=4))
        pages[1].obj.Annots = Array([field])
        pdf.Root.AcroForm = Dictionary(Fields=Array([field]), DR=Dictionary(Font=Dictionary(F1=font)))
        with pdf.open_outline() as outline:
            outline.root.append(pikepdf.OutlineItem("One", 0))
            outline.root.append(pikepdf.OutlineItem("Three", 2))

    w = window
    w.open_files([write(tmp_path / "full.pdf", make_pdf([text(f"SECRET {n}") for n in "abc"], pages=3, finish=finish))])
    add_rule(w, "secret")
    w.panel.active.setChecked(False)
    assert w.a_export.iconText() == "Export without redacting"
    w.workspace.move({w.workspace.items[2].uid}, 0)
    target = tmp_path / "plain.pdf"
    save_to(monkeypatch, target)
    w.a_export.trigger()
    doc = pymupdf.open(target)
    assert [p.get_text().split()[:2] for p in doc] == [["SECRET", "c"], ["SECRET", "a"], ["SECRET", "b"]]
    assert doc.metadata["title"] == "My title"
    assert sorted((t[1], t[2]) for t in doc.get_toc()) == [("One", 2), ("Three", 1)]
    links = doc[1].get_links()
    assert links[0]["uri"] == "https://e.com" and links[1]["page"] == 0
    assert [f.field_value for f in doc[2].widgets()] == ["val"]


def test_original_is_never_overwritten(window, tmp_path, monkeypatch, said):
    source = three(tmp_path)
    before = open(source, "rb").read()
    window.open_files([source])
    add_rule(window, "secret")
    other = tmp_path / "other.pdf"
    save_to(monkeypatch, source, other)
    window.a_export.trigger()
    assert open(source, "rb").read() == before and other.exists()
    assert any("original is kept" in note for note in said)


def test_broken_rule_blocks_the_export(window, tmp_path, monkeypatch, said):
    window.open_files([three(tmp_path)])
    add_rule(window, "secret(")
    window.panel.checks["regex"].setChecked(True)
    assert window.panel.error.isVisible()
    target = tmp_path / "no.pdf"
    save_to(monkeypatch, target)
    window.a_export.trigger()
    assert not target.exists() and "Nothing was exported" in said[-1]


def answer_name(monkeypatch, *names):
    answers = iter(names)
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: (next(answers), True))


def rows(w):
    """The list of rules as shown: (text, group it is under, ticked, number found)."""
    return [
        (r.text(0), r.parent().text(0) if r.parent() else "", r.checkState(0) == Qt.CheckState.Checked, r.text(1))
        for r in w.panel._rows()
    ]


def test_groups_in_the_panel(window, tmp_path, monkeypatch):
    w, panel = window, window.panel
    w.open_files([write(tmp_path / "a.pdf", make_pdf(text("Jan Piet Anna")))])
    add_rule(w, "Anna")
    assert not panel.target.isVisible() and not panel.group.isVisible()
    answer_name(monkeypatch, "Family", "family", "Work")
    panel._new_group()
    assert panel.target.isVisible() and panel.target.currentText() == "Family" and panel.group_options.isVisible()
    add_rule(w, "Jan")
    add_rule(w, "Piet")
    settle(w)
    assert rows(w) == [
        ("Anna", "", True, "1"), ("Family", "", True, "2"), ("Jan", "Family", True, "1"), ("Piet", "Family", True, "1"),
    ]  # fmt: skip

    # Off as one, with every rule's own tick kept.
    family = panel.list.topLevelItem(1)
    family.setCheckState(0, Qt.CheckState.Unchecked)
    settle(w)
    assert [r[2:] for r in rows(w)] == [(True, "1"), (False, ""), (True, ""), (True, "")]
    assert [r.text for r in w.settings.active_rules()] == ["Anna"]
    family.setCheckState(0, Qt.CheckState.Checked)
    settle(w)

    # A taken name ("family") is asked again.
    panel._new_group()
    assert [g.name for g in w.settings.groups] == ["Family", "Work"] and panel.target.currentText() == "Work"
    family = panel.list.topLevelItem(1)
    family.setText(0, "work")
    assert family.text(0) == "Family"
    family.setText(0, "Relatives")
    assert panel.target.itemText(1) == "Relatives"

    # Several at once: through the option below the list, and by dropping them.
    family.child(0).setSelected(True)
    family.child(1).setSelected(True)
    panel.list.topLevelItem(2).setSelected(False)
    assert panel.options.title() == "2 rules selected" and not panel.checks["regex"].isVisible()
    panel.group.setCurrentIndex(0)
    panel.group.activated.emit(0)
    assert [r[1] for r in rows(w)] == [""] * 5 and len(panel._selected_rules()) == 2
    work = panel.list.topLevelItem(4)
    drop_event = QDropEvent(QPointF(panel.list.visualItemRect(work).center()), Qt.DropAction.MoveAction,
                            panel.list.mimeData(panel.list.selectedItems()), Qt.MouseButton.LeftButton,
                            Qt.KeyboardModifier.NoModifier)  # fmt: skip
    monkeypatch.setattr(QDropEvent, "source", lambda self: panel.list)
    panel.list.dropEvent(drop_event)
    QTest.qWait(10)
    assert [r[:2] for r in rows(w)] == [("Anna", ""), ("Relatives", ""), ("Work", ""), ("Jan", "Work"), ("Piet", "Work")]

    # Removing the group keeps its rules; folding is remembered.
    panel.list.topLevelItem(1).setExpanded(False)
    panel.list.topLevelItem(2).setExpanded(False)
    assert w.settings.groups[1].collapsed
    panel._fill(w.settings.groups[1].id)
    assert not panel.list.topLevelItem(2).isExpanded()
    panel.list.setFocus()
    QTest.keyClick(panel.list, Qt.Key.Key_Delete)
    assert [r[:2] for r in rows(w)] == [("Anna", ""), ("Jan", ""), ("Piet", ""), ("Relatives", "")]


def test_menu_of_the_rules(window, monkeypatch):
    panel = window.panel
    add_rule(window, "Jan")
    add_rule(window, "Piet")
    answer_name(monkeypatch, "R&D")
    panel.list.selectAll()
    move, remove = panel._menu().actions()
    assert remove.text() == "Remove 2 rules"
    move.menu().actions()[-1].trigger()
    assert [r[:2] for r in rows(window)] == [("R&D", ""), ("Jan", "R&D"), ("Piet", "R&D")]
    assert [a.text() for a in panel._menu().actions()] == ["Rename…", "Remove group"]
    panel.list.clearSelection()
    assert panel._menu() is None
    panel._fill({r.id for r in window.settings.rules})
    panel._menu().actions()[-1].trigger()
    assert window.settings.rules == [] and len(window.settings.groups) == 1


def test_scans_are_flagged_and_stop_the_export(window, tmp_path, monkeypatch, said):
    scan = make_pdf(b"q 400 0 0 400 0 0 cm /Im Do Q", resources=picture)
    window.open_files([write(tmp_path / "scan.pdf", scan)])
    add_rule(window, "secret")
    settle(window)
    assert window.panel.warning.isVisible() and "Page 1" in window.panel.warning.text()
    target = tmp_path / "no.pdf"
    save_to(monkeypatch, target)
    window.a_export.trigger()  # the dialog is closed without choosing
    assert not target.exists() and "can't be searched" in said[-1]


@pytest.mark.skipif(mw.find_tessdata() is None, reason="no OCR language files")
def test_ocr_makes_rules_work_on_scans(window, tmp_path, monkeypatch, said):
    page = pymupdf.open(stream=make_pdf(text("Dear Mr Jansen") + text("keep this line", y=250)))[0]
    doc = pymupdf.open()
    sheet = doc.new_page(width=400, height=400)
    sheet.insert_image(sheet.rect, pixmap=page.get_pixmap(dpi=200))
    window.open_files([write(tmp_path / "scan.pdf", doc.tobytes())])
    add_rule(window, "jansen")
    settle(window)
    assert window.panel.ocr.isVisible()
    window.panel.ocr.click()
    settle(window)
    assert window.panel.list.topLevelItem(0).text(1) == "1" and not window.panel.ocr.isVisible()
    target = tmp_path / "out.pdf"
    save_to(monkeypatch, target)
    window.a_export.trigger()
    assert "Page 1 is a scan" in said[-1] and "Check by eye" in said[-1]
    window.open_files([str(target)])
    settle(window)
    window.panel.ocr.click()
    seen = window.workspace.sources[window.workspace.items[-1].source].ocr_text(0).readings[0].text
    assert "Jansen" not in seen and "Dear Mr" in seen and "keep this line" in seen


@pytest.mark.skipif(mw.find_tessdata() is None, reason="no OCR language files")
def test_ocr_from_a_folder_with_accents(tmp_path):
    folder = tmp_path / "José's apps é"
    folder.mkdir()
    (folder / "eng.traineddata").write_bytes((Path(mw.find_tessdata()[0]) / "eng.traineddata").read_bytes())
    from docknife.source import load_pdf

    here = os.getcwd()
    source = load_pdf("x", make_pdf(text("hello world")))
    source.run_ocr(0, "eng", str(folder))
    assert "hello world" in source.ocr_text(0).readings[0].text and os.getcwd() == here


def test_ocr_failure_is_reported(window, tmp_path, said):
    window.open_files([write(tmp_path / "scan.pdf", make_pdf(b"q 400 0 0 400 0 0 cm /Im Do Q", resources=picture))])
    settle(window)
    window.tessdata = (str(tmp_path), "xyz")
    window.run_ocr()
    assert "Reading the scans failed" in said[-1] and "OCR misreads" not in window.statusBar().currentMessage()


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_drawing_a_box_in_the_viewer(window, tmp_path, monkeypatch, rotation):
    """The box must land on the words the user dragged over, also on turned pages."""
    w = window
    body = text("SECRET", x=120, y=320) + text("visible", x=250, y=150)
    w.open_files([write(tmp_path / "r.pdf", make_pdf(body, Rotate=rotation, CropBox=Array([60, 40, 390, 360])))])
    viewer = PageViewer(w.workspace, 0, w._hit_boxes, w)
    viewer.show()
    QTest.qWait(20)
    from docknife.ui import render

    area = render.base_to_view(viewer.item, viewer.scale()).mapRect(render.to_rect((115, 60, 205, 90)))
    canvas = viewer.canvas
    start, end = (canvas.mapFromScene(p) for p in (area.topLeft(), area.bottomRight()))
    QTest.mousePress(canvas.viewport(), Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(canvas.viewport(), (start + end) / 2)
    QTest.mouseMove(canvas.viewport(), end)
    QTest.mouseRelease(canvas.viewport(), Qt.MouseButton.LeftButton, pos=end)
    assert len(viewer.item.boxes) == 1
    assert viewer.item.boxes[0] == pytest.approx((115, 60, 205, 90), abs=2)
    QTest.mouseClick(canvas.viewport(), Qt.MouseButton.LeftButton, pos=canvas.mapFromScene(area.center()))
    QTest.keyClick(canvas, Qt.Key.Key_Delete)
    assert viewer.item.boxes == ()
    w.workspace.undo()
    viewer.close()
    target = tmp_path / "boxed.pdf"
    save_to(monkeypatch, target)
    w.a_export.trigger()
    assert_gone(target.read_bytes(), "SECRET")
    assert "visible" in pymupdf.open(target)[0].get_text()


def test_crop_on_a_turned_page(window, tmp_path):
    w = window
    w.open_files([write(tmp_path / "c.pdf", make_pdf(text("x"), Rotate=90))])
    dialog = mw.CropDialog(w, w.session, list(w.workspace.items))
    dialog.fields["Left"].setValue(10)
    crop = next(iter(dialog.crops().values()))
    assert crop == pytest.approx((0, 0, 400, 400 - 10 * 72 / 25.4), abs=0.01)  # left when turned is bottom before


def test_password_prompt(window, tmp_path, monkeypatch):
    locked = pymupdf.open(stream=make_pdf(text("x"))).tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="pw", owner_pw="o")
    answers = iter([("wrong", True), ("pw", True)])
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: next(answers))
    window.open_files([write(tmp_path / "locked.pdf", locked)])
    assert len(window.workspace.items) == 1


def test_junk_files_are_refused_politely(window, tmp_path, said):
    paths = [write(tmp_path / "a.pdf", b"hello"), write(tmp_path / "b.pdf", b"%PDF-1.4 garbage"), write(tmp_path / "c.png", b"nope"), str(tmp_path / "missing.pdf")]
    window.open_files(paths)
    assert not window.workspace.items
    assert all(name in said[-1] for name in ("a.pdf", "b.pdf", "c.png", "missing.pdf"))


def test_images_become_pages(window, tmp_path):
    from PIL import Image

    Image.new("RGB", (3000, 2000), "red").save(tmp_path / "photo.jpg")
    window.open_files([str(tmp_path / "photo.jpg")])
    item = window.workspace.items[0]
    assert item.width == pytest.approx(841.89, abs=1) and item.height == pytest.approx(561.3, abs=1)


def test_single_page_files(window, tmp_path, monkeypatch):
    window.open_files([three(tmp_path)])
    add_rule(window, "secret")
    folder = tmp_path / "single"
    folder.mkdir()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **k: str(folder))
    window.a_export_single.trigger()
    files = sorted(os.listdir(folder))
    assert files == ["three_redacted_1.pdf", "three_redacted_2.pdf", "three_redacted_3.pdf"]
    for name in files:
        assert_gone((folder / name).read_bytes(), "SECRET")


def test_close_all_starts_fresh(window, tmp_path):
    window.open_files([three(tmp_path)])
    window.a_clear.trigger()
    assert not window.workspace.items and window.stack.currentIndex() == 0
    window.open_files([three(tmp_path)])
    window.grid.selectAll()
    window.a_right.trigger()
    window.a_undo.trigger()
    assert [i.rotation for i in window.workspace.items] == [0, 0, 0]


def test_settings_file_is_plain_json(tmp_path):
    settings = Settings(tmp_path / "s.json")
    settings.save()
    assert json.loads((tmp_path / "s.json").read_text())["version"] == 1


def test_page_lists_read_well():
    assert mw._pages([3]) == "Page 3"
    assert mw._pages([1, 2, 3, 7]) == "Pages 1–3 and 7"
    assert mw._pages([1, 2, 5]) == "Pages 1, 2 and 5"


def test_program_icon_matches_the_drawing(app):
    """packaging/docknife.ico is generated; this fails when someone forgets to run make_icon.py."""
    import runpy

    from PIL import Image, ImageChops

    folder = Path(__file__).parent.parent / "packaging"
    made = runpy.run_path(str(folder / "make_icon.py"))
    icon = Image.open(folder / "docknife.ico")
    assert icon.info["sizes"] == {(s, s) for s in made["SIZES"]}
    for frame in made["frames"]():
        stored = icon.ico.getimage(frame.size).convert("RGBA")
        worst = max(high for _low, high in ImageChops.difference(stored, frame).getextrema())
        assert worst <= 8, frame.size


def test_android_icon_matches_the_drawing():
    """The Android launcher icon is generated too; this fails when someone forgets make_launcher_icon.py."""
    import runpy

    script = Path(__file__).parent.parent / "android" / "make_launcher_icon.py"
    if not script.exists():
        pytest.skip("no Android sources")
    for path, text in runpy.run_path(str(script))["files"]().items():
        assert path.read_text(encoding="utf-8") == text, f"run python android/make_launcher_icon.py ({path.name})"

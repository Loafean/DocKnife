"""The Android app's way into the engine.

A thin layer over docknife.api.Session that speaks JSON strings and plain
numbers, because those cross from Kotlin to Python cheaply and can't be
misread. Every decision stays in docknife.api, shared with the desktop app;
anything here only translates.

Kotlin calls all of this from one background thread, so nothing here locks.
Boxes cross as [x0, y0, x1, y1] in points on the page as it is shown
(rotated and cropped), so the app never needs to know about base space.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from docknife import __version__, api
from docknife.export import Cancelled, ExportError, PageItem
from docknife.rules import PRESET_GROUPS, RuleError
from docknife.settings import Settings
from docknife.source import PasswordNeeded, UnreadableFile


def _progress(listener):
    """Turn a Kotlin progress listener into the engine's callback. step() returns true to cancel."""
    if listener is None:
        return None

    def step(done: int, total: int, what: str) -> None:
        if listener.step(done, total, what):
            raise Cancelled

    return step


class Bridge:
    def __init__(self, files_dir: str) -> None:
        self.settings = Settings.load(Path(files_dir) / "settings.json")
        self.session = api.Session(self.settings, api.find_tessdata())
        self.clipboard: list[PageItem] = []
        self._pending = None  # the redaction prepare_export() worked out

    # --- what the screen shows ---

    def state(self) -> str:
        session, ws = self.session, self.session.workspace
        marks = session.marks()
        pages = []
        several = len({item.source for item in ws.items if item.source is not None}) > 1
        for item in ws.items:
            w, h = api.view_size(item)
            name, origin = api.origin_label(item, ws.sources)
            m = api.base_to_view(item)
            pages.append(
                {
                    "uid": item.uid,
                    "key": f"{item.source}:{item.page}:{item.rotation}:{item.crop}",
                    "w": w,
                    "h": h,
                    "black": [list(api.map_box(m, b)) for b in marks.black.get(item.uid, [])],
                    "count": marks.per_page.get(item.uid, 0),
                    "badge": marks.badges.get(item.uid, ""),
                    "boxes": len(item.boxes),
                    # Page number in its own file, e.g. "4/15"; the file name too when several are open.
                    "origin": origin,
                    "file": name if several else "",
                }
            )
        rules = [
            {
                "id": r.id,
                "title": r.label or r.text,
                "text": r.text,
                "preset": bool(r.label),
                "group": r.group,
                "enabled": r.enabled,
                "found": marks.counts.get(r.id, 0),
                **{name: getattr(r, name) for name, _ in api.RULE_OPTIONS},
            }
            for _, members in api.rule_sections(self.settings)
            for r in members
        ]
        groups = [{"id": g.id, "name": g.name, "enabled": g.enabled, "collapsed": g.collapsed} for g in self.settings.groups]
        places, on_pages = marks.found
        return json.dumps(
            {
                "pages": pages,
                "undo": ws.undo_label(),
                "redo": ws.redo_label(),
                "modified": ws.modified,
                "clipboard": len(self.clipboard),
                "rules": rules,
                "groups": groups,
                "complete": marks.complete,
                "places": places,
                "placesPages": on_pages,
                "warning": marks.warning,
                "offerOcr": marks.offer_ocr,
                "ruleProblem": api.rule_problem(self.settings),
                "redact": self.settings.redact,
                "flatten": self.settings.flatten,
                "something": marks.something,
                "problem": self.settings.problem,
            }
        )

    def static_info(self) -> str:
        return json.dumps(
            {
                "version": __version__,
                "presets": [[group, list(presets)] for group, presets in PRESET_GROUPS.items()],
                "options": [list(o) for o in api.RULE_OPTIONS],
                "ocr": self.session.tessdata is not None,
            }
        )

    def problem_seen(self) -> None:
        self.settings.problem = ""

    def render(self, uid: int, scale: float) -> bytes:
        return api.render_png(self._item(uid), self.session.workspace.sources, scale)

    def scan_next(self) -> bool:
        return self.session.scan_next()

    # --- files in ---

    def open(self, path: str, password: str | None, at: int) -> str:
        """Open one file and add its pages at `at` (-1: at the end)."""
        try:
            source = self.session.open(path, password or None)
        except PasswordNeeded as need:
            return json.dumps({"status": "password", "wrong": need.wrong})
        except UnreadableFile as exc:
            return json.dumps({"status": "error", "message": str(exc)})
        except Exception as exc:  # a broken file must not take the app down
            return json.dumps({"status": "error", "message": f"can't be opened ({exc})."})
        new = self.session.add([source], None if at < 0 else at)
        self._save()
        return json.dumps({"status": "ok", "added": new, "hiddenLayers": source.hidden_layers})

    def clear(self) -> None:
        self.session.new_workspace()
        self.clipboard = []

    # --- arranging ---

    def move(self, uids: str, at: int) -> None:
        self.session.workspace.move(set(json.loads(uids)), at)

    def delete(self, uids: str) -> None:
        self.session.workspace.delete(set(json.loads(uids)))

    def rotate(self, uids: str, degrees: int) -> None:
        self.session.workspace.rotate(set(json.loads(uids)), degrees)

    def reverse(self, uids: str) -> None:
        self.session.workspace.reverse(set(json.loads(uids)))

    def duplicate(self, uids: str) -> str:
        return json.dumps(self.session.workspace.duplicate(set(json.loads(uids))))

    def insert_blank(self, at: int) -> str:
        return json.dumps(self.session.workspace.insert_blank(None if at < 0 else at))

    def copy(self, uids: str) -> None:
        chosen = set(json.loads(uids))
        self.clipboard = [item for item in self.session.workspace.items if item.uid in chosen]

    def cut(self, uids: str) -> None:
        self.copy(uids)
        self.session.workspace.delete(set(json.loads(uids)), "Cut")

    def paste(self, at: int) -> str:
        return json.dumps(self.session.workspace.paste(self.clipboard, None if at < 0 else at))

    def undo(self) -> None:
        self.session.workspace.undo()

    def redo(self) -> None:
        self.session.workspace.redo()

    # --- one page ---

    def page_boxes(self, uid: int) -> str:
        """Matches (searching the page now if needed) and hand-drawn boxes, as shown."""
        item = self._item(uid)
        m = api.base_to_view(item)
        return json.dumps(
            {
                "hits": [list(api.map_box(m, b)) for b in self.session.hit_boxes(item)],
                "boxes": [list(api.map_box(m, b)) for b in item.boxes],
            }
        )

    def set_boxes(self, uid: int, boxes: str, label: str) -> None:
        item = self._item(uid)
        back = api.invert(api.base_to_view(item))
        new = tuple(api.map_box(back, tuple(b)) for b in json.loads(boxes))
        self.session.workspace.set_boxes(uid, new, label)

    def crop_margins(self, uid: int) -> str:
        return json.dumps(list(self.session.crop_margins(self._item(uid))))

    def set_crop(self, uids: str, margins: str) -> None:
        chosen = set(json.loads(uids))
        items = [item for item in self.session.workspace.items if item.uid in chosen]
        self.session.workspace.set_crop(self.session.crops(items, tuple(json.loads(margins))))

    # --- rules ---

    def add_rule(self, text: str, group: str = "") -> str:
        rule = api.add_typed_rule(self.settings, text, group)
        self._rules_changed()
        return rule.id if rule else ""

    def add_preset(self, name: str, group: str = "") -> str:
        rule = api.add_preset_rule(self.settings, name, group)
        self._rules_changed()
        return rule.id

    def remove_rule(self, rule_id: str) -> None:
        self.settings.rules = [r for r in self.settings.rules if r.id != rule_id]
        self._rules_changed()

    def set_rule(self, rule_id: str, name: str, value: bool) -> None:
        if name not in {"enabled"} | {n for n, _ in api.RULE_OPTIONS}:
            raise ValueError(name)
        setattr(self._rule(rule_id), name, value)
        self._rules_changed()

    def set_rule_text(self, rule_id: str, text: str) -> None:
        rule = self._rule(rule_id)
        if text.strip() and not rule.label:
            rule.text = text
            self._rules_changed()

    def save_group(self, group_id: str, name: str, rule_ids: str) -> str:
        """Make a group (id "") or change one: its name, and exactly which rules are in it.

        Returns its id, or "" when the name is empty or taken; nothing changes then.
        """
        if not group_id:
            group = api.add_group(self.settings, name)
            if group is None:
                return ""
            group_id = group.id
        elif not api.rename_group(self.settings, group_id, name):
            return ""
        chosen = set(json.loads(rule_ids))
        api.move_rules(self.settings, {r.id for r in self.settings.rules if r.group == group_id} - chosen, "")
        api.move_rules(self.settings, chosen, group_id)
        self._rules_changed()
        return group_id

    def set_group(self, group_id: str, name: str, value: bool) -> None:
        if name not in {"enabled", "collapsed"}:
            raise ValueError(name)
        setattr(self.settings.group(group_id), name, value)
        self._rules_changed()

    def move_rule(self, rule_id: str, group_id: str) -> None:
        api.move_rules(self.settings, {rule_id}, group_id)
        self._rules_changed()

    def remove_group(self, group_id: str) -> None:
        api.remove_group(self.settings, group_id)
        self._rules_changed()

    def set_redact(self, on: bool) -> None:
        self.settings.redact = on
        self._rules_changed()

    def set_flatten(self, on: bool) -> None:
        self.settings.flatten = on
        self._rules_changed()

    # --- OCR ---

    def run_ocr(self, listener) -> str:
        try:
            self.session.run_ocr(_progress(listener))
        except Cancelled:
            return ""
        except Exception as exc:
            return f"Reading the scans failed: {exc}"
        return ""

    # --- export ---

    def prepare_export(self, uids: str) -> str:
        """First step of an export: what will happen, and what to warn about. uids "[]" means every page."""
        items = self._items(uids)
        try:
            redaction = self.session.redaction(items)
        except RuleError as exc:
            return json.dumps({"status": "rule", "message": f"Nothing was exported. {exc}"})
        self._pending = redaction
        blind = self.session.blind_pages(items, redaction)
        return json.dumps(
            {
                "status": "ok",
                "redacting": redaction is not None,
                "blind": api.pages_text(blind) if blind else "",
                "name": self.session.suggested_stem(items, redaction is not None),
                "pages": len(items),
            }
        )

    def name_gives_away(self, name: str) -> bool:
        return self.session.name_gives_away(name, self._pending)

    def export(self, uids: str, path: str, listener) -> str:
        """Write the export to a private file; the app copies it to where the user chose."""
        items = self._items(uids)
        redaction = self._pending
        try:
            report = self.session.export(items, redaction, path, _progress(listener))
        except Cancelled:
            return json.dumps({"status": "cancelled"})
        except ExportError as exc:
            return json.dumps({"status": "error", "message": str(exc)})
        except OSError as exc:
            return json.dumps({"status": "error", "message": f"The file can't be written: {exc.strerror or exc}"})
        except Exception as exc:
            return json.dumps({"status": "error", "message": f"Something went wrong, so no file was written: {exc}"})
        if len(items) == len(self.session.workspace.items):
            self.session.workspace.mark_saved()
        summary = api.describe(report, redaction, self.session.scanned_pages(items)) if redaction else ""
        return json.dumps(
            {"status": "ok", "pages": report.pages, "title": api.count_text(report.pages, "page"), "summary": summary}
        )

    # --- helpers ---

    def _item(self, uid: int) -> PageItem:
        return self.session.workspace.items[self.session.workspace.index(uid)]

    def _items(self, uids: str) -> list[PageItem]:
        chosen = set(json.loads(uids))
        items = self.session.workspace.items
        return [item for item in items if item.uid in chosen] if chosen else list(items)

    def _rule(self, rule_id: str):
        return next(r for r in self.settings.rules if r.id == rule_id)

    def _rules_changed(self) -> None:
        self.session.update_rules()
        self._save()

    def _save(self) -> None:
        try:
            self.settings.save()
        except OSError as exc:
            self.settings.problem = f"Your rules could not be saved: {exc.strerror or exc}"


def remove_file(path: str) -> None:
    """Exports are written to a private file first; drop it once copied."""
    try:
        os.remove(path)
    except OSError:
        pass

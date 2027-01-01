"""Everything a user interface needs from the engine, without any UI toolkit.

The desktop window (``docknife.ui``) and the Android app (``android/``) both work
through this module. Decisions that are not about drawing widgets live here, so
the two apps can't drift apart: which rules are in force, which pages can't be
searched, what to warn about before an export, which file names are refused and
what the export report says.

Nothing in here may import Qt. ``tests/test_api.py`` checks that.
"""

from __future__ import annotations

import os
import sys
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

import pymupdf

from .export import Cancelled, PageItem, Redaction, Report, build, write_file
from .rules import PRESET_GROUPS, PRESETS, CompiledRule, Rule, RuleError, RuleGroup, compile_rules, rules_key
from .settings import Settings
from .source import Source, open_source
from .textmap import Box, Hit
from .workspace import Workspace

__all__ = [  # noqa: RUF022 (grouped by topic)
    "Cancelled", "Marks", "Session", "Matrix", "base_to_view", "view_size", "map_box", "invert",
    "render_png", "describe", "count_text", "pages_text", "find_tessdata", "same_file",
    "PRESETS", "PRESET_GROUPS", "RULE_OPTIONS", "origin_label", "add_typed_rule", "add_preset_rule", "rule_problem",
    "rule_sections", "group_name_free", "add_group", "rename_group", "remove_group", "move_rules",
]  # fmt: skip

Progress = Callable[[int, int, str], None]
Matrix = tuple[float, float, float, float, float, float]
"""An affine map (m11, m12, m21, m22, dx, dy): x' = m11·x + m21·y + dx, y' = m12·x + m22·y + dy.

The same order as Qt's QTransform and close to Android's Matrix, so either side can build its own type from it.
"""

OCR_LANGUAGES = ("nld", "eng", "deu", "fra")


# --- page geometry ---------------------------------------------------------


def view_size(item: PageItem) -> tuple[float, float]:
    """Size of the visible page in points, as the reader sees it."""
    w, h = item.crop[2] - item.crop[0], item.crop[3] - item.crop[1]
    return (h, w) if item.rotation % 180 else (w, h)


def base_to_view(item: PageItem, scale: float = 1.0) -> Matrix:
    """Maps base-space points to the rotated, cropped and scaled picture of the page."""
    x0, y0, x1, y1 = item.crop
    w, h = x1 - x0, y1 - y0
    m11, m12, m21, m22, dx, dy = {
        0: (1, 0, 0, 1, 0, 0),
        90: (0, 1, -1, 0, h, 0),
        180: (-1, 0, 0, -1, w, h),
        270: (0, -1, 1, 0, 0, w),
    }[item.rotation % 360]
    s = scale
    return (s * m11, s * m12, s * m21, s * m22, s * (dx - m11 * x0 - m21 * y0), s * (dy - m12 * x0 - m22 * y0))


def invert(m: Matrix) -> Matrix:
    m11, m12, m21, m22, dx, dy = m
    det = m11 * m22 - m12 * m21
    i11, i12, i21, i22 = m22 / det, -m12 / det, -m21 / det, m11 / det
    return (i11, i12, i21, i22, -(i11 * dx + i21 * dy), -(i12 * dx + i22 * dy))


def map_box(m: Matrix, box: Box) -> Box:
    """The smallest upright box around the mapped corners (like QTransform.mapRect)."""
    m11, m12, m21, m22, dx, dy = m
    xs, ys = [], []
    for x in (box[0], box[2]):
        for y in (box[1], box[3]):
            xs.append(m11 * x + m21 * y + dx)
            ys.append(m12 * x + m22 * y + dy)
    return (min(xs), min(ys), max(xs), max(ys))


def origin_label(item: PageItem, sources: dict[int, Source]) -> tuple[str, str]:
    """Where a page came from: (file name, "4/15"). Blank pages give ("", "")."""
    source = sources.get(item.source) if item.source is not None else None
    if source is None:
        return "", ""
    return source.name, f"{item.page + 1}/{len(source.pages)}"


def render_png(item: PageItem, sources: dict[int, Source], scale: float) -> bytes:
    """The page as the reader sees it (rotated and cropped), as PNG bytes. Blank pages are white."""
    w, h = view_size(item)
    if item.source is None:
        blank = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, max(1, round(w * scale)), max(1, round(h * scale))))
        blank.clear_with(255)
        return blank.tobytes("png")
    page = sources[item.source].doc[item.page]
    matrix = pymupdf.Matrix(scale, scale).prerotate(item.rotation)
    return page.get_pixmap(matrix=matrix, clip=pymupdf.Rect(item.crop), alpha=False).tobytes("png")


# --- words -----------------------------------------------------------------


def count_text(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else many or one + 's'}"


def pages_text(numbers: list[int]) -> str:
    """[1, 2, 3, 7] -> 'Pages 1–3 and 7'"""
    runs: list[list[int]] = []
    for n in numbers:
        if runs and n == runs[-1][1] + 1:
            runs[-1][1] = n
        else:
            runs.append([n, n])
    parts = [str(a) if a == b else f"{a}–{b}" if b > a + 1 else f"{a}, {b}" for a, b in runs]
    if len(parts) > 8:
        return f"{len(numbers)} pages ({', '.join(parts[:6])}, …)"
    text = " and ".join([", ".join(parts[:-1]), parts[-1]]) if len(parts) > 1 else parts[0]
    return ("Page " if len(numbers) == 1 else "Pages ") + text


def describe(report: Report, redaction: Redaction, scans: list[int]) -> str:
    """What happened, without promising more than was checked."""
    lines = []
    if report.removed:
        lines.append(
            f"{count_text(report.removed, 'match', 'matches')} removed on {pages_text(report.redacted_pages).lower()}."
        )
    elif redaction.rules:
        lines.append("None of your rules matched anything.")
    if report.boxes:
        lines.append(f"{count_text(report.boxes, 'hand-drawn box', 'hand-drawn boxes')} applied.")
    lines.append("The new file was searched again afterwards and your rules find nothing in it.")
    if scans:
        verb = "is a scan" if len(scans) == 1 else "are scans"
        lines.append(
            f"{pages_text(scans)} {verb}, which that search can't read. Check by eye before you share the file."
        )
    if report.flattened and not redaction.flatten:
        lines.append(
            f"{pages_text(report.flattened)} became an image: deleting the text in place would have left traces "
            "or damaged the page."
        )
    lines.append("Comments, form fields, attachments and document properties are not carried over as such.")
    return "\n\n".join(lines)


# --- files -----------------------------------------------------------------


def find_tessdata(extra: list[str | Path] = ()) -> tuple[str, str] | None:
    """Folder with OCR language files, and the languages to use."""
    places = [Path(p) for p in extra] + [Path(__file__).resolve().parent / "tessdata"]
    if hasattr(sys, "_MEIPASS"):
        places.append(Path(sys._MEIPASS) / "docknife" / "tessdata")
    if os.environ.get("TESSDATA_PREFIX"):
        places.append(Path(os.environ["TESSDATA_PREFIX"]))
    places += [Path("/usr/share/tesseract-ocr/5/tessdata"), Path(r"C:\Program Files\Tesseract-OCR\tessdata")]
    for place in places:
        found = {p.stem for p in place.glob("*.traineddata")} if place.is_dir() else set()
        languages = [lang for lang in OCR_LANGUAGES if lang in found]
        if languages:
            return str(place), "+".join(languages)
    return None


def same_file(a: str, b: str) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


# --- rules -----------------------------------------------------------------

RULE_OPTIONS = (
    ("match_case", "Match upper and lower case"),
    ("whole_word", "Whole words only"),
    ("ignore_spacing", "Ignore spaces, dots and dashes"),
    ("regex", "Text is a regular expression"),
    ("remember", "Remember after closing the app"),
)
CASED_PRESETS = {"IBAN", "Dutch postcode"}


def _switch_on(settings: Settings, rule: Rule) -> None:
    """Put a rule in force. Its group goes on too: text someone just asked to remove must not stay in the file."""
    rule.enabled = True
    group = settings.group(rule.group)
    if group:
        group.enabled = True
        group.collapsed = False


def add_typed_rule(settings: Settings, text: str, group: str = "") -> Rule | None:
    """Add a rule for typed text, or switch on the same rule (in whatever group) if it is already there."""
    text = text.strip()
    if not text:
        return None
    rule = next((r for r in settings.rules if r.text == text and not r.regex), None)
    if rule is None:
        rule = Rule(text, group=group if settings.group(group) else "")
        settings.rules.append(rule)
    _switch_on(settings, rule)
    return rule


def add_preset_rule(settings: Settings, name: str, group: str = "") -> Rule:
    """Add one of the ready-made patterns in PRESETS, or switch it on."""
    rule = next((r for r in settings.rules if r.text == PRESETS[name]), None)
    if rule is None:
        rule = Rule(PRESETS[name], regex=True, match_case=name in CASED_PRESETS, label=name)
        rule.group = group if settings.group(group) else ""
        settings.rules.append(rule)
    _switch_on(settings, rule)
    return rule


def rule_problem(settings: Settings) -> str:
    """Why the first rule in force that can't be used can't be used, or ""."""
    for rule in settings.active_rules():
        try:
            rule.compile()
        except RuleError as exc:
            return f"“{rule.label or rule.text}” can't be used: {exc}"
    return ""


# --- groups of rules ---


def rule_sections(settings: Settings) -> list[tuple[RuleGroup | None, list[Rule]]]:
    """The rules as both apps list them: first those without a group, then each group with its rules."""
    return [(None, [r for r in settings.rules if not r.group])] + [
        (group, [r for r in settings.rules if r.group == group.id]) for group in settings.groups
    ]


def group_name_free(settings: Settings, name: str, but: str = "") -> bool:
    """Whether a group can get this name: not empty, and no other group (than the one with id `but`) has it."""
    name = name.strip().casefold()
    return bool(name) and all(g.name.casefold() != name or g.id == but for g in settings.groups)


def add_group(settings: Settings, name: str) -> RuleGroup | None:
    if not group_name_free(settings, name):
        return None
    group = RuleGroup(name.strip())
    settings.groups.append(group)
    return group


def rename_group(settings: Settings, group_id: str, name: str) -> bool:
    group = settings.group(group_id)
    if group is None or not group_name_free(settings, name, but=group_id):
        return False
    group.name = name.strip()
    return True


def remove_group(settings: Settings, group_id: str) -> None:
    """Drop a group but keep its rules, without a group. What gets redacted stays the same."""
    group = settings.group(group_id)
    if group is None:
        return
    for rule in settings.rules:
        if rule.group == group_id:
            rule.group = ""
            rule.enabled = rule.enabled and group.enabled
    settings.groups.remove(group)


def move_rules(settings: Settings, rule_ids: set[str], group_id: str) -> None:
    """Put rules in a group, or in none with ""."""
    group_id = group_id if settings.group(group_id) else ""
    for rule in settings.rules:
        if rule.id in rule_ids:
            rule.group = group_id


# --- the session -----------------------------------------------------------


@dataclass
class Marks:
    """What the page list should show, from the pages searched so far."""

    black: dict[int, list[Box]] = field(default_factory=dict)  # page uid -> boxes that will be blacked out
    per_page: dict[int, int] = field(default_factory=dict)  # page uid -> places to redact
    badges: dict[int, str] = field(default_factory=dict)  # page uid -> "scan" or "unreadable"
    counts: dict[str, int] = field(default_factory=dict)  # rule id -> matches
    complete: bool = True  # every page has been searched
    something: bool = False  # there are rules or boxes, so an export redacts
    warning: str = ""
    offer_ocr: bool = False

    @property
    def found(self) -> tuple[int, int]:
        """(places to redact, pages they are on)"""
        return sum(self.per_page.values()), len(self.per_page)


class Session:
    """One arrangement being worked on, with the user's rules and options.

    A UI keeps one Session, shows ``workspace.items`` and calls the methods here;
    it adds only what is about the screen: dialogs, gestures and drawing.
    """

    def __init__(self, settings: Settings, tessdata: tuple[str, str] | None = None) -> None:
        self.settings = settings
        self.tessdata = tessdata
        self.workspace = Workspace()
        self.rules: list[CompiledRule] = []
        self.rules_ok = True
        self.key: tuple = ()
        self.update_rules()

    def new_workspace(self) -> Workspace:
        on_change = self.workspace.on_change
        self.workspace = Workspace()
        self.workspace.on_change = on_change
        return self.workspace

    # --- rules ---

    def update_rules(self) -> None:
        """Compile the rules in the settings. A broken rule is left out; the others still count."""
        try:
            self.rules = compile_rules(self.settings.active_rules())
            self.rules_ok = True
        except RuleError:
            good = []
            for rule in self.settings.active_rules():
                try:
                    good += compile_rules([rule])
                except RuleError:
                    pass
            self.rules = good
            self.rules_ok = False
        self.key = rules_key(self.settings.active_rules())

    # --- files in ---

    def open(self, path: str, password: str | None = None) -> Source:
        """Raises PasswordNeeded, UnreadableFile, or anything a broken file throws."""
        return open_source(path, password)

    def add(self, sources: list[Source], at: int | None = None) -> list[int]:
        """Put the pages of opened files in the list. Returns the new page uids."""
        if not sources:
            return []
        self.settings.last_folder = os.path.dirname(os.path.abspath(sources[-1].path))
        was_empty = not self.workspace.items
        new = self.workspace.add_sources(sources, at)
        if was_empty:
            self.workspace.mark_saved()
        return new

    # --- searching ---

    def known_hits(self, item: PageItem) -> list[Hit]:
        """Matches on a page, if it has been searched with the current rules."""
        source = self.workspace.sources.get(item.source)
        if source is None or not source.has_hits(item.page, self.key):
            return []
        return source.hits(item.page, self.rules, self.key)

    def hit_boxes(self, item: PageItem) -> list[Box]:
        """Boxes of the matches on a page, searching it now if needed."""
        if not self.settings.redact or item.source is None:
            return []
        return [
            b for hit in self.workspace.sources[item.source].hits(item.page, self.rules, self.key) for b in hit.boxes
        ]

    def unscanned(self) -> PageItem | None:
        for item in self.workspace.items:
            if item.source is not None and not self.workspace.sources[item.source].has_hits(item.page, self.key):
                return item
        return None

    def scan_next(self) -> bool:
        """Search one page that hasn't been searched yet. False when there was none left."""
        item = self.unscanned()
        if item is None:
            return False
        source = self.workspace.sources[item.source]
        source.hits(item.page, self.rules, self.key)
        source.kind(item.page)
        return True

    def kind(self, item: PageItem) -> str:
        """text, pictures, scan, garbled or ocr (a scan or garbled page that OCR has read)."""
        if item.source is None:
            return "text"
        source = self.workspace.sources[item.source]
        if not source.has_hits(item.page, self.key):
            return "text"
        kind = source.kind(item.page)
        return "ocr" if kind in ("scan", "garbled") and source.ocr_text(item.page) else kind

    def marks(self) -> Marks:
        marks = Marks()
        counts: Counter = Counter()
        unreadable, pictures = [], []
        on = self.settings.redact
        for number, item in enumerate(self.workspace.items, 1):
            hits = self.known_hits(item)
            counts.update(hit.rule_id for hit in hits)
            boxes = list(item.boxes) if on else []
            if on:
                boxes += [b for hit in hits for b in hit.boxes]
            if boxes:
                marks.black[item.uid] = boxes
            if on and (hits or item.boxes):
                marks.per_page[item.uid] = len(hits) + len(item.boxes)
            kind = self.kind(item)
            if kind in ("scan", "garbled"):
                unreadable.append(number)
                if on:
                    marks.badges[item.uid] = "scan" if kind == "scan" else "unreadable"
            elif kind == "pictures":
                pictures.append(number)
        marks.counts = dict(counts)
        marks.complete = self.unscanned() is None
        marks.something = bool(self.rules) or not self.rules_ok or any(item.boxes for item in self.workspace.items)
        if on and unreadable:
            marks.warning = (
                f"{pages_text(unreadable)} can't be searched: a scan, or text that can't be decoded. "
                "Rules find nothing there. Draw boxes by hand" + (", or read them with OCR." if self.tessdata else ".")
            )
            marks.offer_ocr = bool(self.tessdata)
        elif on and pictures and self.rules:
            marks.warning = (
                f"Rules don't see text inside pictures. There are pictures on {pages_text(pictures).lower()}."
            )
        return marks

    # --- OCR ---

    def run_ocr(self, progress: Progress | None = None) -> None:
        """Read every scanned or garbled page with OCR. Raises Cancelled if progress does."""
        if not self.tessdata:
            return
        folder, language = self.tessdata
        todo = sorted({(i.source, i.page) for i in self.workspace.items if self.kind(i) in ("scan", "garbled")})
        for done, (source, page) in enumerate(todo):
            if progress:
                progress(done, len(todo), "Reading scanned pages")
            self.workspace.sources[source].run_ocr(page, language, folder)

    # --- export ---

    def redaction(self, items: list[PageItem]) -> Redaction | None:
        """The redaction an export of these pages applies, or None for a plain export.

        Raises RuleError when a rule is broken: nothing may be exported then.
        Searches every page first, so blind_pages() is accurate afterwards.
        """
        if not self.settings.redact:
            return None
        rules = compile_rules(self.settings.active_rules())
        if not rules and not any(item.boxes for item in items):
            return None
        for item in items:
            if item.source is not None:
                self.workspace.sources[item.source].hits(item.page, self.rules, self.key)
        return Redaction(rules, self.settings.flatten)

    def blind_pages(self, items: list[PageItem], redaction: Redaction | None) -> list[int]:
        """Numbers (from 1) of pages the rules can't see and that have no box: worth a warning before export."""
        if redaction is None or not redaction.rules:
            return []
        return [n for n, item in enumerate(items, 1) if self.kind(item) in ("scan", "garbled") and not item.boxes]

    def scanned_pages(self, items: list[PageItem]) -> list[int]:
        """Numbers (from 1) of pages the after-export search can't read."""
        return [n for n, item in enumerate(items, 1) if self.kind(item) in ("scan", "garbled", "ocr")]

    def suggested_stem(self, items: list[PageItem], redacting: bool) -> str:
        first = next((self.workspace.sources[i.source] for i in items if i.source is not None), None)
        stem = os.path.splitext(first.name)[0] if first else "pages"
        return f"{stem}{'_redacted' if redacting else '_arranged'}"

    def is_open_file(self, path: str) -> bool:
        return any(same_file(path, source.path) for source in self.workspace.sources.values())

    @staticmethod
    def name_gives_away(name: str, redaction: Redaction | None) -> bool:
        """True when a file name contains text that is being redacted."""
        if redaction is None:
            return False
        return any(rule.pattern.search(name) or rule.pattern.search(name.replace("_", " ")) for rule in redaction.rules)

    def build(
        self, items: list[PageItem], redaction: Redaction | None, progress: Progress | None = None
    ) -> tuple[bytes, Report]:
        """The finished, verified file. Raises ExportError, Cancelled, or anything else that went wrong."""
        return build(items, self.workspace.sources, redaction, progress)

    def export(
        self, items: list[PageItem], redaction: Redaction | None, path: str, progress: Progress | None = None
    ) -> Report:
        data, report = self.build(items, redaction, progress)
        write_file(path, data)
        return report

    # --- crop ---

    def original(self, item: PageItem) -> PageItem:
        """The page with its crop undone."""
        return replace(item, crop=self.workspace.original_crop(item))

    def crop_margins(self, item: PageItem) -> tuple[float, float, float, float]:
        """Left, top, right, bottom cut off, in points, measured on the page as it is shown."""
        whole = self.original(item)
        w, h = view_size(whole)
        x0, y0, x1, y1 = map_box(base_to_view(whole), item.crop)
        return (max(0, x0), max(0, y0), max(0, w - x1), max(0, h - y1))

    def crops(self, items: list[PageItem], margins: tuple[float, float, float, float]) -> dict[int, Box]:
        """New crop boxes for workspace.set_crop(), from margins in points as the page is shown."""
        left, top, right, bottom = margins
        out = {}
        for item in items:
            whole = self.original(item)
            w, h = view_size(whole)
            # Never crop a page away entirely.
            x0, y0 = min(left, w - 10), min(top, h - 10)
            x1, y1 = max(x0 + 10, w - right), max(y0 + 10, h - bottom)
            out[item.uid] = map_box(invert(base_to_view(whole)), (x0, y0, x1, y1))
        return out

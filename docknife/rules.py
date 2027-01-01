"""Redaction rules: what the user configured, compiled to regular expressions.

All matching runs on text that :mod:`docknife.textmap` has normalised (NFKC,
composed accents), so rule text is normalised the same way here.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from dataclasses import asdict, dataclass, field, fields

# Characters that typesetters swap freely; typing one form finds them all.
_DASHES = "-‐‑‒–—―−"
_SINGLE_QUOTES = "'‘’‛ʼ"
_DOUBLE_QUOTES = "\"“”‟"
_SPACING = r"[\s./\-‐-―−­]"
# A word broken over two lines: "Vrij-" / "dag".
_HYPHEN_BREAK = r"(?:­|[\-‐­]\s*\n\s*)?"

# Ready-made patterns, by where they apply. The apps show "Any country" first.
PRESET_GROUPS: dict[str, dict[str, str]] = {
    "Any country": {
        "E-mail address": r"[\w.+\-]+@[\w\-]+(?:\.[\w\-]+)+",
        "IBAN": r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){2,7}(?:\s?[A-Z0-9]{1,4})?\b",
        "Phone number with +country code": r"(?<![\w+])\+[1-9]\d{0,2}(?:[\s\-.]?(?:\(0\)[\s\-.]?)?\d){6,13}(?!\d)",
        "Payment card number (any 13-19 digits)": r"(?<![\w.,])(?<!\d[ \-])(?:\d[ \-]?){12,18}\d(?![\w])(?![ \-]\d)",
    },
    "Netherlands": {
        "Dutch phone number": r"(?<!\w)(?:\+31|0031|0)[\s\-]?(?:\(0\)[\s\-]?)?[1-9](?:[\s\-]?\d){8}(?!\d)",
        "Dutch postcode": r"\b[1-9]\d{3}\s?[A-Z]{2}\b",
        "BSN (any 9-digit number)": r"(?<![\w.,])\d{3}[\s.]?\d{3}[\s.]?\d{3}(?![\w])",
    },
}
PRESETS: dict[str, str] = {name: text for group in PRESET_GROUPS.values() for name, text in group.items()}


def _accented() -> dict[str, str]:
    """Plain letter -> the same letter with any accent."""
    out: dict[str, str] = {"o": "øǿ", "O": "ØǾ", "l": "ł", "L": "Ł", "d": "đ", "D": "Đ", "i": "ı"}
    for code in (*range(0xC0, 0x250), *range(0x1E00, 0x1F00)):
        base = unicodedata.normalize("NFD", chr(code))[0]
        if base.isascii() and base != chr(code):
            out[base] = out.get(base, "") + chr(code)
    return out


_ACCENTED = _accented()


class RuleError(ValueError):
    """The rule can't be used as written."""


@dataclass
class Rule:
    text: str
    regex: bool = False
    match_case: bool = False
    whole_word: bool = False
    ignore_spacing: bool = False
    enabled: bool = True
    remember: bool = True
    label: str = ""  # shown instead of the text, for ready-made patterns
    group: str = ""  # id of the RuleGroup it is in, or "" for none
    id: str = field(default_factory=lambda: uuid.uuid4().hex)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> Rule:
        known = {f.name for f in fields(cls)}
        clean = {k: v for k, v in data.items() if k in known}
        if not isinstance(clean.get("text"), str):
            raise RuleError("rule has no text")
        return cls(**clean)

    def key(self) -> tuple:
        """Everything that influences what the rule finds."""
        return (self.text, self.regex, self.match_case, self.whole_word, self.ignore_spacing)

    def compile(self) -> re.Pattern[str]:
        flags = 0 if self.match_case else re.IGNORECASE
        text = unicodedata.normalize("NFKC", self.text)
        if not text.strip():
            raise RuleError("The rule is empty.")
        if self.regex:
            pattern = text
        else:
            pattern = self._literal(text)
        if self.whole_word:
            pattern = rf"(?<!\w)(?:{pattern})(?!\w)"
        try:
            compiled = re.compile(pattern, flags)
        except re.error as exc:
            raise RuleError(f"Not a valid pattern: {exc}") from exc
        if compiled.match(""):
            raise RuleError("This pattern also matches empty text. Make it stricter.")
        return compiled

    def _literal(self, text: str) -> str:
        if self.ignore_spacing:
            chars = [c for c in text if not re.match(_SPACING, c)]
            if not chars:
                raise RuleError("Only spaces or dashes are left once spacing is ignored.")
            return (_SPACING + "*").join(_char(c) for c in chars)
        parts: list[str] = []
        previous_space = True
        for c in text.strip():
            if c.isspace():
                if not previous_space:
                    parts.append(r"\s+")
                previous_space = True
                continue
            if parts and not previous_space:
                parts.append(_HYPHEN_BREAK)
            parts.append(_char(c))
            previous_space = False
        return "".join(parts)


@dataclass
class RuleGroup:
    """A named set of rules that is switched on and off as one. Each rule keeps its own switch."""

    name: str
    enabled: bool = True
    collapsed: bool = False
    id: str = field(default_factory=lambda: uuid.uuid4().hex)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> RuleGroup:
        name, group_id = data.get("name"), data.get("id")
        if not isinstance(name, str) or not name.strip() or not isinstance(group_id, str) or not group_id:
            raise RuleError("group has no name or id")
        # Anything but a clear "off" counts as on: when in doubt, redact.
        return cls(name, data.get("enabled") is not False, data.get("collapsed") is True, group_id)


def _char(c: str) -> str:
    for family in (_DASHES, _SINGLE_QUOTES, _DOUBLE_QUOTES):
        if c in family:
            return "[" + re.escape(family) + "]"
    if c in _ACCENTED:  # "Zoe" also finds "Zoë"; "Zoë" finds only "Zoë"
        return f"[{c}{_ACCENTED[c]}]"
    return re.escape(c)


@dataclass(frozen=True)
class CompiledRule:
    id: str
    pattern: re.Pattern[str]


def compile_rules(rules: list[Rule]) -> list[CompiledRule]:
    """Compile every enabled rule. Raises RuleError rather than skipping one."""
    out = []
    for rule in rules:
        if rule.enabled:
            try:
                out.append(CompiledRule(rule.id, rule.compile()))
            except RuleError as exc:
                raise RuleError(f"“{rule.text}”: {exc}") from exc
    return out


def rules_key(rules: list[Rule]) -> tuple:
    return tuple((r.id,) + r.key() for r in rules if r.enabled)

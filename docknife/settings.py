"""What the app remembers between runs: rules, options and window layout."""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

import platformdirs

from . import APP_NAME
from .rules import Rule, RuleError


def default_path() -> Path:
    override = os.environ.get("DOCKNIFE_CONFIG")
    if override:
        return Path(override)
    return Path(platformdirs.user_config_dir(APP_NAME, appauthor=False, roaming=True)) / "settings.json"


@dataclass
class Settings:
    path: Path
    rules: list[Rule] = field(default_factory=list)
    redact: bool = True
    flatten: bool = False
    thumb_size: int = 190
    last_folder: str = ""
    window: str = ""
    splitter: str = ""
    problem: str = ""  # shown once at start-up

    @classmethod
    def load(cls, path: Path | None = None) -> Settings:
        path = path or default_path()
        settings = cls(path=path)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("not a settings file")
        except FileNotFoundError:
            return settings
        except (OSError, ValueError) as exc:
            # Never overwrite rules we failed to read.
            backup = path.with_name(f"settings-unreadable-{int(time.time())}.json")
            try:
                os.replace(path, backup)
                where = f" The old file was kept as {backup}."
            except OSError:
                where = ""
            settings.problem = f"Your saved rules could not be read ({exc}).{where}"
            return settings
        skipped = 0
        for entry in data.get("rules", []):
            try:
                settings.rules.append(Rule.from_dict(entry))
            except (RuleError, TypeError, AttributeError):
                skipped += 1
        if skipped:
            settings.problem = f"{skipped} saved rule(s) could not be read and were left out."
        for name in ("redact", "flatten", "thumb_size", "last_folder", "window", "splitter"):
            if isinstance(data.get(name), type(getattr(settings, name))):
                setattr(settings, name, data[name])
        return settings

    def save(self) -> None:
        data = {
            "version": 1,
            "rules": [rule.to_dict() for rule in self.rules if rule.remember],
            "redact": self.redact,
            "flatten": self.flatten,
            "thumb_size": self.thumb_size,
            "last_folder": self.last_folder,
            "window": self.window,
            "splitter": self.splitter,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        handle = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(handle, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        os.replace(temporary, self.path)

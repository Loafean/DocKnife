"""The arrangement being worked on: open files, the page list and undo."""

from __future__ import annotations

import itertools
from collections.abc import Callable, Iterable
from dataclasses import replace

from .export import PageItem
from .source import A4, Source
from .textmap import Box

_UNDO_LIMIT = 200


class Workspace:
    def __init__(self) -> None:
        self.sources: dict[int, Source] = {}
        self.items: tuple[PageItem, ...] = ()
        self.on_change: Callable[[], None] = lambda: None
        self._undo: list[tuple[str, tuple[PageItem, ...]]] = []
        self._redo: list[tuple[str, tuple[PageItem, ...]]] = []
        self._saved: tuple[PageItem, ...] = ()
        self._uids = itertools.count(1)

    # --- state ---

    @property
    def modified(self) -> bool:
        return bool(self.items) and self.items != self._saved

    def mark_saved(self) -> None:
        self._saved = self.items

    def undo_label(self) -> str | None:
        return self._undo[-1][0] if self._undo else None

    def redo_label(self) -> str | None:
        return self._redo[-1][0] if self._redo else None

    def index(self, uid: int) -> int:
        return next(i for i, item in enumerate(self.items) if item.uid == uid)

    def _commit(self, label: str, items: Iterable[PageItem]) -> None:
        items = tuple(items)
        if items == self.items:
            return
        self._undo.append((label, self.items))
        del self._undo[:-_UNDO_LIMIT]
        self._redo.clear()
        self.items = items
        self.on_change()

    def undo(self) -> None:
        if self._undo:
            label, items = self._undo.pop()
            self._redo.append((label, self.items))
            self.items = items
            self.on_change()

    def redo(self) -> None:
        if self._redo:
            label, items = self._redo.pop()
            self._undo.append((label, self.items))
            self.items = items
            self.on_change()

    # --- changes ---

    def add_sources(self, sources: list[Source], at: int | None = None) -> list[int]:
        new = []
        for source in sources:
            self.sources[source.id] = source
            for number, page in enumerate(source.pages):
                new.append(
                    PageItem(
                        source=source.id,
                        page=number,
                        rotation=page.rotation,
                        crop=page.crop,
                        width=page.width,
                        height=page.height,
                        boxes=page.boxes,
                        uid=next(self._uids),
                    )
                )
        return self._insert("Add pages", new, at)

    def insert_blank(self, at: int | None) -> list[int]:
        w, h = A4
        if self.items:
            like = self.items[min(at if at is not None else len(self.items), len(self.items)) - 1]
            w, h = like.crop[2] - like.crop[0], like.crop[3] - like.crop[1]
            if like.rotation % 180:
                w, h = h, w
        return self._insert("Insert blank page", [PageItem(None, 0, 0, (0, 0, w, h), w, h, uid=next(self._uids))], at)

    def paste(self, items: Iterable[PageItem], at: int | None, label: str = "Paste") -> list[int]:
        return self._insert(label, [replace(item, uid=next(self._uids)) for item in items], at)

    def _insert(self, label: str, new: list[PageItem], at: int | None) -> list[int]:
        at = len(self.items) if at is None else at
        self._commit(label, self.items[:at] + tuple(new) + self.items[at:])
        return [item.uid for item in new]

    def delete(self, uids: set[int], label: str = "Delete") -> None:
        self._commit(label, (item for item in self.items if item.uid not in uids))

    def move(self, uids: set[int], at: int) -> None:
        moving = [item for item in self.items if item.uid in uids]
        before = [item for item in self.items[:at] if item.uid not in uids]
        after = [item for item in self.items[at:] if item.uid not in uids]
        self._commit("Move", before + moving + after)

    def rotate(self, uids: set[int], degrees: int) -> None:
        self._change("Rotate", uids, lambda item: replace(item, rotation=(item.rotation + degrees) % 360))

    def reverse(self, uids: set[int]) -> None:
        flipped = iter([item for item in self.items if item.uid in uids][::-1])
        self._commit("Reverse order", [next(flipped) if item.uid in uids else item for item in self.items])

    def duplicate(self, uids: set[int]) -> list[int]:
        chosen = [item for item in self.items if item.uid in uids]
        return self.paste(chosen, self.index(chosen[-1].uid) + 1, "Duplicate") if chosen else []

    def set_boxes(self, uid: int, boxes: tuple[Box, ...], label: str) -> None:
        self._change(label, {uid}, lambda item: replace(item, boxes=boxes))

    def set_crop(self, crops: dict[int, Box]) -> None:
        self._change("Crop", set(crops), lambda item: replace(item, crop=crops[item.uid]))

    def original_crop(self, item: PageItem) -> Box:
        if item.source is None:
            return (0, 0, item.width, item.height)
        return self.sources[item.source].pages[item.page].crop

    def _change(self, label: str, uids: set[int], change: Callable[[PageItem], PageItem]) -> None:
        self._commit(label, [change(item) if item.uid in uids else item for item in self.items])

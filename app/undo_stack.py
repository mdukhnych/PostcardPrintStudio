"""Snapshot-based Undo / Redo manager for PostcardProject state."""

from __future__ import annotations

import copy
from dataclasses import dataclass

from core.models.postcard import PostcardProject


@dataclass(frozen=True)
class _HistoryEntry:
    label: str
    snapshot: dict


class UndoStack:
    """Bounded undo/redo history storing serialized PostcardProject snapshots."""

    def __init__(self, max_depth: int = 80) -> None:
        self._max_depth = max_depth
        self._undo: list[_HistoryEntry] = []
        self._redo: list[_HistoryEntry] = []
        self._current: _HistoryEntry | None = None

    def reset(self, project: PostcardProject, label: str = "Початковий стан") -> None:
        self._undo.clear()
        self._redo.clear()
        self._current = _HistoryEntry(label=label, snapshot=copy.deepcopy(project.to_dict()))

    def push(self, project: PostcardProject, label: str = "Зміна") -> bool:
        """Push a new state if it actually differs from the current snapshot."""
        new_snap = copy.deepcopy(project.to_dict())
        # Ignore timestamp-only changes when comparing
        if self._current is not None and self._equal_ignoring_timestamps(
            self._current.snapshot, new_snap
        ):
            return False
        if self._current is not None:
            self._undo.append(self._current)
            if len(self._undo) > self._max_depth:
                self._undo.pop(0)
        self._current = _HistoryEntry(label=label, snapshot=new_snap)
        self._redo.clear()
        return True

    @staticmethod
    def _equal_ignoring_timestamps(a: dict, b: dict) -> bool:
        a_cmp = {k: v for k, v in a.items() if k not in ("updated_at", "created_at")}
        b_cmp = {k: v for k, v in b.items() if k not in ("updated_at", "created_at")}
        return a_cmp == b_cmp

    @property
    def can_undo(self) -> bool:
        return len(self._undo) > 0

    @property
    def can_redo(self) -> bool:
        return len(self._redo) > 0

    @property
    def undo_label(self) -> str:
        return self._current.label if (self._current and self._undo) else ""

    @property
    def redo_label(self) -> str:
        return self._redo[-1].label if self._redo else ""

    def undo(self) -> PostcardProject | None:
        if not self._undo or self._current is None:
            return None
        self._redo.append(self._current)
        self._current = self._undo.pop()
        return PostcardProject.from_dict(copy.deepcopy(self._current.snapshot))

    def redo(self) -> PostcardProject | None:
        if not self._redo or self._current is None:
            return None
        self._undo.append(self._current)
        self._current = self._redo.pop()
        return PostcardProject.from_dict(copy.deepcopy(self._current.snapshot))

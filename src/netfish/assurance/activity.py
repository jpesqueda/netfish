"""Directory layout of a change activity::

    <output>/<CHANGE_ID>/
        Pre_Checks/            (or Pre_Checks_<timestamp>/ with --timestamp)
        Post_Checks/
        Diffs/
        Reports/
        Logs/

Without a change ID the folders are created directly under ``<output>``.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from ..exceptions import SnapshotError, SnapshotExistsError
from .storage import MANIFEST, check_target, timestamped

Phase = Literal["pre", "post", "topology"]

SNAPSHOT_DIRS: dict[str, str] = {"pre": "Pre_Checks", "post": "Post_Checks",
                                 "topology": "Topology_Checks"}
_SNAPSHOT_NAME = {phase: re.compile(rf"{name}(?:_\d{{8}}-\d{{6}})?")
                  for phase, name in SNAPSHOT_DIRS.items()}
_CHANGE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def validate_change_id(change_id: str) -> str:
    if not _CHANGE_ID.match(change_id) or ".." in change_id:
        raise SnapshotError(
            f"invalid change ID {change_id!r}: use 1-64 letters, digits, '.', '_' or '-'"
        )
    return change_id


@dataclass(frozen=True)
class Activity:
    """Folders of one change activity."""

    root: Path
    change_id: str | None = None

    @classmethod
    def create(cls, output: str | Path = ".", change_id: str | None = None) -> Activity:
        base = Path(output)
        if change_id:
            return cls(base / validate_change_id(change_id), change_id)
        return cls(base, None)

    @property
    def diffs(self) -> Path:
        return self.root / "Diffs"

    @property
    def reports(self) -> Path:
        return self.root / "Reports"

    @property
    def logs(self) -> Path:
        return self.root / "Logs"

    def snapshot_dir(self, phase: Phase) -> Path:
        return self.root / SNAPSHOT_DIRS[phase]

    def new_snapshot_target(self, phase: Phase, *, overwrite: bool = False,
                            timestamp: bool = False) -> Path:
        """Where to write a new PRE/POST snapshot, refusing to clobber an old one."""
        target = self.snapshot_dir(phase)
        if timestamp:
            base = target
            target = timestamped(base)
            while target.exists() and not overwrite:  # two rounds in the same second
                time.sleep(0.1)
                target = timestamped(base)
        check_target(target, overwrite=overwrite)
        return target

    def snapshots(self, phase: Phase) -> list[Path]:
        """All PRE (or POST) snapshots of the activity, oldest first."""
        found: list[tuple[str, Path]] = []
        if not self.root.is_dir():
            return []
        for p in self.root.iterdir():
            if p.is_dir() and _SNAPSHOT_NAME[phase].fullmatch(p.name) \
                    and (p / MANIFEST).is_file():
                try:
                    taken = json.loads((p / MANIFEST).read_text(encoding="utf-8")).get(
                        "taken_at", "")
                except (OSError, ValueError):
                    taken = ""
                found.append((str(taken), p))
        # New label-based snapshots coexist with legacy activity folders.
        if phase in ("pre", "post"):
            for p in (self.root / "snapshots").glob("*/manifest.json"):
                try:
                    meta = json.loads(p.read_text(encoding="utf-8"))
                    if str(meta.get("label", "")).lower() == phase:
                        found.append((str(meta.get("taken_at", "")), p.parent))
                except (OSError, ValueError, AttributeError):
                    continue
        return [p for _, p in sorted(found, key=lambda t: (t[0], t[1].name))]

    def latest(self, phase: Phase) -> Path:
        snaps = self.snapshots(phase)
        if not snaps:
            raise SnapshotError(
                f"no {SNAPSHOT_DIRS[phase]} snapshot found in {self.root}")
        return snaps[-1]


__all__ = ["Activity", "SNAPSHOT_DIRS", "SnapshotExistsError", "validate_change_id"]

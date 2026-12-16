"""Per-device checkpoints of a running collection (``--resume``).

Every device that finishes is written to ``<dir>/<device>.json`` (atomic
rename, owner-only permissions where the OS supports them). An interrupted run
can then be resumed: devices already collected successfully are reused, the
rest are collected again. Checkpoints hold the same data as the snapshot
(including a configuration backup when one was requested) and never
credentials; they are deleted once the snapshot is saved.
"""

from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from typing import Any

_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


class CheckpointStore:
    def __init__(self, directory: str | Path) -> None:
        self.dir = Path(directory)
        self._lock = threading.Lock()

    def _path(self, device: str) -> Path:
        return self.dir / (_SAFE.sub("_", device) + ".json")

    def write(self, data: dict[str, Any]) -> Path:
        path = self._path(str(data["device"]))
        with self._lock:
            self.dir.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, default=str), encoding="utf-8")
            try:
                os.chmod(tmp, 0o600)
            except OSError:  # Windows / exotic filesystems: best effort
                pass
            os.replace(tmp, path)
        return path

    def load(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        if not self.dir.is_dir():
            return out
        for f in sorted(self.dir.glob("*.json")):
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue  # a torn checkpoint is ignored: that device is collected again
            if isinstance(data, dict) and data.get("device"):
                out[str(data["device"])] = data
        return out

    def clear(self) -> None:
        if not self.dir.is_dir():
            return
        for f in self.dir.glob("*"):
            try:
                f.unlink()
            except OSError:
                pass
        try:
            self.dir.rmdir()
        except OSError:
            pass


def completed(data: dict[str, Any]) -> bool:
    """True when a checkpointed device was collected completely (no retry needed)."""
    cap = data.get("capture") or {}
    return cap.get("status") == "SUCCESS"


__all__ = ["CheckpointStore", "completed"]

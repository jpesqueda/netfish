"""Safe, atomic on-disk storage for snapshots.

* :func:`safe_name` turns device, feature and command names into file names
  that cannot escape the snapshot directory and are valid on Windows.
* :func:`atomic_write_dir` writes a whole directory to a temporary sibling and
  swaps it into place, so a crash never leaves a half-written snapshot that
  looks complete, and files from an older snapshot are never left behind.
* :func:`check_target` refuses to replace an existing snapshot unless asked to,
  and never deletes a directory that is not a netfish snapshot.
"""

from __future__ import annotations

import hashlib
import re
import shutil
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from ..exceptions import SnapshotError, SnapshotExistsError

MANIFEST = "manifest.json"

_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")
_WINDOWS_RESERVED = {
    "con", "prn", "aux", "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
}


def safe_name(name: str) -> str:
    """A file-system safe, collision-resistant version of ``name``.

    Names made only of ``[A-Za-z0-9._-]`` that are not ``.``/``..``, do not start
    with a dot and are not Windows reserved names are kept as they are, so the
    layout stays readable (``R1/interface.json``). Anything else is sanitized and
    suffixed with a short hash of the original name to avoid collisions.
    """
    if not name:
        raise SnapshotError("empty name cannot be stored in a snapshot")
    cleaned = _UNSAFE.sub("_", name).strip("._") or "_"
    stem = cleaned.split(".")[0].lower()
    if cleaned == name and not name.startswith(".") and stem not in _WINDOWS_RESERVED:
        return name
    digest = hashlib.sha256(name.encode("utf-8")).hexdigest()[:8]
    return f"{cleaned[:80]}-{digest}"


def ensure_within(root: Path, path: Path) -> Path:
    """Return ``path`` resolved, raising if it is outside ``root``."""
    resolved = path.resolve()
    if not resolved.is_relative_to(root.resolve()):
        raise SnapshotError(f"path {path} escapes the snapshot directory {root}")
    return resolved


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def is_snapshot_dir(path: Path) -> bool:
    return (path / MANIFEST).is_file()


def check_target(path: Path, *, overwrite: bool) -> None:
    """Validate that a snapshot may be written to ``path``.

    * Missing or empty directory: fine.
    * Existing file: error.
    * Existing snapshot: :class:`SnapshotExistsError` unless ``overwrite``.
    * Existing non-empty directory that is not a snapshot: always an error, so a
      typo in ``--output`` can never wipe an unrelated folder.
    """
    if not path.exists():
        return
    if not path.is_dir():
        raise SnapshotError(f"{path} exists and is not a directory")
    if not any(path.iterdir()):
        return
    if not is_snapshot_dir(path):
        raise SnapshotError(
            f"{path} is not empty and is not a netfish snapshot; refusing to write into it"
        )
    if not overwrite:
        raise SnapshotExistsError(
            f"{path} already contains a snapshot; use --overwrite or --timestamp"
        )


def timestamped(path: Path, when: datetime | None = None) -> Path:
    """``Pre_Checks`` -> ``Pre_Checks_20261210-185800`` (UTC)."""
    stamp = (when or datetime.now(timezone.utc)).strftime("%Y%m%d-%H%M%S")
    return path.with_name(f"{path.name}_{stamp}")


def atomic_write_dir(target: Path, writer: Callable[[Path], None], *, overwrite: bool) -> Path:
    """Run ``writer(tmpdir)`` and move the result to ``target`` in one step.

    The previous content of ``target`` (only allowed with ``overwrite``) is
    renamed aside first and deleted only after the new snapshot is in place.
    """
    target = Path(target)
    check_target(target, overwrite=overwrite)
    parent = target.parent if str(target.parent) else Path(".")
    parent.mkdir(parents=True, exist_ok=True)
    token = uuid.uuid4().hex[:8]
    tmp = parent / f".{target.name}.tmp-{token}"
    old = parent / f".{target.name}.old-{token}"
    tmp.mkdir()
    try:
        writer(tmp)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    moved_old = False
    try:
        if target.exists():
            target.rename(old)
            moved_old = True
        tmp.rename(target)
    except BaseException:
        if moved_old and not target.exists():
            old.rename(target)
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    if moved_old:
        shutil.rmtree(old, ignore_errors=True)
    return target

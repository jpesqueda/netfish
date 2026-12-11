"""Golden snapshots: named, verified baselines of a known-good network state.

Layout of a store (default ``~/.netfish/golden``, or ``$NETFISH_GOLDEN_DIR``)::

    <store>/<name>/golden.json      name, description, created_at, source
    <store>/<name>/snapshot/        a regular netfish snapshot (checksummed)

A golden is only created from a snapshot whose capture is complete (SUCCESS)
unless explicitly allowed, because a baseline with gaps would hide changes.
Imports are extracted with path, link, size and count checks and are accepted
only if the snapshot inside passes its integrity check.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import uuid
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

from ..exceptions import SnapshotError, SnapshotExistsError

GOLDEN_FILE = "golden.json"
SNAPSHOT_DIR = "snapshot"
ENV_STORE = "NETFISH_GOLDEN_DIR"
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
#: limits for imported archives
MAX_FILES = 20_000
MAX_BYTES = 1024 * 1024 * 1024  # 1 GiB uncompressed


class GoldenError(SnapshotError):
    """Invalid golden name, missing golden, or rejected archive."""


def default_store() -> Path:
    env = os.environ.get(ENV_STORE)
    return Path(env) if env else Path.home() / ".netfish" / "golden"


def validate_name(name: str) -> str:
    if not NAME_RE.match(name or "") or ".." in name:
        raise GoldenError(f"invalid golden name {name!r}: use letters, digits, '.', '_' or '-' "
                          "(max 64, starting with a letter or digit)")
    return name


@dataclass(frozen=True)
class Golden:
    name: str
    path: Path
    meta: dict[str, Any]

    @property
    def snapshot_dir(self) -> Path:
        return self.path / SNAPSHOT_DIR


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class GoldenStore:
    def __init__(self, root: str | Path | None = None) -> None:
        self.root = Path(root) if root else default_store()

    # ------------------------------------------------------------------ #
    def path(self, name: str) -> Path:
        return self.root / validate_name(name)

    def get(self, name: str) -> Golden:
        path = self.path(name)
        meta_file = path / GOLDEN_FILE
        if not meta_file.is_file():
            raise GoldenError(f"no golden snapshot named {name!r} in {self.root}")
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise GoldenError(f"{meta_file}: unreadable: {exc}") from exc
        return Golden(name, path, meta if isinstance(meta, dict) else {})

    def entries(self) -> list[Golden]:
        if not self.root.is_dir():
            return []
        out = []
        for p in sorted(self.root.iterdir()):
            if p.is_dir() and NAME_RE.match(p.name) and (p / GOLDEN_FILE).is_file():
                out.append(self.get(p.name))
        return out

    # ------------------------------------------------------------------ #
    def create(self, name: str, source: str | Path, *, description: str = "",
               overwrite: bool = False, allow_partial: bool = False) -> Golden:
        from ..snapshot import Snapshot

        target = self.path(name)
        self._check_target(target, overwrite)
        snap = Snapshot.load(source, verify=True)
        if not snap.status.ok and not allow_partial:
            raise GoldenError(
                f"{source}: capture status is {snap.status.value}; a golden baseline must be "
                "complete (use --allow-partial to accept it anyway)")
        meta = {"name": name, "description": description, "created_at": _now(),
                "source": {"path": str(Path(source).resolve()), "snapshot_id": snap.snapshot_id,
                           "taken_at": snap.taken_at, "change_id": snap.change_id,
                           "status": snap.status.value},
                "devices": snap.devices}

        def write(tmp: Path) -> None:
            snap.save(tmp / SNAPSHOT_DIR)
            (tmp / GOLDEN_FILE).write_text(json.dumps(meta, indent=2, ensure_ascii=False),
                                           encoding="utf-8")

        self._swap_in(target, write)
        return self.get(name)

    def delete(self, name: str) -> Path:
        golden = self.get(name)
        shutil.rmtree(golden.path)
        return golden.path

    # ------------------------------------------------------------------ #
    def export(self, name: str, dest: str | Path) -> Path:
        golden = self.get(name)
        dest = Path(dest)
        if dest.is_dir() or not dest.suffix:  # a directory, existing or not
            dest = dest / f"{name}.golden.zip"
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(f".{dest.name}.tmp-{uuid.uuid4().hex[:8]}")
        try:
            with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for f in sorted(golden.path.rglob("*")):
                    if f.is_file() and not f.is_symlink():
                        zf.write(f, f.relative_to(golden.path).as_posix())
            os.replace(tmp, dest)
        finally:
            tmp.unlink(missing_ok=True)
        return dest

    def import_(self, archive: str | Path, *, name: str | None = None,
                overwrite: bool = False) -> Golden:
        from ..snapshot import Snapshot

        archive = Path(archive)
        if not zipfile.is_zipfile(archive):
            raise GoldenError(f"{archive}: not a zip archive")
        self.root.mkdir(parents=True, exist_ok=True)
        staging = self.root / f".import-{uuid.uuid4().hex[:8]}"
        staging.mkdir()
        try:
            with zipfile.ZipFile(archive) as zf:
                _safe_extract(zf, staging)
            meta_file = staging / GOLDEN_FILE
            if not meta_file.is_file() or not (staging / SNAPSHOT_DIR).is_dir():
                raise GoldenError(f"{archive}: not a netfish golden archive "
                                  f"(needs {GOLDEN_FILE} and {SNAPSHOT_DIR}/)")
            try:
                meta = json.loads(meta_file.read_text(encoding="utf-8"))
            except ValueError as exc:
                raise GoldenError(f"{archive}: invalid {GOLDEN_FILE}: {exc}") from exc
            if not isinstance(meta, dict):
                raise GoldenError(f"{archive}: invalid {GOLDEN_FILE}")
            Snapshot.load(staging / SNAPSHOT_DIR, verify=True)  # integrity errors raise
            final = validate_name(name or str(meta.get("name", "")))
            meta["name"] = final
            meta["imported_at"] = _now()
            meta["imported_from"] = archive.name
            meta_file.write_text(json.dumps(meta, indent=2, ensure_ascii=False),
                                 encoding="utf-8")
            target = self.path(final)
            self._check_target(target, overwrite)
            old = None
            if target.exists():
                old = target.with_name(f".{final}.old-{uuid.uuid4().hex[:8]}")
                target.rename(old)
            staging.rename(target)
            if old is not None:
                shutil.rmtree(old, ignore_errors=True)
        finally:
            if staging.exists():
                shutil.rmtree(staging, ignore_errors=True)
        return self.get(final)

    # ------------------------------------------------------------------ #
    def _check_target(self, target: Path, overwrite: bool) -> None:
        if target.exists() and not (target / GOLDEN_FILE).is_file():
            raise GoldenError(f"{target} exists and is not a golden snapshot; not touching it")
        if target.exists() and not overwrite:
            raise SnapshotExistsError(f"golden snapshot {target.name!r} already exists "
                                      "(use --overwrite to replace it)")

    def _swap_in(self, target: Path, writer: Any) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        token = uuid.uuid4().hex[:8]
        tmp = target.with_name(f".{target.name}.tmp-{token}")
        tmp.mkdir()
        try:
            writer(tmp)
            old = None
            if target.exists():
                old = target.with_name(f".{target.name}.old-{token}")
                target.rename(old)
            tmp.rename(target)
            if old is not None:
                shutil.rmtree(old, ignore_errors=True)
        finally:
            if tmp.exists():
                shutil.rmtree(tmp, ignore_errors=True)


def _safe_extract(zf: zipfile.ZipFile, dest: Path) -> None:
    """Extract ``zf`` into ``dest`` refusing traversal, links, devices and zip bombs."""
    infos = zf.infolist()
    if len(infos) > MAX_FILES:
        raise GoldenError(f"archive has {len(infos)} entries (max {MAX_FILES})")
    total = 0
    root = dest.resolve()
    for info in infos:
        name = info.filename
        pure = PurePosixPath(name.replace("\\", "/"))
        if (pure.is_absolute() or ".." in pure.parts or ":" in name
                or name.startswith(("/", "\\"))):
            raise GoldenError(f"archive entry {name!r} escapes the destination")
        ftype = stat.S_IFMT(info.external_attr >> 16)  # 0 when the archiver set no type
        if ftype and ftype not in (stat.S_IFREG, stat.S_IFDIR):
            raise GoldenError(f"archive entry {name!r} is not a regular file")
        total += info.file_size
        if total > MAX_BYTES:
            raise GoldenError(f"archive expands to more than {MAX_BYTES} bytes")
        out = (dest / pure).resolve()
        if root not in out.parents and out != root:
            raise GoldenError(f"archive entry {name!r} escapes the destination")
        if info.is_dir():
            out.mkdir(parents=True, exist_ok=True)
            continue
        out.parent.mkdir(parents=True, exist_ok=True)
        written = 0
        with zf.open(info) as src, open(out, "wb") as dst:
            while chunk := src.read(1 << 20):
                written += len(chunk)
                if written > info.file_size:  # lying header
                    raise GoldenError(f"archive entry {name!r} is larger than declared")
                dst.write(chunk)


__all__ = ["ENV_STORE", "Golden", "GoldenError", "GoldenStore", "default_store",
           "validate_name"]

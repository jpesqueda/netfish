"""Before/after snapshots of a testbed or device, and their comparison.

On-disk layout (portable Windows/Linux)::

    snap_before/
        manifest.json                   (schema v2: status, metadata, SHA-256 per file)
        R1/interface.json
        R1/platform.json
        R1/commands/show_clock.txt      (optional raw commands)

::

    before = take_snapshot(tb, features=["interface", "platform"])
    before.save("snap_before")
    ... change ...
    after = take_snapshot(tb, features=["interface", "platform"])
    report = compare(before, after)
    print(report.status)    # PASS / CHANGE / PARTIAL / ERROR
    print(report)

Every device, feature and command carries a :class:`~netfish.status.CaptureStatus`.
:func:`compare` only diffs data that was captured successfully on both sides;
everything else becomes a :class:`ComparisonIssue`, so a failed capture can
never be reported as "no changes".

Snapshots written by netfish 0.1.x (schema v1) can still be loaded and compared.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from .assurance.integrity import (
    SCHEMA_VERSION,
    IntegrityReport,
    compatibility_warnings,
    compute_checksums,
    sign_manifest,
    signing_key,
    verify_files,
)
from .assurance.storage import MANIFEST, atomic_write_dir, ensure_within, safe_name
from .connectors.mock import command_to_filename
from .diff import Change, DiffResult, diff
from .exceptions import SnapshotError, SnapshotIntegrityError
from .profiles import BACKUP_COMMANDS
from .status import (
    COMMAND_REJECTIONS,
    CaptureStatus,
    ExitCode,
    ResultStatus,
    classify_cli_error,
    classify_exception,
    looks_like_cli_error,  # noqa: F401  (re-exported)
    summarize_capture,
)

if TYPE_CHECKING:
    from .device import Device
    from .profiles import Profile
    from .testbed import Testbed

log = logging.getLogger(__name__)

DEFAULT_WORKERS = 20

def _netfish_version() -> str:
    from . import __version__

    return __version__


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------------------- #
# Capture records
# --------------------------------------------------------------------------- #
@dataclass
class ItemCapture:
    """Capture result of one feature or raw command on one device."""

    status: CaptureStatus = CaptureStatus.SUCCESS
    error: str | None = None
    duration: float = 0.0
    #: per-command errors (features only)
    errors: dict[str, str] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status.ok

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"status": self.status.value, "duration": round(self.duration, 3)}
        if self.error:
            out["error"] = self.error
        if self.errors:
            out["errors"] = dict(self.errors)
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ItemCapture:
        return cls(
            status=CaptureStatus(data.get("status", "MISSING_DATA")),
            error=data.get("error"),
            duration=float(data.get("duration", 0.0)),
            errors=dict(data.get("errors", {})),
        )


@dataclass
class DeviceCapture:
    """Capture result of one device."""

    name: str
    os: str = ""
    connect_status: CaptureStatus = CaptureStatus.SUCCESS
    error: str | None = None
    features: dict[str, ItemCapture] = field(default_factory=dict)
    commands: dict[str, ItemCapture] = field(default_factory=dict)
    duration: float = 0.0
    #: running-configuration backup, when requested
    backup: ItemCapture | None = None
    #: items intentionally not collected (unsupported on this platform, optional
    #: command rejected by the device...), with the reason
    skipped: list[str] = field(default_factory=list)

    def _items(self) -> list[ItemCapture]:
        items = [*self.features.values(), *self.commands.values()]
        return [*items, self.backup] if self.backup is not None else items

    @property
    def connected(self) -> bool:
        return self.connect_status.ok

    @property
    def status(self) -> CaptureStatus:
        if not self.connected:
            return self.connect_status
        items = [i.status for i in self._items()]
        return summarize_capture(items) if items else CaptureStatus.SUCCESS

    def counts(self) -> tuple[int, int]:
        """(successful items, requested items)."""
        items = self._items()
        return sum(1 for i in items if i.ok), len(items)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "os": self.os,
            "status": self.status.value,
            "connect_status": self.connect_status.value,
            "duration": round(self.duration, 3),
            "features": {k: v.to_dict() for k, v in self.features.items()},
            "commands": {k: v.to_dict() for k, v in self.commands.items()},
        }
        if self.error:
            out["error"] = self.error
        if self.backup is not None:
            out["backup"] = self.backup.to_dict()
        if self.skipped:
            out["skipped"] = list(self.skipped)
        return out

    @classmethod
    def from_dict(cls, name: str, data: dict[str, Any]) -> DeviceCapture:
        return cls(
            name=name,
            os=data.get("os", ""),
            connect_status=CaptureStatus(data.get("connect_status", "SUCCESS")),
            error=data.get("error"),
            features={k: ItemCapture.from_dict(v) for k, v in data.get("features", {}).items()},
            commands={k: ItemCapture.from_dict(v) for k, v in data.get("commands", {}).items()},
            duration=float(data.get("duration", 0.0)),
            backup=ItemCapture.from_dict(data["backup"]) if data.get("backup") else None,
            skipped=list(data.get("skipped", [])),
        )


def _status_from_message(message: str, stage: str) -> CaptureStatus:
    """Best-effort status for 0.1.x error strings (``"TypeName: message"``)."""
    kind = message.split(":", 1)[0].strip()
    if "Authentication" in kind:
        return CaptureStatus.AUTHENTICATION_ERROR
    if "Timeout" in kind:
        return CaptureStatus.TIMEOUT
    if kind in ("ParserNotFoundError", "FeatureNotSupportedError"):
        return CaptureStatus.UNSUPPORTED
    if kind == "EmptyOutputError":
        return CaptureStatus.MISSING_DATA
    if kind == "SchemaValidationError":
        return CaptureStatus.PARSE_ERROR
    return CaptureStatus.CONNECTION_ERROR if stage == "connect" else CaptureStatus.COMMAND_ERROR


# --------------------------------------------------------------------------- #
# Snapshot
# --------------------------------------------------------------------------- #
@dataclass
class Snapshot:
    #: device -> feature -> info
    features: dict[str, dict[str, dict[str, Any]]] = field(default_factory=dict)
    #: device -> command -> raw output
    commands: dict[str, dict[str, str]] = field(default_factory=dict)
    #: device -> feature/command -> error  (0.1.x compatible view of the failures)
    errors: dict[str, dict[str, str]] = field(default_factory=dict)
    #: feature -> default exclusions when comparing
    excludes: dict[str, list[str]] = field(default_factory=dict)
    taken_at: str = field(default_factory=_now)

    # ---- 0.2.0 ---------------------------------------------------------- #
    #: device -> capture record (status of every feature and command)
    captures: dict[str, DeviceCapture] = field(default_factory=dict)
    #: device -> command -> raw output of the commands behind ``features``
    #: (kept even when parsing failed; used by offline reparse)
    raw: dict[str, dict[str, str]] = field(default_factory=dict)
    #: device -> running configuration
    backups: dict[str, str] = field(default_factory=dict)
    #: raw commands saved as evidence only (never diffed: counters, logs, timers)
    evidence_only: list[str] = field(default_factory=list)
    snapshot_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    schema_version: int = SCHEMA_VERSION
    netfish_version: str = field(default_factory=_netfish_version)
    change_id: str | None = None
    profile: str | None = None
    label: str | None = None
    #: snapshot_id this one was derived from (offline reparse)
    source_snapshot: str | None = None
    duration: float = 0.0
    expected_devices: list[str] = field(default_factory=list)
    expected_features: list[str] = field(default_factory=list)
    expected_commands: list[str] = field(default_factory=list)
    #: device -> identity metadata (discovery: hostname, serial, model, ...)
    identities: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: device -> discovery record (method, driver, score, status, ...)
    discovery: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: device -> capability -> {state, level, source, evidence}
    capabilities: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: set by :meth:`load`
    integrity: IntegrityReport | None = None

    # ------------------------------------------------------------------ #
    # Status
    # ------------------------------------------------------------------ #
    def records(self) -> dict[str, DeviceCapture]:
        """Capture records; derived from ``features/commands/errors`` for 0.1.x data."""
        if self.captures:
            return self.captures
        return self._derive_records()

    def _derive_records(self) -> dict[str, DeviceCapture]:
        from .ops import list_features

        known = set(list_features()) | {f for d in self.features.values() for f in d}
        out: dict[str, DeviceCapture] = {}
        names = sorted(set(self.features) | set(self.commands) | set(self.errors))
        for dev in names:
            rec = out[dev] = DeviceCapture(name=dev)
            errs = self.errors.get(dev, {})
            if "connect" in errs:
                rec.connect_status = _status_from_message(errs["connect"], "connect")
                rec.error = errs["connect"]
                continue
            for feat in self.features.get(dev, {}):
                partial = {k.split(":", 1)[1]: v for k, v in errs.items()
                           if k.startswith(f"{feat}:")}
                rec.features[feat] = ItemCapture(
                    status=CaptureStatus.PARTIAL if partial else CaptureStatus.SUCCESS,
                    errors=partial)
            for cmd in self.commands.get(dev, {}):
                rec.commands[cmd] = ItemCapture()
            for key, msg in errs.items():
                if key in rec.features or key in rec.commands or (
                        ":" in key and key.split(":", 1)[0] in rec.features):
                    continue
                target = rec.features if key in known else rec.commands
                target[key] = ItemCapture(
                    status=_status_from_message(msg, "feature" if key in known else "command"),
                    error=msg)
        return out

    @property
    def devices(self) -> list[str]:
        return sorted(set(self.records()) | set(self.expected_devices))

    @property
    def status(self) -> CaptureStatus:
        """Overall capture status. Expected devices with no record count as missing."""
        recs = self.records()
        statuses = [r.status for r in recs.values()]
        statuses += [CaptureStatus.MISSING_DATA for d in self.expected_devices if d not in recs]
        return summarize_capture(statuses)

    def exit_code(self) -> ExitCode:
        """CLI exit code for this capture (see :class:`~netfish.status.ExitCode`)."""
        recs = self.records()
        if not recs:
            return ExitCode.INCOMPLETE
        if any(not r.connected for r in recs.values()):
            return ExitCode.COLLECTION_FAILED
        return ExitCode.OK if self.status.ok else ExitCode.INCOMPLETE

    def summary(self) -> dict[str, Any]:
        recs = self.records()
        items = [i for r in recs.values() for i in r._items()]
        return {
            "status": self.status.value,
            "devices_expected": len(self.devices),
            "devices_connected": sorted(d for d, r in recs.items() if r.connected),
            "devices_failed": sorted(d for d, r in recs.items() if not r.connected),
            "devices_missing": sorted(d for d in self.expected_devices if d not in recs),
            "items_ok": sum(1 for i in items if i.ok),
            "items_failed": sum(1 for i in items if not i.ok),
        }

    def metadata(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "snapshot_id": self.snapshot_id,
            "netfish_version": self.netfish_version,
            "taken_at": self.taken_at,
            "duration": round(self.duration, 3),
            "change_id": self.change_id,
            "profile": self.profile,
            "label": self.label,
            "source_snapshot": self.source_snapshot,
        }

    # ------------------------------------------------------------------ #
    # Persistence
    # ------------------------------------------------------------------ #
    def save(self, directory: str | Path, *, overwrite: bool = False) -> Path:
        """Write the snapshot atomically to ``directory``.

        Raises :class:`~netfish.exceptions.SnapshotExistsError` when ``directory``
        already holds a snapshot and ``overwrite`` is false. A non-empty directory
        that is not a snapshot is never overwritten.
        """
        target = Path(directory)
        return atomic_write_dir(target, self._write, overwrite=overwrite)

    def _write(self, root: Path) -> None:
        recs = self.records()
        devices = sorted(set(recs) | set(self.features) | set(self.commands) | set(self.errors)
                         | set(self.raw) | set(self.backups))
        dev_dirs = _unique_names(devices)
        layout: dict[str, Any] = {}
        for dev in devices:
            ddir = root / dev_dirs[dev]
            feats = self.features.get(dev, {})
            cmds = self.commands.get(dev, {})
            raws = self.raw.get(dev, {})
            raw_files = _unique_files(list(raws))
            feat_files = {f: n + ".json" for f, n in _unique_names(list(feats)).items()}
            cmd_files = _unique_files(list(cmds))
            for feat, info in feats.items():
                _write_text(ddir / feat_files[feat],
                            json.dumps(info, indent=2, ensure_ascii=False))
            for cmd, out in cmds.items():
                _write_text(ddir / "commands" / cmd_files[cmd], out)
            for cmd, out in raws.items():
                _write_text(ddir / "raw" / raw_files[cmd], out)
            layout[dev] = {"dir": dev_dirs[dev], "features": feat_files, "commands": cmd_files,
                           "raw": raw_files}
            if dev in self.backups:
                _write_text(ddir / "backup" / "running-config.txt", self.backups[dev])
                layout[dev]["backup"] = "backup/running-config.txt"

        manifest: dict[str, Any] = {
            **self.metadata(),
            "status": self.status.value,
            "summary": self.summary(),
            "expected": {
                "devices": sorted(set(self.expected_devices) or set(recs)),
                "features": list(self.expected_features),
                "commands": list(self.expected_commands),
            },
            "evidence_only": sorted(self.evidence_only),
            "identities": self.identities,
            "discovery": self.discovery,
            "capabilities": self.capabilities,
            "captures": {d: r.to_dict() for d, r in sorted(recs.items())},
            "layout": layout,
            # 0.1.x compatible keys
            "devices": devices,
            "excludes": self.excludes,
            "errors": self.errors,
            "commands": {d: sorted(c) for d, c in self.commands.items()},
            "files": compute_checksums(root),
        }
        key = signing_key()
        if key is not None:
            manifest["signature"] = sign_manifest(manifest, key)
        _write_text(root / MANIFEST, json.dumps(manifest, indent=2, ensure_ascii=False))

    @classmethod
    def load(cls, directory: str | Path, *, verify: bool = True,
             strict_integrity: bool = False) -> Snapshot:
        """Load a snapshot written by netfish 0.1.x (schema v1) or 0.2.x (schema v2).

        With ``verify`` (default) the SHA-256 checksums of a v2 snapshot are
        checked and :class:`~netfish.exceptions.SnapshotIntegrityError` is raised
        on any mismatch or missing file. Files not listed in the manifest are
        never loaded.

        ``strict_integrity`` also fails on files not listed in the manifest, on
        schema v1 snapshots (no checksums) and on unsigned manifests when
        ``$NETFISH_SNAPSHOT_KEY`` is set.
        """
        root = Path(directory)
        mpath = root / MANIFEST
        if not mpath.is_file():
            raise SnapshotIntegrityError(f"{root}: no {MANIFEST}; not a netfish snapshot")
        try:
            manifest = json.loads(mpath.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise SnapshotIntegrityError(f"{mpath}: unreadable manifest: {exc}") from exc
        if not isinstance(manifest, dict):
            raise SnapshotIntegrityError(f"{mpath}: manifest is not a JSON object")
        integrity = verify_files(root, manifest, strict=strict_integrity)
        if (verify or strict_integrity) and not integrity.ok:
            raise SnapshotIntegrityError(
                f"{root}: integrity check failed: " + "; ".join(integrity.errors))
        try:
            if int(manifest.get("schema_version", 1)) >= 2:
                snap = cls._load_v2(root, manifest)
            else:
                snap = cls._load_v1(root, manifest)
        except SnapshotError:
            raise
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise SnapshotIntegrityError(f"{root}: corrupt snapshot: {exc}") from exc
        snap.integrity = integrity
        return snap

    @classmethod
    def _load_v1(cls, root: Path, manifest: dict[str, Any]) -> Snapshot:
        snap = cls(
            errors=manifest.get("errors", {}),
            excludes=manifest.get("excludes", {}),
            taken_at=manifest.get("taken_at", ""),
            schema_version=1,
            snapshot_id="",
            netfish_version="0.1.x",
        )
        for dev in manifest.get("devices", []):
            ddir = ensure_within(root, root / dev)
            for f in sorted(ddir.glob("*.json")) if ddir.is_dir() else []:
                snap.features.setdefault(dev, {})[f.stem] = json.loads(
                    f.read_text(encoding="utf-8"))
            for cmd in manifest.get("commands", {}).get(dev, []):
                p = ensure_within(root, ddir / "commands" / command_to_filename(cmd))
                if p.exists():
                    snap.commands.setdefault(dev, {})[cmd] = p.read_text(encoding="utf-8")
        snap.expected_devices = list(manifest.get("devices", []))
        return snap

    @classmethod
    def _load_v2(cls, root: Path, manifest: dict[str, Any]) -> Snapshot:
        expected = manifest.get("expected", {})
        snap = cls(
            errors=manifest.get("errors", {}),
            excludes=manifest.get("excludes", {}),
            taken_at=manifest.get("taken_at", ""),
            schema_version=int(manifest["schema_version"]),
            snapshot_id=manifest.get("snapshot_id", ""),
            netfish_version=manifest.get("netfish_version", ""),
            change_id=manifest.get("change_id"),
            profile=manifest.get("profile"),
            label=manifest.get("label"),
            source_snapshot=manifest.get("source_snapshot"),
            duration=float(manifest.get("duration", 0.0)),
            expected_devices=list(expected.get("devices", [])),
            expected_features=list(expected.get("features", [])),
            expected_commands=list(expected.get("commands", [])),
            evidence_only=list(manifest.get("evidence_only", [])),
            identities=dict(manifest.get("identities") or {}),
            discovery=dict(manifest.get("discovery") or {}),
            capabilities=dict(manifest.get("capabilities") or {}),
            captures={d: DeviceCapture.from_dict(d, r)
                      for d, r in manifest.get("captures", {}).items()},
        )
        for dev, lay in manifest.get("layout", {}).items():
            ddir = ensure_within(root, root / lay["dir"])
            for feat, fname in lay.get("features", {}).items():
                p = ensure_within(root, ddir / fname)
                snap.features.setdefault(dev, {})[feat] = json.loads(
                    p.read_text(encoding="utf-8"))
            for cmd, fname in lay.get("commands", {}).items():
                p = ensure_within(root, ddir / "commands" / fname)
                snap.commands.setdefault(dev, {})[cmd] = _read_raw(p)
            for cmd, fname in lay.get("raw", {}).items():
                p = ensure_within(root, ddir / "raw" / fname)
                snap.raw.setdefault(dev, {})[cmd] = _read_raw(p)
            if lay.get("backup"):
                snap.backups[dev] = _read_raw(ensure_within(root, ddir / lay["backup"]))
        return snap


def _unique_names(names: Sequence[str]) -> dict[str, str]:
    """name -> safe file name, unique case-insensitively (Windows file systems)."""
    out: dict[str, str] = {}
    used: set[str] = set()
    for name in names:
        candidate = safe_name(name)
        if candidate.lower() in used:  # e.g. "R1" and "r1" on a case-insensitive disk
            candidate = f"{candidate}-{hashlib.sha256(name.encode()).hexdigest()[:8]}"
        used.add(candidate.lower())
        out[name] = candidate
    return out


def _unique_files(commands: Sequence[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    used: set[str] = set()
    for cmd in commands:
        fname = command_to_filename(cmd)
        if fname.lower() in used or fname in (".txt", MANIFEST):
            fname = fname[:-4] + "-" + hashlib.sha256(cmd.encode()).hexdigest()[:8] + ".txt"
        used.add(fname.lower())
        out[cmd] = fname
    return out


def _read_raw(path: Path) -> str:
    with path.open(encoding="utf-8", newline="") as fh:
        return fh.read()


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # newline="" keeps raw device output byte-identical on Windows
    with path.open("w", encoding="utf-8", newline="") as fh:
        fh.write(text)


# --------------------------------------------------------------------------- #
# Collection
# --------------------------------------------------------------------------- #
def take_snapshot(
    target: Testbed | Device | Sequence[Device],
    *,
    features: Iterable[str] = (),
    commands: Iterable[str] = (),
    connect: bool = True,
    workers: int = DEFAULT_WORKERS,
    change_id: str | None = None,
    profile: str | Profile | None = None,
    label: str | None = None,
    retries: int = 0,
    backoff: float = 1.0,
    backup: bool | None = None,
    command_timeout: float | None = None,
    backup_timeout: float | None = None,
    detect_capabilities: bool | None = None,
) -> Snapshot:
    """Learn ``features`` and capture ``commands`` on one or more devices, in parallel.

    A failure on one device, feature or command never stops the others; it is
    recorded with its :class:`~netfish.status.CaptureStatus` in
    :attr:`Snapshot.captures` (and as text in :attr:`Snapshot.errors`).

    ``profile`` (a :class:`~netfish.profiles.Profile` or a profile name) adds
    its features and per-platform commands. With a profile, features not
    supported on a device's platform and optional commands the device rejects
    are *skipped* (listed in ``DeviceCapture.skipped``) rather than failed.

    ``backup`` saves the running configuration (default: the profile's setting).
    ``command_timeout`` / ``backup_timeout`` (seconds) are passed to backends
    that support a per-command timeout (Netmiko ``read_timeout``, Scrapli
    ``timeout_ops``).

    ``detect_capabilities`` (default: when the profile has commands with
    ``requires``) runs the read-only capability detection on each device right
    after connecting, and selects the profile commands accordingly: a command
    whose required capability is DISABLED / NOT_CONFIGURED / UNSUPPORTED is
    skipped as not applicable; one whose capability is unknown runs as optional.
    Devices whose discovery failed (``Device.discovery_error``) are recorded
    with that status and never contacted.

    ``retries`` reconnects after a connection error or timeout, waiting
    ``backoff * 2**attempt`` seconds (capped at 30 s). Authentication errors are
    never retried, so accounts are not locked out.
    """
    from concurrent.futures import ThreadPoolExecutor

    from .device import Device
    from .ops import get_feature
    from .profiles import load_profile

    if workers < 1:
        raise ValueError("workers must be >= 1")
    if retries < 0:
        raise ValueError("retries must be >= 0")
    prof = load_profile(profile) if isinstance(profile, str) else profile
    devices = [target] if isinstance(target, Device) else list(target)
    user_feats = list(dict.fromkeys(features))
    feats = list(dict.fromkeys([*user_feats, *(prof.features if prof else []),
                                *(prof.optional_features if prof else [])]))
    optional_feats = set(prof.optional_features if prof else []) - set(user_feats)
    want_caps = bool(prof and prof.needs_capabilities) if detect_capabilities is None \
        else detect_capabilities
    user_cmds = list(dict.fromkeys(commands))
    do_backup = bool(prof.backup) if backup is None and prof else bool(backup)
    expected_cmds = list(dict.fromkeys([*user_cmds, *(prof.all_commands() if prof else [])]))
    snap = Snapshot(change_id=change_id, profile=prof.name if prof else None, label=label,
                    expected_devices=[d.name for d in devices],
                    expected_features=feats, expected_commands=expected_cmds)
    if prof:
        compared = {c.command for cmds in prof.commands.values() for c in cmds if c.compare}
        snap.evidence_only = sorted(set(prof.all_commands()) - compared - set(user_cmds))
    for f in feats:
        snap.excludes[f] = list(get_feature(f).diff_exclude)
    lock = threading.Lock()
    started = time.perf_counter()

    def plan(dev: Device, caps: Mapping[str, Any] | None = None
             ) -> tuple[list[str], list[tuple[str, bool]], list[str]]:
        """(features, [(command, optional)], skipped) for one device."""
        skipped: list[str] = []
        dev_feats = list(user_feats)
        dev_cmds: list[tuple[str, bool]] = [(c, False) for c in user_cmds]
        if prof is None:
            return dev_feats, dev_cmds, skipped
        if prof.platforms and dev.os not in prof.platforms:
            skipped.append(f"profile {prof.name}: platform {dev.os!r} not in "
                           f"{', '.join(prof.platforms)}")
            return dev_feats, dev_cmds, skipped
        for f in [*prof.features, *prof.optional_features]:
            if f in dev_feats:
                continue
            try:
                get_feature(f).commands_for(dev.os)
            except Exception:
                skipped.append(f"feature {f}: not supported on {dev.os}")
                continue
            dev_feats.append(f)
        known = {c for c, _ in dev_cmds}
        for item in prof.commands_for(dev.os):
            if item.command in known:
                continue
            decision = select_command(item, dev, caps or {})
            if decision is None:
                dev_cmds.append((item.command, item.optional))
            elif decision.startswith("optional:"):
                dev_cmds.append((item.command, True))
            else:
                skipped.append(f"command {item.command!r}: {decision}")
        return dev_feats, dev_cmds, skipped

    def work(dev: Device) -> None:
        t0 = time.perf_counter()
        with lock:
            if dev.discovery:
                snap.discovery[dev.name] = dict(dev.discovery)
            if dev.identity:
                snap.identities[dev.name] = dict(dev.identity)
        if dev.discovery_error is not None:
            status, message = dev.discovery_error
            rec = DeviceCapture(name=dev.name, os=dev.os, connect_status=status,
                                error=message, duration=time.perf_counter() - t0)
            with lock:
                snap.captures[dev.name] = rec
                snap.errors[dev.name] = {"connect": message}
            return
        dev_feats, dev_cmds, skipped = plan(dev, dev.capabilities)
        rec = DeviceCapture(name=dev.name, os=dev.os, skipped=skipped)
        feat_data: dict[str, dict[str, Any]] = {}
        cmd_data: dict[str, str] = {}
        raw_data: dict[str, str] = {}
        errors: dict[str, str] = {}
        backup_cmd = BACKUP_COMMANDS.get(dev.os) if do_backup else None
        if do_backup and backup_cmd is None:
            rec.skipped.append(f"backup: no running-config command known for {dev.os}")
        try:
            if connect and not dev.connected:
                _connect_with_retries(dev, retries, backoff)
        except Exception as exc:
            rec.connect_status = classify_exception(exc, "connect")
            rec.error = errors["connect"] = f"{type(exc).__name__}: {exc}"
            log.info("%s: connection failed (%s): %s", dev.name, rec.connect_status, exc)
            not_collected = f"not collected: {rec.connect_status.value} on connect"
            for f in dev_feats:
                rec.features[f] = ItemCapture(rec.connect_status, not_collected)
            for c, _ in dev_cmds:
                rec.commands[c] = ItemCapture(rec.connect_status, not_collected)
            if backup_cmd:
                rec.backup = ItemCapture(rec.connect_status, not_collected)
        else:
            timeout_kw = getattr(dev.backend, "timeout_kwarg", None)
            saved_kwargs = dict(dev.command_kwargs)
            if timeout_kw and command_timeout:
                dev.command_kwargs[timeout_kw] = command_timeout
            if want_caps:
                caps = _device_capabilities(dev)
                with lock:
                    snap.capabilities[dev.name] = caps
                dev_feats, dev_cmds, skipped = plan(dev, caps)
                rec.skipped = skipped
            for f in dev_feats:
                item = _learn_feature(dev, f, feat_data, errors, raw_data)
                if f in optional_feats and item.status in (*COMMAND_REJECTIONS,
                                                           CaptureStatus.MISSING_DATA):
                    errors.pop(f, None)
                    rec.skipped.append(f"feature {f}: not available on the device "
                                       f"(optional, {item.status.value})")
                    continue
                rec.features[f] = item
            for c, optional in dev_cmds:
                item = _run_command(dev, c, cmd_data, errors)
                # only "the device does not know this command" is skipped; an
                # authorization or transport error is never hidden as a skip
                if optional and item.status in COMMAND_REJECTIONS:
                    cmd_data.pop(c, None)
                    errors.pop(c, None)
                    rec.skipped.append(f"command {c!r}: rejected by the device (optional)")
                    continue
                rec.commands[c] = item
            if backup_cmd:
                backup_out: dict[str, str] = {}
                extra = {timeout_kw: backup_timeout} if timeout_kw and backup_timeout else {}
                rec.backup = _run_command(dev, backup_cmd, backup_out, errors, **extra)
                if rec.backup.ok:
                    with lock:
                        snap.backups[dev.name] = backup_out[backup_cmd]
                elif backup_cmd in errors:
                    errors["backup"] = errors.pop(backup_cmd)
            dev.command_kwargs = saved_kwargs
        rec.duration = time.perf_counter() - t0
        with lock:
            snap.captures[dev.name] = rec
            if feat_data:
                snap.features[dev.name] = feat_data
            if cmd_data:
                snap.commands[dev.name] = cmd_data
            if raw_data:
                snap.raw[dev.name] = raw_data
            if errors:
                snap.errors[dev.name] = errors

    if devices:
        with ThreadPoolExecutor(max_workers=min(workers, len(devices))) as pool:
            list(pool.map(work, devices))
    snap.duration = time.perf_counter() - started
    return snap


def select_command(item: Any, dev: Device, caps: Mapping[str, Any]) -> str | None:
    """Decide whether a profile command applies to ``dev``.

    Returns None (run as declared), ``"optional: <why>"`` (run, but a rejection
    is a skip) or the reason it is not applicable (skip).
    """
    from fnmatch import fnmatchcase

    from .capabilities import NOT_APPLICABLE, CapabilityState, as_states

    ident = dev.identity or {}
    model = str(ident.get("model") or dev.custom.get("model") or "")
    family = str(ident.get("family") or dev.custom.get("family") or "")
    if item.models and not (model and any(fnmatchcase(model.lower(), m.lower())
                                          for m in item.models)):
        return f"not applicable: model {model or 'unknown'} not in {', '.join(item.models)}"
    if item.families and not (family and any(fnmatchcase(family.lower(), f.lower())
                                             for f in item.families)):
        return (f"not applicable: family {family or 'unknown'} not in "
                f"{', '.join(item.families)}")
    if not item.requires:
        return None
    states = as_states({k: v for k, v in caps.items() if k in item.requires})
    for cap in item.requires:
        state = states.get(cap)
        if state in NOT_APPLICABLE:
            return f"not applicable: capability {cap} is {state.value}"
    if all(states.get(c) is CapabilityState.ENABLED for c in item.requires):
        return None
    unknown = [c for c in item.requires if states.get(c) is not CapabilityState.ENABLED]
    return f"optional: capability unknown ({', '.join(unknown)})"


def _device_capabilities(dev: Device) -> dict[str, Any]:
    """Capabilities of a connected device: known ones, else detected now (read-only)."""
    if dev.capabilities:
        return dict(dev.capabilities)
    from types import SimpleNamespace

    from .capabilities import detect_capabilities as detect

    ident = SimpleNamespace(**(dev.identity or {})) if dev.identity else None
    try:
        caps = detect(dev.os, ident, run=lambda c: str(dev.execute(c)))
    except Exception as exc:  # detection must never break the capture
        log.info("%s: capability detection failed: %s", dev.name, exc)
        return {}
    dev.capabilities = {k: v.to_dict() for k, v in caps.items()}
    return dict(dev.capabilities)


def _connect_with_retries(dev: Device, retries: int, backoff: float) -> None:
    attempt = 0
    while True:
        try:
            dev.connect()
            return
        except Exception as exc:
            status = classify_exception(exc, "connect")
            if attempt >= retries or status not in (CaptureStatus.CONNECTION_ERROR,
                                                    CaptureStatus.TIMEOUT):
                raise
            delay = min(backoff * 2 ** attempt, 30.0)
            attempt += 1
            log.info("%s: %s, retry %d/%d in %.1fs", dev.name, status.value, attempt,
                     retries, delay)
            time.sleep(delay)


def _learn_feature(dev: Device, feature: str, out: dict[str, dict[str, Any]],
                   errors: dict[str, str], raw: dict[str, str] | None = None) -> ItemCapture:
    from .ops import get_feature

    t0 = time.perf_counter()
    obj = None
    try:
        obj = get_feature(feature)(dev)
        try:
            obj.learn()
        finally:
            if raw is not None:
                raw.update(getattr(obj, "outputs", {}))
    except Exception as exc:
        failures = dict(obj.failures) if obj is not None else {}
        msg = f"{type(exc).__name__}: {exc}"
        errors[feature] = msg
        if failures:
            status = summarize_capture(classify_exception(e, "feature")
                                       for e in failures.values())
        else:
            status = classify_exception(exc, "feature")
        log.info("%s: feature %s failed (%s): %s", dev.name, feature, status.value, exc)
        return ItemCapture(status=status, error=msg, duration=time.perf_counter() - t0,
                           errors=dict(obj.errors) if obj is not None else {})
    log.debug("%s: feature %s learned (%d command errors, %.2fs)", dev.name, feature,
              len(obj.errors), time.perf_counter() - t0)
    out[feature] = obj.info
    for cmd, err in obj.errors.items():
        errors[f"{feature}:{cmd}"] = err
    return ItemCapture(
        status=CaptureStatus.PARTIAL if obj.errors else CaptureStatus.SUCCESS,
        duration=time.perf_counter() - t0,
        errors=dict(obj.errors),
    )


def _run_command(dev: Device, command: str, out: dict[str, str],
                 errors: dict[str, str], **kwargs: Any) -> ItemCapture:
    t0 = time.perf_counter()
    try:
        raw = dev.execute(command, **kwargs)
    except Exception as exc:
        msg = errors[command] = f"{type(exc).__name__}: {exc}"
        status = classify_exception(exc, "command")
        log.info("%s: %r failed (%s): %s", dev.name, command, status.value, exc)
        return ItemCapture(status=status, error=msg, duration=time.perf_counter() - t0)
    out[command] = str(raw)  # raw output is kept even when the device rejected it
    elapsed = time.perf_counter() - t0
    rejected = classify_cli_error(str(raw))
    if rejected is not None:
        msg = errors[command] = f"CommandError: device rejected the command ({rejected.value})"
        log.info("%s: %r rejected by the device (%s)", dev.name, command, rejected.value)
        return ItemCapture(status=rejected, error=msg, duration=elapsed)
    log.debug("%s: %r ok (%d bytes, %.2fs)", dev.name, command, len(str(raw)), elapsed)
    return ItemCapture(duration=elapsed)


def reparse(snapshot: Snapshot | str | Path, *, verify: bool = True) -> Snapshot:
    """Rebuild the features of a snapshot from its saved raw outputs, offline.

    Returns a **new** snapshot (new ``snapshot_id``, ``source_snapshot`` set to
    the original) with the current parsers' results; the original is untouched.
    Devices that failed to connect keep their original record. Features whose
    raw outputs were not saved (0.1.x snapshots) are ``MISSING_DATA``.
    """
    from .ops import get_feature

    src = snapshot if isinstance(snapshot, Snapshot) else Snapshot.load(snapshot, verify=verify)
    t0 = time.perf_counter()
    out = Snapshot(
        commands={d: dict(c) for d, c in src.commands.items()},
        raw={d: dict(r) for d, r in src.raw.items()},
        excludes=dict(src.excludes), change_id=src.change_id, profile=src.profile,
        label=f"{src.label or 'snapshot'} (reparsed)", source_snapshot=src.snapshot_id or None,
        expected_devices=list(src.expected_devices or src.devices),
        expected_features=list(src.expected_features),
        expected_commands=list(src.expected_commands),
    )
    for name, rec in src.records().items():
        new = DeviceCapture(name=name, os=rec.os, connect_status=rec.connect_status,
                            error=rec.error, commands=dict(rec.commands))
        out.captures[name] = new
        if not rec.connected:
            continue
        outputs = src.raw.get(name, {})
        for feat in rec.features:
            f0 = time.perf_counter()
            obj = None
            try:
                cls = get_feature(feat)
                out.excludes.setdefault(feat, list(cls.diff_exclude))
                obj = cls(None, os=rec.os)
                obj.learn(outputs=outputs)
            except Exception as exc:
                failures = dict(obj.failures) if obj is not None else {}
                status = (summarize_capture(classify_exception(e, "parse")
                                            for e in failures.values())
                          if failures else classify_exception(exc, "parse"))
                msg = f"{type(exc).__name__}: {exc}"
                out.errors.setdefault(name, {})[feat] = msg
                new.features[feat] = ItemCapture(status, msg, time.perf_counter() - f0,
                                                 dict(obj.errors) if obj is not None else {})
                continue
            out.features.setdefault(name, {})[feat] = obj.info
            for cmd, err in obj.errors.items():
                out.errors.setdefault(name, {})[f"{feat}:{cmd}"] = err
            new.features[feat] = ItemCapture(
                CaptureStatus.PARTIAL if obj.errors else CaptureStatus.SUCCESS, None,
                time.perf_counter() - f0, dict(obj.errors))
        for cmd, item in rec.commands.items():
            if not item.ok:
                out.errors.setdefault(name, {})[cmd] = item.error or item.status.value
    out.duration = time.perf_counter() - t0
    return out


# --------------------------------------------------------------------------- #
# Comparison
# --------------------------------------------------------------------------- #
Side = Literal["pre", "post", "both"]
Scope = Literal["snapshot", "device", "feature", "command", "backup"]

#: Running-config lines that change without any configuration change.
CONFIG_VOLATILE: tuple[str, ...] = (
    "Building configuration*",
    "Current configuration :*",
    "! Last configuration change at*",
    "! NVRAM config last updated at*",
    "! No configuration change since last restart*",
    "!Time:*",
    "!Running configuration last done at:*",
    "!Command: show running-config*",
    "ntp clock-period *",
    "! Command: show running-config*",
    "! device: *",
)


@dataclass(frozen=True)
class ComparisonIssue:
    """Something that could not be compared, and why."""

    device: str
    scope: Scope
    name: str
    side: Side
    status: CaptureStatus
    message: str = ""

    def __str__(self) -> str:
        where = {"pre": "PRE", "post": "POST", "both": "PRE and POST"}[self.side]
        what = self.device if self.scope == "device" else f"{self.device} / {self.name}"
        text = f"{what}: {self.status.value} in {where}"
        return f"{text} ({self.message})" if self.message else text

    def to_dict(self) -> dict[str, Any]:
        return {"device": self.device, "scope": self.scope, "name": self.name,
                "side": self.side, "status": self.status.value, "message": self.message}


@dataclass
class ComparisonReport:
    #: device -> feature -> DiffResult
    diffs: dict[str, dict[str, DiffResult]] = field(default_factory=dict)
    #: device -> command -> DiffResult (line by line)
    command_diffs: dict[str, dict[str, DiffResult]] = field(default_factory=dict)
    #: device -> running-configuration diff (volatile header lines ignored)
    config_diffs: dict[str, DiffResult] = field(default_factory=dict)
    #: items that could not be compared (capture failures, missing data)
    issues: list[ComparisonIssue] = field(default_factory=list)
    #: non-blocking remarks (schema mismatch, different change IDs, ...)
    warnings: list[str] = field(default_factory=list)
    pre: dict[str, Any] = field(default_factory=dict)
    post: dict[str, Any] = field(default_factory=dict)
    #: result of the compatibility policy (None when no policy was applied)
    compatibility: dict[str, Any] | None = None

    def __bool__(self) -> bool:
        """True when at least one change was found (0.1.x semantics)."""
        return any(bool(d) for f in self.diffs.values() for d in f.values()) or any(
            bool(d) for f in self.command_diffs.values() for d in f.values()
        ) or any(bool(d) for d in self.config_diffs.values())

    @property
    def compared(self) -> int:
        """Number of feature/command pairs that were actually compared."""
        return sum(len(f) for f in self.diffs.values()) + sum(
            len(c) for c in self.command_diffs.values()) + len(self.config_diffs)

    @property
    def complete(self) -> bool:
        return not self.issues and self.compared > 0

    @property
    def status(self) -> ResultStatus:
        """``PASS`` only when everything was compared and nothing changed."""
        if any(i.scope == "device" and i.status.is_connection_failure for i in self.issues):
            return ResultStatus.ERROR
        if self.issues or self.compared == 0:
            return ResultStatus.PARTIAL
        return ResultStatus.CHANGE if self else ResultStatus.PASS

    @property
    def exit_code(self) -> ExitCode:
        return {
            ResultStatus.PASS: ExitCode.OK,
            ResultStatus.CHANGE: ExitCode.FAILED,
            ResultStatus.PARTIAL: ExitCode.INCOMPLETE,
            ResultStatus.ERROR: ExitCode.COLLECTION_FAILED,
        }[self.status]

    def __str__(self) -> str:
        lines: list[str] = []
        for dev in sorted(set(self.diffs) | set(self.command_diffs)):
            for name, d in {**self.diffs.get(dev, {}), **self.command_diffs.get(dev, {})}.items():
                status = f"{len(d)} change(s)" if d else "no changes"
                lines.append(f"=== {dev} / {name}: {status}")
                if d:
                    lines.extend("  " + str(c) for c in d)
        for dev, d in sorted(self.config_diffs.items()):
            lines.append(f"=== {dev} / running-config: "
                         + (f"{len(d)} line(s) changed" if d else "no changes"))
            lines.extend("  " + str(c) for c in d)
        if not lines:
            lines.append("(nothing was compared)")
        if self.issues:
            lines.append("")
            lines.append(f"!!! {len(self.issues)} item(s) could not be compared:")
            lines.extend(f"  ! {i}" for i in self.issues)
        for w in self.warnings:
            lines.append(f"warning: {w}")
        lines.append("")
        lines.append(f"Overall status: {self.status.value} "
                     f"({self.compared} compared, {len(self.issues)} issue(s))")
        return "\n".join(lines)

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "changed": bool(self),
            "complete": self.complete,
            "compared": self.compared,
            "issues": [i.to_dict() for i in self.issues],
            "warnings": list(self.warnings),
            "compatibility": self.compatibility,
            "pre": self.pre,
            "post": self.post,
            "features": {
                dev: {f: d.to_dict() for f, d in feats.items()} for dev, feats in self.diffs.items()
            },
            "commands": {
                dev: {c: d.to_dict() for c, d in cmds.items()}
                for dev, cmds in self.command_diffs.items()
            },
            "config": {dev: d.to_dict() for dev, d in self.config_diffs.items()},
        }


def text_diff(before: str, after: str, *, ignore: Iterable[str] = ()) -> DiffResult:
    """Line-by-line diff (difflib) of raw outputs.

    ``ignore``: fnmatch patterns of lines to ignore (e.g. ``"*uptime*"``).
    """
    import difflib
    from fnmatch import fnmatchcase

    pats = tuple(ignore)

    def keep(lines: list[str]) -> list[str]:
        return [ln for ln in lines if not any(fnmatchcase(ln, p) for p in pats)]

    a = keep([ln.rstrip() for ln in before.splitlines()])
    b = keep([ln.rstrip() for ln in after.splitlines()])
    result = DiffResult()
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag in ("delete", "replace"):
            for i in range(i1, i2):
                result.changes.append(Change("removed", (f"line {i + 1}",), before=a[i]))
        if tag in ("insert", "replace"):
            for j in range(j1, j2):
                result.changes.append(Change("added", (f"line {j + 1}",), after=b[j]))
    return result


def _side_issues(dev: str, scope: Scope, name: str, pre: ItemCapture | None,
                 post: ItemCapture | None) -> list[ComparisonIssue]:
    """Issues for one item, merged into a single ``both`` issue when they match."""
    found: list[tuple[Side, CaptureStatus, str]] = []
    for side, item in (("pre", pre), ("post", post)):
        if item is None:
            found.append((side, CaptureStatus.MISSING_DATA, "not captured"))  # type: ignore[arg-type]
        elif not item.ok:
            found.append((side, item.status, item.error or ""))  # type: ignore[arg-type]
    if len(found) == 2 and found[0][1] == found[1][1]:
        return [ComparisonIssue(dev, scope, name, "both", found[0][1], found[1][2] or found[0][2])]
    return [ComparisonIssue(dev, scope, name, s, st, m) for s, st, m in found]


def compare(
    before: Snapshot | str | Path,
    after: Snapshot | str | Path,
    *,
    exclude: Iterable[str] = (),
    ignore_lines: Iterable[str] = (),
    verify: bool = True,
    strict_integrity: bool = False,
    policy: str | None = None,
    force: bool = False,
    force_reason: str | None = None,
) -> ComparisonReport:
    """Compare two snapshots (objects or directories).

    ``exclude`` applies to features; ``ignore_lines`` to raw commands.
    ``verify`` checks the checksums of snapshots loaded from disk.

    Only items captured successfully on both sides are diffed. Devices or items
    that failed, are partial, or exist on one side only are reported in
    :attr:`ComparisonReport.issues` and keep the result away from ``PASS``.

    ``policy`` (``"activity"``, ``"golden"`` or ``"drift"``) applies the
    compatibility checks of :mod:`netfish.assurance.compat` and raises
    :class:`~netfish.assurance.compat.SnapshotCompatibilityError` for pairs it
    blocks, unless ``force`` (recorded with ``force_reason``). Without a
    policy the same checks only produce warnings (0.2 behaviour). Comparing a
    snapshot with itself is never a ``PASS``.
    """
    from .assurance.compat import check_compatibility

    b = before if isinstance(before, Snapshot) else Snapshot.load(
        before, verify=verify, strict_integrity=strict_integrity)
    a = after if isinstance(after, Snapshot) else Snapshot.load(
        after, verify=verify, strict_integrity=strict_integrity)
    extra = list(exclude)
    report = ComparisonReport(pre=b.metadata(), post=a.metadata())
    if policy is not None:
        compat = check_compatibility(b, a, policy=policy,  # type: ignore[arg-type]
                                     force=force, force_reason=force_reason)
        compat.raise_if_blocked()
        report.compatibility = compat.to_dict()
        report.warnings.extend(compat.warnings())
    else:
        report.warnings.extend(compatibility_warnings(b.metadata(), a.metadata()))
    if b.snapshot_id and b.snapshot_id == a.snapshot_id:
        report.issues.append(ComparisonIssue(
            "*", "snapshot", "*", "both", CaptureStatus.MISSING_DATA,
            "PRE and POST are the same snapshot: nothing was really compared"))
    for label, snap in (("PRE", b), ("POST", a)):
        if snap.integrity is not None:
            report.warnings.extend(f"{label}: {w}" for w in snap.integrity.warnings)

    rb, ra = b.records(), a.records()
    for dev in sorted(set(b.devices) | set(a.devices)):
        pb, pa = rb.get(dev), ra.get(dev)
        if pb is None or pa is None:
            side: Side = "both" if pb is None and pa is None else ("pre" if pb is None else "post")
            report.issues.append(ComparisonIssue(
                dev, "device", dev, side, CaptureStatus.MISSING_DATA,
                "device not present in the snapshot"))
            present = pb if pb is not None else pa
            if present is not None and not present.connected:
                report.issues.append(ComparisonIssue(
                    dev, "device", dev, "pre" if present is pb else "post",
                    present.connect_status, present.error or ""))
            continue
        if not pb.connected or not pa.connected:
            report.issues.extend(_side_issues(
                dev, "device", dev,
                ItemCapture(pb.connect_status, pb.error),
                ItemCapture(pa.connect_status, pa.error)))
            continue
        for feat in sorted(set(pb.features) | set(pa.features)):
            ib, ia = pb.features.get(feat), pa.features.get(feat)
            if ib is not None and ia is not None and ib.ok and ia.ok:
                ex = [*b.excludes.get(feat, []), *a.excludes.get(feat, []), *extra]
                report.diffs.setdefault(dev, {})[feat] = diff(
                    b.features.get(dev, {}).get(feat, {}),
                    a.features.get(dev, {}).get(feat, {}), exclude=list(dict.fromkeys(ex)))
            else:
                report.issues.extend(_side_issues(dev, "feature", feat, ib, ia))
        if pb.backup is not None or pa.backup is not None:
            if pb.backup is not None and pa.backup is not None and pb.backup.ok \
                    and pa.backup.ok:
                report.config_diffs[dev] = text_diff(
                    b.backups.get(dev, ""), a.backups.get(dev, ""), ignore=CONFIG_VOLATILE)
            else:
                report.issues.extend(_side_issues(dev, "backup", "running-config",
                                                  pb.backup, pa.backup))
        evidence = set(b.evidence_only) | set(a.evidence_only)
        for cmd in sorted(set(pb.commands) | set(pa.commands)):
            if cmd in evidence:
                continue  # saved as evidence, never diffed
            ib, ia = pb.commands.get(cmd), pa.commands.get(cmd)
            if ib is not None and ia is not None and ib.ok and ia.ok:
                report.command_diffs.setdefault(dev, {})[cmd] = text_diff(
                    b.commands.get(dev, {}).get(cmd, ""),
                    a.commands.get(dev, {}).get(cmd, ""), ignore=ignore_lines)
            else:
                report.issues.extend(_side_issues(dev, "command", cmd, ib, ia))
    if report.compared == 0 and not report.issues:
        report.issues.append(ComparisonIssue(
            "*", "snapshot", "*", "both", CaptureStatus.MISSING_DATA,
            "the snapshots contain no data to compare"))
    return report

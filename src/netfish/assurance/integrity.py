"""Snapshot integrity: manifest checksums and pre-comparison checks.

A schema v2 snapshot lists every data file with its SHA-256 in
``manifest.json``. :func:`verify_files` recomputes them before a snapshot is
used, and :func:`compatibility_warnings` points out PRE/POST pairs that should
not be compared silently (different change IDs, profiles, schema versions...).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .storage import MANIFEST, ensure_within, sha256_file

SCHEMA_VERSION = 2


@dataclass
class IntegrityReport:
    """Result of checking a snapshot on disk."""

    schema_version: int = SCHEMA_VERSION
    #: True when checksums were available and all matched
    verified: bool = False
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "verified": self.verified,
            "ok": self.ok,
            "errors": list(self.errors),
            "warnings": list(self.warnings),
        }


def compute_checksums(root: Path) -> dict[str, str]:
    """SHA-256 of every file under ``root`` except the manifest (POSIX relative paths)."""
    out: dict[str, str] = {}
    for p in sorted(root.rglob("*")):
        if p.is_file() and p.name != MANIFEST:
            out[p.relative_to(root).as_posix()] = sha256_file(p)
    return out


def verify_files(root: Path, manifest: dict[str, Any]) -> IntegrityReport:
    """Check the files listed in a manifest against the directory content."""
    version = int(manifest.get("schema_version", 1))
    report = IntegrityReport(schema_version=version)
    if version < 2:
        report.warnings.append(
            "schema v1 snapshot (netfish 0.1.x): no checksums, integrity cannot be verified"
        )
        return report
    if version > SCHEMA_VERSION:
        report.errors.append(
            f"snapshot schema v{version} is newer than this netfish supports "
            f"(v{SCHEMA_VERSION}); upgrade netfish"
        )
        return report
    files = manifest.get("files")
    if not isinstance(files, dict):
        report.errors.append("manifest has no 'files' checksum table")
        return report
    for rel, expected in sorted(files.items()):
        try:
            path = ensure_within(root, root / rel)
        except Exception as exc:
            report.errors.append(str(exc))
            continue
        if not path.is_file():
            report.errors.append(f"missing file: {rel}")
        elif sha256_file(path) != expected:
            report.errors.append(f"checksum mismatch: {rel}")
    listed = set(files)
    extra = [rel for rel in compute_checksums(root) if rel not in listed]
    if extra:
        report.warnings.append(
            f"{len(extra)} file(s) not listed in the manifest were ignored: "
            + ", ".join(extra[:5]) + (" ..." if len(extra) > 5 else "")
        )
    report.verified = not report.errors
    return report


def compatibility_warnings(pre: dict[str, Any], post: dict[str, Any]) -> list[str]:
    """Differences between two snapshot metadata dicts that deserve a warning."""
    out: list[str] = []
    for key, label in (("change_id", "change IDs"), ("profile", "profiles")):
        a, b = pre.get(key), post.get(key)
        if a and b and a != b:
            out.append(f"PRE and POST have different {label}: {a!r} vs {b!r}")
    if pre.get("schema_version") != post.get("schema_version"):
        out.append(
            f"PRE and POST use different snapshot schemas: "
            f"v{pre.get('schema_version')} vs v{post.get('schema_version')}"
        )
    if pre.get("snapshot_id") and pre.get("snapshot_id") == post.get("snapshot_id"):
        out.append("PRE and POST are the same snapshot")
    return out

"""Snapshot integrity: manifest checksums, manifest schema and optional HMAC signature.

A schema v2 snapshot lists every data file with its SHA-256 in
``manifest.json``. :func:`verify_files` recomputes them before a snapshot is
used and checks the manifest itself:

* required metadata is present and well-formed (UUID, schema, timestamps...);
* every file referenced by the layout exists **and** is covered by the
  checksum table;
* every successfully captured feature has its data file;
* files on disk that the manifest does not list are reported (an error with
  ``strict``, a warning otherwise).

SHA-256 checksums detect corruption and accidental edits. They do **not**
prove authenticity: whoever can edit a data file can also rewrite the
manifest. For audits, set ``NETFISH_SNAPSHOT_KEY``: snapshots are then signed
with HMAC-SHA256 over the whole manifest and the signature is verified on load.

:func:`compatibility_warnings` is kept for 0.2 callers; see
:mod:`netfish.assurance.compat` for the PRE/POST compatibility policy.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .storage import MANIFEST, ensure_within, sha256_file

SCHEMA_VERSION = 2
#: environment variable holding the HMAC key used to sign and verify manifests
KEY_ENV = "NETFISH_SNAPSHOT_KEY"
SIGNATURE_ALG = "HMAC-SHA256"
#: metadata every schema v2 manifest must carry
REQUIRED_KEYS: tuple[tuple[str, type | tuple[type, ...]], ...] = (
    ("schema_version", int), ("snapshot_id", str), ("taken_at", str),
    ("netfish_version", str), ("captures", dict), ("layout", dict), ("files", dict),
)


@dataclass
class IntegrityReport:
    """Result of checking a snapshot on disk."""

    schema_version: int = SCHEMA_VERSION
    #: True when checksums were available and all matched
    verified: bool = False
    #: True when an HMAC signature was present and verified
    signed: bool = False
    strict: bool = False
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "verified": self.verified,
            "signed": self.signed,
            "strict": self.strict,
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


def signing_key() -> bytes | None:
    """The HMAC key from ``$NETFISH_SNAPSHOT_KEY`` (None when unset)."""
    value = os.environ.get(KEY_ENV)
    return value.encode("utf-8") if value else None


def _canonical(manifest: dict[str, Any]) -> bytes:
    body = {k: v for k, v in manifest.items() if k != "signature"}
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      default=str).encode("utf-8")


def sign_manifest(manifest: dict[str, Any], key: bytes) -> dict[str, str]:
    """HMAC-SHA256 signature block for ``manifest`` (its ``signature`` key ignored)."""
    digest = hmac.new(key, _canonical(manifest), hashlib.sha256).hexdigest()
    return {"alg": SIGNATURE_ALG, "value": digest}


def _check_signature(manifest: dict[str, Any], report: IntegrityReport, *, strict: bool,
                     key: bytes | None) -> None:
    sig = manifest.get("signature")
    if sig is None:
        if key is not None and strict:
            report.errors.append(f"manifest is not signed but {KEY_ENV} is set "
                                 "(strict integrity)")
        return
    if not isinstance(sig, dict) or sig.get("alg") != SIGNATURE_ALG or not isinstance(
            sig.get("value"), str):
        report.errors.append("manifest signature block is malformed")
        return
    if key is None:
        report.warnings.append(f"manifest is signed but {KEY_ENV} is not set: "
                               "signature not verified")
        return
    expected = sign_manifest(manifest, key)["value"]
    if not hmac.compare_digest(expected, sig["value"]):
        report.errors.append("manifest signature does not match (modified manifest or "
                             "wrong key)")
    else:
        report.signed = True


def _check_schema(manifest: dict[str, Any], report: IntegrityReport) -> bool:
    """Required metadata; False when the manifest is too broken to go on."""
    ok = True
    for key, typ in REQUIRED_KEYS:
        if key not in manifest:
            report.errors.append("manifest has no 'files' checksum table" if key == "files"
                                 else f"manifest is missing required key {key!r}")
            ok = False
        elif not isinstance(manifest[key], typ) or isinstance(manifest[key], bool):
            report.errors.append(f"manifest key {key!r} has the wrong type")
            ok = False
    sid = manifest.get("snapshot_id")
    if isinstance(sid, str):
        try:
            uuid.UUID(sid)
        except ValueError:
            report.errors.append(f"snapshot_id {sid!r} is not a UUID")
    taken = manifest.get("taken_at")
    if isinstance(taken, str):
        try:
            datetime.fromisoformat(taken.replace("Z", "+00:00"))
        except ValueError:
            report.errors.append(f"taken_at {taken!r} is not an ISO-8601 timestamp")
    return ok


def _layout_files(root: Path, layout: dict[str, Any], report: IntegrityReport
                  ) -> dict[str, str]:
    """relative path -> what references it, for every file named in the layout."""
    out: dict[str, str] = {}
    for dev, lay in layout.items():
        if not isinstance(lay, dict) or not isinstance(lay.get("dir"), str):
            report.errors.append(f"layout of device {dev!r} is malformed")
            continue
        base = lay["dir"]
        for kind, sub in (("features", ""), ("commands", "commands/"), ("raw", "raw/"),
                          ("parsed", "parsed/")):
            entries = lay.get(kind, {})
            if not isinstance(entries, dict):
                report.errors.append(f"layout of device {dev!r}: {kind!r} is malformed")
                continue
            for name, fname in entries.items():
                out[f"{base}/{sub}{fname}"] = f"{dev} {kind[:-1]} {name!r}"
        if lay.get("backup"):
            out[f"{base}/{lay['backup']}"] = f"{dev} backup"
    safe: dict[str, str] = {}
    for rel, origin in out.items():
        try:
            path = ensure_within(root, root / rel)
        except Exception as exc:
            report.errors.append(str(exc))
            continue
        safe[path.relative_to(root.resolve()).as_posix()] = origin
    return safe


def verify_files(root: Path, manifest: dict[str, Any], *, strict: bool = False,
                 key: bytes | None = None) -> IntegrityReport:
    """Check a manifest and the files it lists against the directory content.

    ``strict`` turns unlisted files and an unsigned manifest (when a key is
    configured) into errors. ``key`` defaults to ``$NETFISH_SNAPSHOT_KEY``.
    """
    key = key if key is not None else signing_key()
    version = int(manifest.get("schema_version", 1))
    report = IntegrityReport(schema_version=version, strict=strict)
    if version < 2:
        msg = "schema v1 snapshot (netfish 0.1.x): no checksums, integrity cannot be verified"
        (report.errors if strict else report.warnings).append(msg)
        return report
    if version > SCHEMA_VERSION:
        report.errors.append(
            f"snapshot schema v{version} is newer than this netfish supports "
            f"(v{SCHEMA_VERSION}); upgrade netfish"
        )
        return report
    schema_ok = _check_schema(manifest, report)
    files = manifest.get("files")
    if not isinstance(files, dict):
        return report
    _check_signature(manifest, report, strict=strict, key=key)
    layout = manifest.get("layout") if isinstance(manifest.get("layout"), dict) else {}
    captures = manifest.get("captures") if isinstance(manifest.get("captures"), dict) else {}
    assert isinstance(layout, dict) and isinstance(captures, dict)
    for rel, origin in sorted(_layout_files(root, layout, report).items()):
        if rel not in files:
            report.errors.append(f"{origin}: {rel} is not covered by the checksum table")
    for dev, cap in captures.items():
        if not isinstance(cap, dict):
            report.errors.append(f"capture record of {dev!r} is malformed")
            continue
        lay = layout.get(dev, {})
        feats = lay.get("features", {}) if isinstance(lay, dict) else {}
        for feat, item in (cap.get("features") or {}).items():
            if isinstance(item, dict) and item.get("status") in ("SUCCESS", "PARTIAL") \
                    and feat not in feats:
                report.errors.append(f"{dev}: feature {feat!r} was captured but its data "
                                     "file is not in the layout")
    for dev in layout if schema_ok else ():
        if dev not in captures:
            report.warnings.append(f"layout lists device {dev!r} with no capture record")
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
        text = (f"{len(extra)} file(s) not listed in the manifest: "
                + ", ".join(extra[:5]) + (" ..." if len(extra) > 5 else ""))
        if strict:
            report.errors.append(f"unexpected files (strict integrity): {text}")
        else:
            report.warnings.append(f"{text} (ignored)")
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

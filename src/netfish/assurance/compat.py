"""PRE/POST snapshot compatibility policy.

Before two snapshots are compared, :func:`check_compatibility` looks for pairs
that should not be compared, or not silently:

=============================  ===========  ===========  ===========
Check                          ``activity``  ``golden``   ``drift``
=============================  ===========  ===========  ===========
same snapshot UUID             BLOCK*       BLOCK*       BLOCK*
different change IDs           BLOCK        allowed      allowed
POST taken before PRE          BLOCK        warn         warn
different profiles             BLOCK        warn         warn
device platform changed        BLOCK        BLOCK        warn
device identity changed        BLOCK        warn         warn
different capture scope        warn         warn         warn
different schema versions      warn         warn         warn
different netfish versions     warn         warn         warn
=============================  ===========  ===========  ===========

``BLOCK*`` can never be forced: comparing a snapshot with itself always
"passes" and would be a false positive. Every other ``BLOCK`` can be overridden
with ``force=True`` (``--force``); the override and its reason are recorded,
and the problems stay listed as warnings in the comparison. ``--force`` never
touches integrity errors or missing data, which keep the result away from
``PASS`` on their own.

A device identity is its serial number (or chassis serial) from the
``platform`` feature or from discovery metadata. A legitimate software
upgrade changes the version, not the identity, so it is never blocked.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal

from ..exceptions import SnapshotError

if TYPE_CHECKING:
    from ..snapshot import Snapshot

Policy = Literal["activity", "golden", "drift"]
POLICIES: tuple[str, ...] = ("activity", "golden", "drift")
Severity = Literal["block", "warn"]


class SnapshotCompatibilityError(SnapshotError):
    """The PRE/POST pair is not comparable under the selected policy."""


@dataclass(frozen=True)
class CompatibilityProblem:
    code: str
    message: str
    severity: Severity
    forceable: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "severity": self.severity,
                "forceable": self.forceable}


@dataclass
class CompatibilityReport:
    policy: str = "activity"
    problems: list[CompatibilityProblem] = field(default_factory=list)
    forced: bool = False
    force_reason: str | None = None
    #: 0.3.1: device -> identity verification (see netfish.assurance.identity)
    identities: dict[str, Any] = field(default_factory=dict)

    @property
    def blocking(self) -> list[CompatibilityProblem]:
        return [p for p in self.problems if p.severity == "block"]

    @property
    def ok(self) -> bool:
        """True when the comparison may go ahead (no block, or every block forced)."""
        if any(not p.forceable for p in self.blocking):
            return False
        return not self.blocking or self.forced

    def warnings(self) -> list[str]:
        out = []
        for p in self.problems:
            prefix = "FORCED: " if p.severity == "block" and self.forced else ""
            out.append(f"{prefix}{p.message}")
        if self.forced and self.blocking:
            out.append(f"comparison forced with --force (reason: "
                       f"{self.force_reason or 'not given'})")
        return out

    def raise_if_blocked(self) -> None:
        if self.ok:
            return
        lines = [p.message + ("" if p.forceable else " (cannot be forced)")
                 for p in self.blocking]
        hint = "" if any(not p.forceable for p in self.blocking) else (
            "; use --force [--force-reason TEXT] to compare anyway")
        raise SnapshotCompatibilityError(
            f"snapshots are not comparable ({self.policy} policy): " + "; ".join(lines) + hint)

    def to_dict(self) -> dict[str, Any]:
        return {"policy": self.policy, "ok": self.ok, "forced": self.forced,
                "force_reason": self.force_reason,
                "problems": [p.to_dict() for p in self.problems],
                "identities": {d: c.to_dict() for d, c in self.identities.items()}}


_RULES: dict[str, dict[str, Severity | None]] = {
    #                      activity  golden   drift
    "different_change_id": {"activity": "block", "golden": None, "drift": None},
    "post_older":          {"activity": "block", "golden": "warn", "drift": "warn"},
    "different_profile":   {"activity": "block", "golden": "warn", "drift": "warn"},
    "platform_changed":    {"activity": "block", "golden": "block", "drift": "warn"},
    "identity_changed":    {"activity": "block", "golden": "warn", "drift": "warn"},
    "identity_change_accepted": {"activity": "warn", "golden": "warn", "drift": "warn"},
    "identity_attribute_changed": {"activity": "warn", "golden": "warn", "drift": "warn"},
    "different_scope":     {"activity": "warn", "golden": "warn", "drift": "warn"},
    "different_schema":    {"activity": "warn", "golden": "warn", "drift": "warn"},
    "different_version":   {"activity": "warn", "golden": "warn", "drift": "warn"},
}


_MISMATCH = frozenset({"stack_member_changed", "hardware_replaced", "model_changed",
                       "platform_changed", "vendor_changed", "other_device"})


def _when(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def device_identity(snap: Snapshot, device: str) -> str | None:
    """Stable identity of ``device`` in ``snap`` (serial number), or None if unknown."""
    ident = (snap.identities or {}).get(device) or {}
    serial = ident.get("serial_number") if isinstance(ident, dict) else None
    if not serial:
        plat = snap.features.get(device, {}).get("platform") or {}
        serial = plat.get("serial") if isinstance(plat, dict) else None
    return str(serial).strip().upper() if serial else None


def check_compatibility(pre: Snapshot, post: Snapshot, *, policy: Policy = "activity",
                        force: bool = False, force_reason: str | None = None,
                        identity_policy: Any = None) -> CompatibilityReport:
    """Problems that make ``pre`` and ``post`` unsuitable for comparison."""
    if policy not in POLICIES:
        raise ValueError(f"unknown compatibility policy {policy!r}; use {', '.join(POLICIES)}")
    report = CompatibilityReport(policy=policy, forced=force, force_reason=force_reason)

    def add(code: str, message: str) -> None:
        sev = _RULES[code][policy]
        if sev is not None:
            report.problems.append(CompatibilityProblem(code, message, sev))

    if pre.snapshot_id and pre.snapshot_id == post.snapshot_id:
        report.problems.append(CompatibilityProblem(
            "same_snapshot", f"PRE and POST are the same snapshot ({pre.snapshot_id})",
            "block", forceable=False))
    if pre.change_id and post.change_id and pre.change_id != post.change_id:
        add("different_change_id",
            f"PRE and POST have different change IDs: {pre.change_id!r} vs {post.change_id!r}")
    t_pre, t_post = _when(pre.taken_at), _when(post.taken_at)
    if t_pre and t_post and t_post.tzinfo and t_pre.tzinfo and t_post < t_pre:
        add("post_older", f"POST was taken before PRE ({post.taken_at} < {pre.taken_at})")
    if pre.profile and post.profile and pre.profile != post.profile:
        add("different_profile",
            f"PRE and POST have different profiles: {pre.profile!r} vs {post.profile!r}")
    if pre.schema_version != post.schema_version:
        add("different_schema", f"PRE and POST use different snapshot schemas: "
                                f"v{pre.schema_version} vs v{post.schema_version}")
    if pre.netfish_version and post.netfish_version and \
            pre.netfish_version != post.netfish_version:
        add("different_version", f"PRE and POST were taken with different netfish versions "
                                 f"({pre.netfish_version} vs {post.netfish_version}); parser "
                                 "output may differ, consider 'netfish reparse'")
    if pre.expected_features and post.expected_features and \
            set(pre.expected_features) != set(post.expected_features):
        add("different_scope", "PRE and POST collected different features: "
                               f"{sorted(pre.expected_features)} vs "
                               f"{sorted(post.expected_features)}")
    if pre.expected_commands and post.expected_commands and \
            set(pre.expected_commands) != set(post.expected_commands):
        add("different_scope", "PRE and POST collected different command sets")
    rb, ra = pre.records(), post.records()
    for dev in sorted(set(rb) & set(ra)):
        if rb[dev].os and ra[dev].os and rb[dev].os != ra[dev].os:
            add("platform_changed",
                f"{dev}: platform changed from {rb[dev].os!r} to {ra[dev].os!r}")
    from .identity import verify_snapshots

    report.identities = verify_snapshots(pre, post, policy=identity_policy,
                                         devices=sorted(set(rb) & set(ra)))
    for dev, check in report.identities.items():
        mism = [f for f in check.findings if f.code in _MISMATCH]
        if check.blocking:
            add("identity_changed", f"{dev}: device identity MISMATCH - "
                + "; ".join(f.message for f in mism) + " (hardware replaced or wrong device;"
                " declare expected hardware changes in the assurance policy)")
        elif mism:
            add("identity_change_accepted", f"{dev}: identity changed as allowed by the "
                "policy (not verified): " + "; ".join(f.message for f in mism))
        for f in check.findings:
            if f.code in ("hostname_changed", "management_ip_changed"):
                add("identity_attribute_changed", f"{dev}: {f.message}")
    return report


__all__ = [
    "POLICIES",
    "CompatibilityProblem",
    "CompatibilityReport",
    "SnapshotCompatibilityError",
    "check_compatibility",
    "device_identity",
]

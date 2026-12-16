"""Device identity verification: do PRE and POST describe the same device?

An identity is built from what each snapshot recorded about a device, in order
of strength:

* **anchors** - chassis serial number and the serial numbers of every stack
  member (``show version`` / ``show inventory`` / discovery). Only anchors can
  *verify* an identity.
* **attributes** - vendor, platform, hardware model, hostname, management IP.
  They can contradict an identity (MISMATCH) or support it
  (PARTIALLY_VERIFIED), never verify it on their own: two switches of the same
  model with the same hostname are not the same switch.

States:

=====================  ==================================================================
VERIFIED               an anchor matches (chassis serial, or the same set of stack serials)
PARTIALLY_VERIFIED     no anchor on one side; the attributes that exist match
MISMATCH               an anchor or a hard attribute (vendor, platform, model) differs
UNVERIFIED             nothing comparable was recorded
=====================  ==================================================================

Hostname and management IP changes are reported as findings; they do not make
a verified identity fail (the serial still proves it is the same hardware).

Expected hardware work (an RMA, a new stack member) is declared with an
:class:`IdentityPolicy`. A change accepted by the policy keeps the status
``MISMATCH`` and sets ``accepted_by_policy``: the change is allowed, but the
identity is *not* reported as verified.
"""

from __future__ import annotations

import fnmatch
import hashlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..snapshot import Snapshot


class IdentityStatus(str, Enum):
    VERIFIED = "VERIFIED"
    PARTIALLY_VERIFIED = "PARTIALLY_VERIFIED"
    MISMATCH = "MISMATCH"
    UNVERIFIED = "UNVERIFIED"

    def __str__(self) -> str:
        return self.value


#: finding codes; the ones in MISMATCH_CODES make the identity a MISMATCH
FINDING_CODES = (
    "hostname_changed", "management_ip_changed", "active_member_changed",
    "stack_member_changed", "hardware_replaced", "model_changed", "platform_changed",
    "vendor_changed", "other_device",
)
MISMATCH_CODES = frozenset({"stack_member_changed", "hardware_replaced", "model_changed",
                            "platform_changed", "vendor_changed", "other_device"})


@dataclass
class DeviceIdentityRecord:
    """Identity of one device in one snapshot (values the device reported)."""

    device: str
    management_ip: str | None = None
    hostname: str | None = None
    vendor: str | None = None
    platform: str | None = None
    model: str | None = None
    serial: str | None = None
    #: stack member number -> serial (Catalyst StackWise, VSS...); empty when unknown
    stack_serials: dict[str, str] = field(default_factory=dict)
    #: field -> where the value came from
    sources: dict[str, str] = field(default_factory=dict)

    @property
    def anchors(self) -> set[str]:
        out = set(self.stack_serials.values())
        if self.serial:
            out.add(self.serial)
        return out

    @property
    def fingerprint(self) -> str | None:
        """Stable hash of the hardware identity (vendor, model and serials)."""
        if not self.anchors:
            return None
        text = "|".join([self.vendor or "", (self.model or "").upper(),
                         *sorted(self.anchors)])
        return "sha256:" + hashlib.sha256(text.encode()).hexdigest()[:32]

    def set(self, name: str, value: Any, source: str) -> None:
        if value in (None, "") or getattr(self, name):
            return
        value = str(value).strip()
        if name in ("serial", "model"):
            value = value.upper()
        setattr(self, name, value)
        self.sources[name] = source

    def to_dict(self) -> dict[str, Any]:
        return {"device": self.device, "management_ip": self.management_ip,
                "hostname": self.hostname, "vendor": self.vendor, "platform": self.platform,
                "model": self.model, "serial": self.serial,
                "stack_serials": dict(self.stack_serials), "fingerprint": self.fingerprint,
                "sources": dict(self.sources)}


@dataclass
class IdentityFinding:
    code: str
    message: str
    pre: Any = None
    post: Any = None
    accepted: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "pre": self.pre,
                "post": self.post, "accepted": self.accepted}


@dataclass
class IdentityCheck:
    device: str
    status: IdentityStatus
    pre: DeviceIdentityRecord
    post: DeviceIdentityRecord
    matched: list[str] = field(default_factory=list)
    findings: list[IdentityFinding] = field(default_factory=list)
    #: every MISMATCH finding is allowed by the identity policy
    accepted_by_policy: bool = False

    @property
    def blocking(self) -> bool:
        """A mismatch nobody declared: PRE and POST must not be compared silently."""
        return self.status is IdentityStatus.MISMATCH and not self.accepted_by_policy

    def to_dict(self) -> dict[str, Any]:
        return {"device": self.device, "status": self.status.value,
                "accepted_by_policy": self.accepted_by_policy, "matched": list(self.matched),
                "findings": [f.to_dict() for f in self.findings],
                "pre": self.pre.to_dict(), "post": self.post.to_dict()}


@dataclass
class IdentityPolicy:
    """Identity changes the activity is expected to make.

    ``allow`` maps a finding code to device names / fnmatch patterns, e.g.
    ``{"hardware_replaced": ["ACC-SW1"], "stack_member_changed": ["ACC-*"]}``.
    YAML (``identity:`` section of an assurance policy)::

        identity:
          allow:
            hardware_replaced: [ACC-SW1]      # RMA of the chassis
            stack_member_changed: ["*"]       # members added/removed during the window
    """

    allow: dict[str, list[str]] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> IdentityPolicy:
        allow: dict[str, list[str]] = {}
        for code, devices in ((data or {}).get("allow") or {}).items():
            if code not in FINDING_CODES:
                raise ValueError(f"identity policy: unknown change {code!r} "
                                 f"(use {', '.join(FINDING_CODES)})")
            allow[code] = [devices] if isinstance(devices, str) else [str(d) for d in devices]
        return cls(allow)

    def allows(self, code: str, device: str) -> bool:
        return any(fnmatch.fnmatchcase(device, pat) for pat in self.allow.get(code, ()))

    def to_dict(self) -> dict[str, Any]:
        return {"allow": {k: list(v) for k, v in self.allow.items()}}


# --------------------------------------------------------------------------- #
# Building identities from a snapshot
# --------------------------------------------------------------------------- #
def _parse(platform: str | None, command: str, text: str) -> dict[str, Any]:
    from ..engine import get_engine

    try:
        return get_engine().parse(platform or "iosxe", command, text)
    except Exception:
        return {}


def _stack_from_version(data: Mapping[str, Any]) -> dict[str, str]:
    members = ((data.get("version") or {}).get("switch_num") or {})
    return {str(n): str(m["system_sn"]).upper() for n, m in members.items()
            if isinstance(m, Mapping) and m.get("system_sn")}


def _stack_from_inventory(items: Mapping[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for name, item in items.items():
        parts = str(name).split()
        if len(parts) == 2 and parts[0].lower() == "switch" and parts[1].isdigit() and \
                isinstance(item, Mapping) and item.get("serial"):
            out[parts[1]] = str(item["serial"]).upper()
    return out


def identity_of(snap: Snapshot, device: str) -> DeviceIdentityRecord:
    """Identity of ``device`` from discovery metadata, models, parsed and RAW evidence."""
    rec = DeviceIdentityRecord(device)
    ident = (snap.identities or {}).get(device) or {}
    if isinstance(ident, Mapping):
        for src, dst in (("serial_number", "serial"), ("hostname", "hostname"),
                         ("model", "model"), ("vendor", "vendor"), ("platform", "platform"),
                         ("management_ip", "management_ip")):
            rec.set(dst, ident.get(src), "discovery")
        stack = ident.get("stack_serials")
        if isinstance(stack, Mapping):
            rec.stack_serials.update({str(k): str(v).upper() for k, v in stack.items() if v})
    records = snap.records()
    if device in records:
        r = records[device]
        rec.set("platform", r.os, "snapshot")
        rec.set("management_ip", getattr(r, "host", None), "snapshot")
    feats = snap.features.get(device, {})
    plat_any = feats.get("platform")
    plat: Mapping[str, Any] = plat_any if isinstance(plat_any, Mapping) else {}
    rec.set("serial", plat.get("serial"), "platform model")
    rec.set("model", plat.get("chassis") or plat.get("model"), "platform model")
    rec.set("hostname", plat.get("hostname"), "platform model")
    # stack serials: parsed show version (0.3.1), else the RAW evidence, else inventory
    version = (snap.parsed.get(device) or {}).get("show version")
    if not isinstance(version, Mapping):
        raw = (snap.raw.get(device) or {}).get("show version")
        version = _parse(rec.platform, "show version", raw) if raw else {}
    if not rec.stack_serials and version:
        rec.stack_serials.update(_stack_from_version(version))
        if rec.stack_serials:
            rec.sources["stack_serials"] = "show version"
    inv = feats.get("inventory") if isinstance(feats.get("inventory"), Mapping) else None
    if not rec.stack_serials and inv:
        rec.stack_serials.update(_stack_from_inventory(inv))
        if rec.stack_serials:
            rec.sources["stack_serials"] = "inventory model"
    if version:
        v = version.get("version") or {}
        rec.set("serial", v.get("chassis_sn"), "show version")
        rec.set("hostname", v.get("hostname"), "show version")
        rec.set("model", v.get("chassis"), "show version")
    if rec.platform and not rec.vendor:
        from ..discovery.platforms import PLATFORMS

        info = PLATFORMS.get(rec.platform)
        if info is not None:
            rec.set("vendor", info.vendor, "platform registry")
    return rec


# --------------------------------------------------------------------------- #
# Verification
# --------------------------------------------------------------------------- #
def verify_identity(pre: DeviceIdentityRecord, post: DeviceIdentityRecord, *,
                    policy: IdentityPolicy | None = None) -> IdentityCheck:
    device = post.device or pre.device
    check = IdentityCheck(device, IdentityStatus.UNVERIFIED, pre, post)
    find = check.findings

    def add(code: str, message: str, a: Any = None, b: Any = None) -> None:
        find.append(IdentityFinding(code, message, a, b))

    def same(name: str) -> bool | None:
        a, b = getattr(pre, name), getattr(post, name)
        if not a or not b:
            return None
        return str(a).lower() == str(b).lower()

    anchor_ok: bool | None = None
    if pre.stack_serials and post.stack_serials:
        a, b = set(pre.stack_serials.values()), set(post.stack_serials.values())
        if a == b:
            anchor_ok = True
            check.matched.append("stack_serials")
        elif a & b:
            anchor_ok = True  # same stack, membership changed
            check.matched.append("stack_serials (partial)")
            add("stack_member_changed",
                f"stack members changed: removed {sorted(a - b) or '-'}, added "
                f"{sorted(b - a) or '-'}", sorted(a), sorted(b))
        else:
            anchor_ok = False
    if same("serial") is True:
        anchor_ok = True if anchor_ok is not False else anchor_ok
        check.matched.append("serial")
    elif same("serial") is False:
        if anchor_ok:
            # e.g. a stack switchover: "Processor board ID" is the active member's serial
            add("active_member_changed",
                f"chassis serial {pre.serial} -> {post.serial} within the same stack "
                "(switchover or member renumbering)", pre.serial, post.serial)
        else:
            anchor_ok = False
    if anchor_ok is False:
        replaced = pre.anchors and post.anchors and same("model") is not False and \
            same("platform") is not False
        if replaced:
            add("hardware_replaced",
                f"serial numbers changed ({', '.join(sorted(pre.anchors))} -> "
                f"{', '.join(sorted(post.anchors))}): hardware replaced or another device",
                sorted(pre.anchors), sorted(post.anchors))
        else:
            add("other_device", "serial numbers and hardware differ: the snapshots "
                                "describe different devices",
                sorted(pre.anchors), sorted(post.anchors))
    for name, code in (("vendor", "vendor_changed"), ("platform", "platform_changed"),
                       ("model", "model_changed")):
        s = same(name)
        if s is True:
            check.matched.append(name)
        elif s is False:
            add(code, f"{name} changed: {getattr(pre, name)} -> {getattr(post, name)}",
                getattr(pre, name), getattr(post, name))
    for name, code in (("hostname", "hostname_changed"),
                       ("management_ip", "management_ip_changed")):
        s = same(name)
        if s is True:
            check.matched.append(name)
        elif s is False:
            add(code, f"{name.replace('_', ' ')} changed: {getattr(pre, name)} -> "
                      f"{getattr(post, name)}", getattr(pre, name), getattr(post, name))

    mismatches = [f for f in find if f.code in MISMATCH_CODES]
    if policy is not None:
        for f in find:
            f.accepted = policy.allows(f.code, device)
    if mismatches:
        check.status = IdentityStatus.MISMATCH
        check.accepted_by_policy = all(f.accepted for f in mismatches)
    elif anchor_ok:
        check.status = IdentityStatus.VERIFIED
    elif any(m in check.matched for m in ("model", "platform", "vendor", "hostname")):
        check.status = IdentityStatus.PARTIALLY_VERIFIED
    else:
        check.status = IdentityStatus.UNVERIFIED
    return check


def verify_snapshots(pre: Snapshot, post: Snapshot, *, policy: IdentityPolicy | None = None,
                     devices: Iterable[str] | None = None) -> dict[str, IdentityCheck]:
    """:func:`verify_identity` for every device present in both snapshots."""
    names = devices if devices is not None else sorted(
        set(pre.records()) & set(post.records()))
    return {d: verify_identity(identity_of(pre, d), identity_of(post, d), policy=policy)
            for d in names}


__all__ = ["FINDING_CODES", "MISMATCH_CODES", "DeviceIdentityRecord", "IdentityCheck",
           "IdentityFinding", "IdentityPolicy", "IdentityStatus", "identity_of",
           "verify_identity", "verify_snapshots"]

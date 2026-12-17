"""Semantic Comparison Engine: PRE/POST network objects instead of text.

:func:`semantic_compare` walks every device and learned model present in two
snapshots and produces, per feature, findings with a
:class:`~netfish.semantic.status.SemanticStatus`:

* features with a rule in :mod:`netfish.semantic.rules` are judged object by
  object (interface went down = FAIL, root bridge moved = WARNING...);
* features without a rule fall back to the structural diff (honouring each
  feature's ``diff_exclude``): every changed object is a CHANGE;
* interface counters go through the :mod:`counter delta engine
  <netfish.semantic.counters>`;
* a feature missing or failed on one side is UNVERIFIED; a partial model can
  never produce PASS; absent on both sides is NOT_APPLICABLE.

The result is additive: the 0.3.0 :class:`~netfish.snapshot.ComparisonReport`
status keeps its meaning; the semantic result is reported next to it as
``assurance_status``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any

from .counters import CounterDelta, counter_deltas
from .policy import AssurancePolicy
from .rules import RULES, Context, Finding, reload_detected
from .status import SemanticStatus, worst
from .uptime import uptime_seconds

if TYPE_CHECKING:
    from ..snapshot import ComparisonReport, Snapshot

PASS, CHANGE, WARNING, FAIL, UNVERIFIED, NA = (
    SemanticStatus.PASS, SemanticStatus.CHANGE, SemanticStatus.WARNING, SemanticStatus.FAIL,
    SemanticStatus.UNVERIFIED, SemanticStatus.NOT_APPLICABLE)

#: features judged by the counter delta engine instead of rules / diffs
COUNTER_FEATURES = ("interface_counters",)
#: parsed raw commands whose counters are also evaluated (when collected)
COUNTER_COMMANDS = ("show interfaces counters errors",)


@dataclass
class FeatureResult:
    device: str
    feature: str
    status: SemanticStatus
    findings: list[Finding] = field(default_factory=list)
    #: how it was judged: rules, diff, counters, identity, missing
    method: str = "rules"
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"device": self.device, "feature": self.feature, "status": self.status.value,
                "method": self.method, "note": self.note,
                "findings": [f.to_dict() for f in self.findings]}


@dataclass
class DeviceResult:
    device: str
    status: SemanticStatus = NA
    features: dict[str, FeatureResult] = field(default_factory=dict)
    counters: list[CounterDelta] = field(default_factory=list)
    identity: dict[str, Any] | None = None
    elapsed: float | None = None
    reloaded: bool | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"device": self.device, "status": self.status.value,
                "elapsed": None if self.elapsed is None else round(self.elapsed, 3),
                "reloaded": self.reloaded, "identity": self.identity,
                "features": {k: v.to_dict() for k, v in self.features.items()},
                "counters": [c.to_dict() for c in self.counters
                             if c.result not in ("INFO", "PASS")],
                "counters_evaluated": sum(1 for c in self.counters if c.result != "INFO"),
                "counters_total": len(self.counters)}


@dataclass
class SemanticReport:
    devices: dict[str, DeviceResult] = field(default_factory=dict)
    policy: AssurancePolicy = field(default_factory=AssurancePolicy)

    @property
    def status(self) -> SemanticStatus:
        return worst((d.status for d in self.devices.values()), NA)

    def findings(self, *, min_status: SemanticStatus = CHANGE) -> list[Finding]:
        return [f for d in self.devices.values() for r in d.features.values()
                for f in r.findings if f.status.rank >= min_status.rank]

    def counts(self) -> dict[str, int]:
        out: dict[str, int] = {s.value: 0 for s in SemanticStatus}
        for d in self.devices.values():
            for r in d.features.values():
                out[r.status.value] += 1
        return out

    def to_dict(self) -> dict[str, Any]:
        return {"status": self.status.value, "counts": self.counts(),
                "policy": self.policy.to_dict(),
                "devices": {k: v.to_dict() for k, v in self.devices.items()}}

    def lines(self) -> list[str]:
        """Human summary (worst first) for the console."""
        out = []
        for dev, d in sorted(self.devices.items()):
            out.append(f"--- {dev}: {d.status.value}" + (
                f" (identity {d.identity.get('status')})" if d.identity else ""))
            for f in sorted(self.findings_of(dev), key=lambda f: -f.status.rank):
                out.append(f"  {f.status.value:<10} {f.feature}: {f.message}")
        return out

    def findings_of(self, device: str) -> list[Finding]:
        d = self.devices.get(device)
        if d is None:
            return []
        return [f for r in d.features.values() for f in r.findings
                if f.status not in (PASS, NA)]


def _when(text: Any) -> datetime | None:
    if not isinstance(text, str) or not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def _collected_at(snap: Snapshot, device: str, feature: str) -> datetime | None:
    meta = (snap.models.get(device) or {}).get(feature) or {}
    for ev in meta.get("evidence") or ():
        t = _when(ev.get("started_at"))
        if t is not None:
            return t
    return _when(meta.get("collected_at")) or _when(snap.taken_at)


def _elapsed(pre: Snapshot, post: Snapshot, device: str, feature: str) -> float | None:
    a, b = _collected_at(pre, device, feature), _collected_at(post, device, feature)
    if a is None or b is None or a.tzinfo is None or b.tzinfo is None:
        return None
    return (b - a).total_seconds()


def _item_ok(snap: Snapshot, device: str, feature: str) -> tuple[bool, str]:
    rec = snap.records().get(device)
    item = rec.features.get(feature) if rec is not None else None
    if feature not in snap.features.get(device, {}):
        if item is not None and not item.ok:
            return False, f"{item.status.value}: {item.error or ''}".strip()
        return False, "not collected"
    if item is not None and not item.ok:
        return False, f"{item.status.value}: {item.error or ''}".strip()
    return True, ""


def _partial(snap: Snapshot, device: str, feature: str) -> bool:
    meta = (snap.models.get(device) or {}).get(feature) or {}
    return meta.get("completeness") in ("PARTIAL", "FAILED")


def _identity_result(device: str, check: Mapping[str, Any] | None) -> FeatureResult | None:
    if not check:
        return None
    st = check.get("status")
    findings = [Finding("identity", device, CHANGE if f.get("accepted") else (
        FAIL if f["code"] in _MISMATCH else WARNING), f["message"], attribute=f["code"],
        pre=f.get("pre"), post=f.get("post"), rule="identity") for f in
        check.get("findings") or ()]
    if st == "VERIFIED":
        status, note = PASS, "identity verified (serial numbers)"
    elif st == "PARTIALLY_VERIFIED":
        status, note = PASS, ("identity partially verified (no serial number on one side; "
                              "attributes match)")
    elif st == "MISMATCH":
        status = CHANGE if check.get("accepted_by_policy") else FAIL
        note = ("identity changed as allowed by the policy (not verified)"
                if check.get("accepted_by_policy") else "identity MISMATCH")
    else:
        status, note = WARNING, ("identity could not be verified: no serial number or "
                                 "hardware data was collected (learn the platform feature)")
    status = worst([status, *(f.status for f in findings)], PASS) if findings else status
    return FeatureResult(device, "identity", status, findings, "identity", note)


_MISMATCH = frozenset({"stack_member_changed", "hardware_replaced", "model_changed",
                       "platform_changed", "vendor_changed", "other_device"})


def _diff_findings(feature: str, legacy: Any) -> list[Finding]:
    out = []
    for ch in getattr(legacy, "changes", ()) or ():
        path = tuple(getattr(ch, "path", ()) or ())
        obj = str(path[0]) if path else feature
        attr = ".".join(str(p) for p in path[1:]) or None
        out.append(Finding(feature, obj, CHANGE, str(ch), attribute=attr,
                           pre=getattr(ch, "before", None), post=getattr(ch, "after", None),
                           rule="diff"))
    return out


def semantic_compare(pre: Snapshot, post: Snapshot, *,
                     policy: AssurancePolicy | None = None,
                     legacy: ComparisonReport | None = None,
                     identities: Mapping[str, Any] | None = None) -> SemanticReport:
    """Object-level comparison of two snapshots (see module docstring)."""
    from ..ops import list_features

    list_features()  # plugin features register their classes
    pol = policy or AssurancePolicy()
    report = SemanticReport(policy=pol)
    rb, ra = pre.records(), post.records()
    if identities is None:
        from ..assurance.identity import verify_snapshots

        identities = {d: c.to_dict() for d, c in verify_snapshots(
            pre, post, policy=pol.identity, devices=sorted(set(rb) & set(ra))).items()}
    for dev in sorted(set(rb) | set(ra)):
        res = report.devices[dev] = DeviceResult(dev)
        if dev not in rb or dev not in ra:
            side = "PRE" if dev not in rb else "POST"
            res.features["*"] = FeatureResult(dev, "*", UNVERIFIED, method="missing",
                                              note=f"device not present in {side}")
            res.status = UNVERIFIED
            continue
        if not rb[dev].connected or not ra[dev].connected:
            res.features["*"] = FeatureResult(dev, "*", UNVERIFIED, method="missing",
                                              note="device not collected on both sides")
            res.status = UNVERIFIED
            continue
        ident = identities.get(dev)
        res.identity = dict(ident) if ident else None
        idr = _identity_result(dev, ident)
        if idr is not None:
            res.features["identity"] = idr
        res.elapsed = _elapsed(pre, post, dev, "platform")
        pa = (pre.features.get(dev) or {}).get("platform") or {}
        pb = (post.features.get(dev) or {}).get("platform") or {}
        res.reloaded = reload_detected(uptime_seconds(pa.get("uptime")),
                                       uptime_seconds(pb.get("uptime")), res.elapsed)
        names = sorted(set(pre.features.get(dev, {})) | set(post.features.get(dev, {}))
                       | set(rb[dev].features) | set(ra[dev].features))
        for feat in names:
            res.features[feat] = _feature(pre, post, dev, feat, pol, legacy, res)
        for cmd in COUNTER_COMMANDS:
            a = ((pre.parsed.get(dev) or {}).get(cmd) or {}).get("interfaces")
            b = ((post.parsed.get(dev) or {}).get(cmd) or {}).get("interfaces")
            if isinstance(a, Mapping) and isinstance(b, Mapping):
                rows = counter_deltas(dev, a, b, elapsed=_elapsed(pre, post, dev, "platform"),
                                      rebooted=res.reloaded, policy=pol, source=cmd)
                res.counters.extend(rows)
                res.features[f"counters:{cmd}"] = _counter_result(dev, cmd, rows)
        res.status = worst((r.status for r in res.features.values()), NA)
    return report


def _counter_result(dev: str, name: str, rows: list[CounterDelta]) -> FeatureResult:
    findings = [Finding(name, f"{r.interface}", r.status,
                        f"{r.interface} {r.counter}: "
                        + (f"{r.pre} -> {r.post} (delta {r.delta}"
                           + (f", {r.rate:.3f}/s" if r.rate is not None else "") + ")"
                           if r.delta is not None else f"{r.pre} -> {r.post}")
                        + (f" [{r.condition}]" if r.condition else "")
                        + (f": {r.note}" if r.note else ""),
                        attribute=r.counter, pre=r.pre, post=r.post, rule="counter",
                        device=dev)
                for r in rows if r.result not in ("INFO", "PASS")]
    judged = [r for r in rows if r.result != "INFO"]
    if not judged:
        return FeatureResult(dev, name, UNVERIFIED if any(r.condition for r in rows) else PASS,
                             findings, "counters", "no counter has a threshold" if rows else
                             "no counters")
    return FeatureResult(dev, name, worst((r.status for r in judged), PASS), findings,
                         "counters", f"{len(judged)} counter(s) evaluated")


def _feature(pre: Snapshot, post: Snapshot, dev: str, feat: str, pol: AssurancePolicy,
             legacy: ComparisonReport | None, res: DeviceResult) -> FeatureResult:
    ok_a, why_a = _item_ok(pre, dev, feat)
    ok_b, why_b = _item_ok(post, dev, feat)
    if not ok_a and not ok_b and why_a == why_b == "not collected":
        return FeatureResult(dev, feat, NA, method="missing", note="not collected")
    if not ok_a or not ok_b:
        rec_a = pre.records()[dev].features.get(feat)
        rec_b = post.records()[dev].features.get(feat)
        skipped = all(r is not None and r.status.value in ("SKIPPED", "NOT_APPLICABLE",
                                                            "UNSUPPORTED")
                      for r in (rec_a, rec_b))
        if skipped:
            return FeatureResult(dev, feat, NA, method="missing",
                                 note="not applicable on this device")
        side = "PRE" if not ok_a else "POST"
        return FeatureResult(dev, feat, UNVERIFIED, method="missing",
                             note=f"no evidence in {side}: {why_a if not ok_a else why_b}")
    a = pre.features[dev][feat]
    b = post.features[dev][feat]
    elapsed = _elapsed(pre, post, dev, feat)
    if feat in COUNTER_FEATURES:
        rows = counter_deltas(dev, a or {}, b or {}, elapsed=elapsed, rebooted=res.reloaded,
                              policy=pol)
        res.counters.extend(rows)
        out = _counter_result(dev, feat, rows)
    elif feat in RULES:
        found = RULES[feat](feat, a, b, Context(pol, elapsed))
        for f in found:
            f.device = dev
        found = [f for f in found if not pol.ignored(feat, f.object)]
        status = worst((f.status for f in found), PASS) if found else PASS
        out = FeatureResult(dev, feat, status, found, "rules")
    else:
        diff = (legacy.diffs.get(dev) or {}).get(feat) if legacy is not None else None
        if diff is None:
            from ..ops import get_feature

            try:
                cls = get_feature(feat)
                from ..diff import diff as _diff

                diff = _diff(a, b, exclude=tuple(getattr(cls, "diff_exclude", ()) or ()))
            except Exception:
                diff = None
        if diff is None:
            return FeatureResult(dev, feat, UNVERIFIED, method="diff",
                                 note="could not be compared")
        found = [f for f in _diff_findings(feat, diff) if not pol.ignored(feat, f.object)]
        for f in found:
            f.device = dev
        out = FeatureResult(dev, feat, CHANGE if found else PASS, found, "diff")
    if out.status is PASS and (_partial(pre, dev, feat) or _partial(post, dev, feat)):
        out.status = UNVERIFIED
        out.note = "model built from partial evidence: nothing failed, but it cannot PASS"
    return out


__all__ = ["COUNTER_COMMANDS", "COUNTER_FEATURES", "DeviceResult", "FeatureResult",
           "SemanticReport", "semantic_compare"]

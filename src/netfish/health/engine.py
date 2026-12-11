"""Health checks, scoring and the health report model."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from ..status import ExitCode, worst_exit

log = logging.getLogger(__name__)


class HealthStatus(str, Enum):
    PASS = "PASS"
    WARNING = "WARNING"
    FAIL = "FAIL"
    #: the data was expected but is missing, failed or could not be parsed
    UNKNOWN = "UNKNOWN"
    #: the function is not present on the device (evidence in the snapshot)
    NOT_APPLICABLE = "NOT_APPLICABLE"
    #: no parser for the platform yet, or a function Netfish cannot assess yet
    NOT_ASSESSED = "NOT_ASSESSED"

    def __str__(self) -> str:
        return self.value


S = HealthStatus
EVALUATED = frozenset({S.PASS, S.WARNING, S.FAIL})
WEIGHTS = {"critical": 5, "major": 3, "minor": 1}
CREDIT = {S.PASS: 1.0, S.WARNING: 0.5, S.FAIL: 0.0, S.UNKNOWN: 0.0}
#: highest score a device with a failed critical check can get
CRITICAL_CAP = 40.0


@dataclass(frozen=True)
class HealthPolicy:
    """Thresholds, in percent. ``warn`` <= value < ``fail`` is WARNING."""

    cpu_warn: float = 70.0
    cpu_fail: float = 90.0
    memory_warn: float = 80.0
    memory_fail: float = 90.0

    def __post_init__(self) -> None:
        for name in ("cpu", "memory"):
            warn, fail = getattr(self, f"{name}_warn"), getattr(self, f"{name}_fail")
            if not 0 <= warn <= fail <= 100:
                raise ValueError(f"{name} thresholds must satisfy 0 <= warn <= fail <= 100")

    def to_dict(self) -> dict[str, float]:
        return {"cpu_warn": self.cpu_warn, "cpu_fail": self.cpu_fail,
                "memory_warn": self.memory_warn, "memory_fail": self.memory_fail}


@dataclass
class CheckOutcome:
    check: str
    category: str
    severity: str
    status: HealthStatus
    message: str
    value: Any = None
    source: str = ""

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"check": self.check, "category": self.category,
                               "severity": self.severity, "status": self.status.value,
                               "message": self.message}
        if self.value is not None:
            out["value"] = self.value
        if self.source:
            out["source"] = self.source
        return out


@dataclass
class DeviceHealth:
    device: str
    os: str
    checks: list[CheckOutcome] = field(default_factory=list)

    def _scored(self) -> list[CheckOutcome]:
        return [c for c in self.checks if c.status in CREDIT]

    @property
    def critical_failed(self) -> list[CheckOutcome]:
        return [c for c in self.checks if c.severity == "critical" and c.status is S.FAIL]

    @property
    def score(self) -> float | None:
        """Weighted score 0-100; None when nothing could be scored."""
        scored = self._scored()
        total = sum(WEIGHTS[c.severity] for c in scored)
        if not total:
            return None
        value = 100.0 * sum(WEIGHTS[c.severity] * CREDIT[c.status] for c in scored) / total
        if self.critical_failed:
            value = min(value, CRITICAL_CAP)
        return round(value, 1)

    @property
    def coverage(self) -> float | None:
        """Percent of the applicable checks that could be evaluated."""
        scored = self._scored()
        if not scored:
            return None
        return round(100.0 * sum(1 for c in scored if c.status in EVALUATED) / len(scored), 1)

    @property
    def status(self) -> HealthStatus:
        statuses = {c.status for c in self.checks}
        if S.FAIL in statuses:
            return S.FAIL
        if S.UNKNOWN in statuses or not statuses & EVALUATED:
            return S.UNKNOWN
        if S.WARNING in statuses:
            return S.WARNING
        return S.PASS

    def categories(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for c in self.checks:
            cat = out.setdefault(c.category, {"checks": 0, "status": S.PASS.value})
            cat["checks"] += 1
            order = (S.NOT_ASSESSED, S.NOT_APPLICABLE, S.PASS, S.WARNING, S.UNKNOWN, S.FAIL)
            if order.index(c.status) > order.index(S(cat["status"])):
                cat["status"] = c.status.value
        return out

    def to_dict(self) -> dict[str, Any]:
        return {"device": self.device, "os": self.os, "status": self.status.value,
                "score": self.score, "coverage": self.coverage,
                "critical_failed": [c.check for c in self.critical_failed],
                "categories": self.categories(),
                "checks": [c.to_dict() for c in self.checks]}


@dataclass
class HealthReport:
    devices: list[DeviceHealth]
    policy: HealthPolicy
    snapshot_id: str | None = None
    taken_at: str | None = None
    collection_failed: list[str] = field(default_factory=list)

    @property
    def status(self) -> HealthStatus:
        statuses = [d.status for d in self.devices]
        for s in (S.FAIL, S.UNKNOWN, S.WARNING):
            if s in statuses:
                return s
        return S.PASS if statuses else S.UNKNOWN

    @property
    def score(self) -> float | None:
        """Mean of the device scores (see :attr:`lowest_score` for the worst one)."""
        scores = [d.score for d in self.devices if d.score is not None]
        return round(sum(scores) / len(scores), 1) if scores else None

    @property
    def lowest_score(self) -> float | None:
        scores = [d.score for d in self.devices if d.score is not None]
        return min(scores) if scores else None

    def exit_code(self, min_score: float | None = None) -> ExitCode:
        codes = [ExitCode.OK]
        if self.collection_failed:
            codes.append(ExitCode.COLLECTION_FAILED)
        status = self.status
        if status is S.FAIL:
            codes.append(ExitCode.FAILED)
        elif status is S.UNKNOWN:
            codes.append(ExitCode.INCOMPLETE)
        if min_score is not None and (self.lowest_score is None or self.lowest_score < min_score):
            codes.append(ExitCode.FAILED if self.lowest_score is not None
                         else ExitCode.INCOMPLETE)
        return worst_exit(*codes)

    def to_dict(self) -> dict[str, Any]:
        return {"status": self.status.value, "score": self.score,
                "lowest_score": self.lowest_score, "snapshot_id": self.snapshot_id,
                "taken_at": self.taken_at, "policy": self.policy.to_dict(),
                "scoring": {"weights": dict(WEIGHTS),
                            "credit": {k.value: v for k, v in CREDIT.items()},
                            "critical_cap": CRITICAL_CAP},
                "collection_failed": list(self.collection_failed),
                "devices": [d.to_dict() for d in self.devices]}


# --------------------------------------------------------------------------- #
# Data access
# --------------------------------------------------------------------------- #
@dataclass
class _Source:
    state: str  # ok, failed, skipped, absent, unsupported
    data: Any = None
    detail: str = ""
    name: str = ""


class _Device:
    def __init__(self, snap: Any, name: str, rec: Any) -> None:
        self.snap, self.name, self.rec = snap, name, rec
        self.os = rec.os or ""

    def _skipped(self, needle: str) -> str | None:
        return next((s for s in self.rec.skipped if needle in s), None)

    def feature(self, name: str) -> _Source:
        item = self.rec.features.get(name)
        if item is not None:
            if item.ok and name in self.snap.features.get(self.name, {}):
                return _Source("ok", self.snap.features[self.name][name], name=name)
            return _Source("failed", detail=f"{item.status.value}: {item.error or ''}".strip(),
                           name=name)
        reason = self._skipped(f"feature {name}:")
        if reason:
            return _Source("skipped", detail=reason, name=name)
        return _Source("absent", detail=f"feature {name} not collected", name=name)

    def parsed(self, commands: Iterable[str]) -> _Source:
        from ..engine import get_engine
        from ..exceptions import ParserNotFoundError

        cmds = list(commands)
        if not cmds:
            return _Source("unsupported", detail=f"no parser for {self.os or 'this platform'}")
        failed: _Source | None = None
        for cmd in cmds:
            item = self.rec.commands.get(cmd)
            raw = self.snap.commands.get(self.name, {}).get(cmd)
            if item is None:
                continue
            if not item.ok or raw is None:
                failed = _Source("failed", detail=f"{cmd}: {item.status.value}", name=cmd)
                continue
            try:
                return _Source("ok", get_engine().parse(self.os, cmd, raw), name=cmd)
            except ParserNotFoundError:
                return _Source("unsupported", detail=f"no parser for {cmd!r} on {self.os}")
            except Exception as exc:
                failed = _Source("failed", detail=f"{cmd}: parse error: {exc}", name=cmd)
        if failed is not None:
            return failed
        for cmd in cmds:
            reason = self._skipped(f"command {cmd!r}")
            if reason:
                return _Source("skipped", detail=reason, name=cmd)
        return _Source("absent", detail=f"{' / '.join(cmds)} not collected")


Check = Callable[[_Device, HealthPolicy], CheckOutcome]
_CHECKS: list[tuple[str, str, str, Check]] = []


def _check(check_id: str, category: str, severity: str) -> Callable[[Check], Check]:
    def deco(fn: Check) -> Check:
        _CHECKS.append((check_id, category, severity, fn))
        return fn
    return deco


def _out(status: HealthStatus, message: str, value: Any = None, source: str = ""
         ) -> CheckOutcome:
    return CheckOutcome("", "", "", status, message, value, source)


def _missing(src: _Source, what: str) -> CheckOutcome:
    if src.state == "unsupported":
        return _out(S.NOT_ASSESSED, f"{what}: {src.detail}")
    if src.state == "absent":  # the snapshot lacks the data: unknown, never a pass
        return _out(S.UNKNOWN, f"{what}: {src.detail} in this snapshot")
    if src.state == "skipped":
        return _out(S.UNKNOWN, f"{what}: {src.detail}", source=src.name)
    return _out(S.UNKNOWN, f"{what}: {src.detail}", source=src.name)


def _threshold(value: float, warn: float, fail: float, label: str, source: str
               ) -> CheckOutcome:
    v = round(value, 1)
    if value >= fail:
        return _out(S.FAIL, f"{label} {v}% >= {fail}%", v, source)
    if value >= warn:
        return _out(S.WARNING, f"{label} {v}% >= {warn}%", v, source)
    return _out(S.PASS, f"{label} {v}%", v, source)


CPU_COMMANDS = {"ios": ("show processes cpu sorted", "show processes cpu"),
                "iosxe": ("show processes cpu sorted", "show processes cpu"),
                "nxos": ("show system resources",)}
MEMORY_COMMANDS = {"ios": ("show processes memory sorted", "show processes memory"),
                   "iosxe": ("show processes memory sorted", "show processes memory"),
                   "nxos": ("show system resources",)}


@_check("system.cpu", "system", "major")
def _cpu(dev: _Device, policy: HealthPolicy) -> CheckOutcome:
    src = dev.parsed(CPU_COMMANDS.get(dev.os, ()))
    if src.state != "ok":
        return _missing(src, "CPU")
    if dev.os == "nxos":
        idle = (src.data.get("cpu_state") or {}).get("cpu_state_idle")
        if idle is None:
            return _out(S.UNKNOWN, "CPU: no CPU states in the output", source=src.name)
        return _threshold(100.0 - float(idle), policy.cpu_warn, policy.cpu_fail,
                          "CPU (instantaneous)", src.name)
    return _threshold(float(src.data["five_min_cpu"]), policy.cpu_warn, policy.cpu_fail,
                      "CPU 5-minute average", src.name)


@_check("system.memory", "system", "major")
def _memory(dev: _Device, policy: HealthPolicy) -> CheckOutcome:
    src = dev.parsed(MEMORY_COMMANDS.get(dev.os, ()))
    if src.state != "ok":
        return _missing(src, "Memory")
    if dev.os == "nxos":
        mem = src.data.get("memory_usage") or {}
        total, used = mem.get("memory_usage_total_kb"), mem.get("memory_usage_used_kb")
        label = "Memory used"
    else:
        pool = (src.data.get("pools") or {}).get("processor_pool") or {}
        total, used = pool.get("total"), pool.get("used")
        label = "Processor memory used"
    if not total or used is None:
        return _out(S.UNKNOWN, "Memory: no usable totals in the output", source=src.name)
    return _threshold(100.0 * used / total, policy.memory_warn, policy.memory_fail, label,
                      src.name)


@_check("interfaces.enabled_down", "interfaces", "minor")
def _interfaces(dev: _Device, policy: HealthPolicy) -> CheckOutcome:
    src = dev.feature("interface")
    if src.state != "ok":
        return _missing(src, "Interfaces")
    data: Mapping[str, Any] = src.data or {}
    if not data:
        return _out(S.UNKNOWN, "Interfaces: the feature returned no interfaces", source="interface")
    down = sorted(n for n, i in data.items() if i.get("enabled") and (
        i.get("oper_status") != "up"
        or str(i.get("line_protocol") or "up").lower() not in ("up", "up (connected)")))
    if not down:
        return _out(S.PASS, f"{len(data)} interfaces, none enabled and down", 0, "interface")
    shown = ", ".join(down[:10]) + (f" (+{len(down) - 10} more)" if len(down) > 10 else "")
    return _out(S.WARNING, f"{len(down)} enabled interface(s) down: {shown}", len(down),
                "interface")


def _protocol_sessions(dev: _Device, feature: str, label: str,
                       neighbors: Callable[[Mapping[str, Any]], list[tuple[str, str]]],
                       healthy: frozenset[str]) -> CheckOutcome:
    src = dev.feature(feature)
    if src.state == "skipped":
        return _out(S.NOT_APPLICABLE, f"{label}: {src.detail}", source=feature)
    if src.state != "ok":
        return _missing(src, label)
    found = neighbors(src.data or {})
    # an administratively shut neighbor is intentional: listed, not counted
    shut = [n for n, st in found if "admin" in st.lower()]
    found = [(n, st) for n, st in found if "admin" not in st.lower()]
    note = f"; {len(shut)} administratively shut (not counted)" if shut else ""
    if not found:
        return _out(S.NOT_APPLICABLE, f"{label}: no active neighbors configured{note}", 0,
                    feature)
    bad = sorted(f"{n} ({st or 'unknown'})" for n, st in found if st not in healthy)
    if bad:
        return _out(S.FAIL, f"{len(bad)} of {len(found)} {label} neighbor(s) not up: "
                            f"{', '.join(bad[:10])}{note}", len(bad), feature)
    return _out(S.PASS, f"{len(found)} {label} neighbor(s) up{note}", 0, feature)


def _bgp_neighbors(data: Mapping[str, Any]) -> list[tuple[str, str]]:
    return [(f"{vrf}/{n}" if vrf != "default" else n, str(nb.get("state", "")))
            for vrf, v in (data.get("vrf") or {}).items()
            for n, nb in (v.get("neighbors") or {}).items()]


def _ospf_neighbors(data: Mapping[str, Any]) -> list[tuple[str, str]]:
    return [(f"{rid}@{ifname}", str(nb.get("state", "")))
            for vrf in data.values() if isinstance(vrf, Mapping)
            for ifname, i in (vrf.get("interfaces") or {}).items()
            for rid, nb in (i.get("neighbors") or {}).items()]


@_check("routing.bgp_sessions", "routing", "critical")
def _bgp(dev: _Device, policy: HealthPolicy) -> CheckOutcome:
    return _protocol_sessions(dev, "bgp", "BGP", _bgp_neighbors, frozenset({"established"}))


@_check("routing.ospf_adjacencies", "routing", "critical")
def _ospf(dev: _Device, policy: HealthPolicy) -> CheckOutcome:
    # 2WAY is the normal steady state between DROTHER routers
    return _protocol_sessions(dev, "ospf", "OSPF", _ospf_neighbors,
                              frozenset({"full", "2way"}))


@_check("l2.vlans", "l2", "minor")
def _vlans(dev: _Device, policy: HealthPolicy) -> CheckOutcome:
    src = dev.feature("vlan")
    if src.state == "skipped":
        return _out(S.NOT_APPLICABLE, f"VLANs: {src.detail}", source="vlan")
    if src.state != "ok":
        return _missing(src, "VLANs")
    data: Mapping[str, Any] = src.data or {}
    if not data:
        return _out(S.NOT_APPLICABLE, "VLANs: none configured", 0, "vlan")
    bad = sorted(f"{v} ({d.get('state')})" for v, d in data.items()
                 if str(d.get("state", "")).lower() not in ("active", ""))
    unknown = [v for v, d in data.items() if not d.get("state")]
    if bad:
        return _out(S.WARNING, f"{len(bad)} VLAN(s) not active: {', '.join(bad[:10])}",
                    len(bad), "vlan")
    if unknown:
        return _out(S.UNKNOWN, f"VLANs: no state for {', '.join(sorted(unknown)[:10])}",
                    source="vlan")
    return _out(S.PASS, f"{len(data)} VLANs active", 0, "vlan")


#: functions Netfish collects in the health profile but cannot assess yet
NOT_ASSESSED_YET = {
    "environment": "no parser for the environment commands yet (raw output saved)",
    "logs": "no log analysis yet (raw output saved)",
}


def assess(snapshot: Any, policy: HealthPolicy | None = None) -> HealthReport:
    """Health of every device in ``snapshot``."""
    policy = policy or HealthPolicy()
    devices: list[DeviceHealth] = []
    failed: list[str] = []
    for name, rec in sorted(snapshot.records().items()):
        health = DeviceHealth(name, rec.os or "")
        if not rec.connected:
            failed.append(name)
            health.checks.append(CheckOutcome(
                "device.reachable", "system", "critical", S.FAIL,
                f"not collected: {rec.connect_status.value}: {rec.error or ''}".strip()))
            devices.append(health)
            continue
        health.checks.append(CheckOutcome("device.reachable", "system", "critical", S.PASS,
                                          "device collected"))
        dev = _Device(snapshot, name, rec)
        for check_id, category, severity, fn in _CHECKS:
            try:
                out = fn(dev, policy)
            except Exception as exc:  # a broken check is UNKNOWN, never PASS
                log.debug("health check %s failed on %s", check_id, name, exc_info=True)
                out = _out(S.UNKNOWN, f"check error: {type(exc).__name__}: {exc}")
            out.check, out.category, out.severity = check_id, category, severity
            health.checks.append(out)
        for category, why in NOT_ASSESSED_YET.items():
            health.checks.append(CheckOutcome(f"{category}.status", category, "minor",
                                              S.NOT_ASSESSED, why))
        devices.append(health)
    return HealthReport(devices, policy, getattr(snapshot, "snapshot_id", None),
                        getattr(snapshot, "taken_at", None), failed)

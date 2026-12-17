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
    #: 0.3.1: PoE budget used per module (percent of the available power)
    poe_warn: float = 80.0
    poe_fail: float = 95.0

    def __post_init__(self) -> None:
        for name in ("cpu", "memory", "poe"):
            warn, fail = getattr(self, f"{name}_warn"), getattr(self, f"{name}_fail")
            if not 0 <= warn <= fail <= 100:
                raise ValueError(f"{name} thresholds must satisfy 0 <= warn <= fail <= 100")

    def to_dict(self) -> dict[str, float]:
        return {"cpu_warn": self.cpu_warn, "cpu_fail": self.cpu_fail,
                "memory_warn": self.memory_warn, "memory_fail": self.memory_fail,
                "poe_warn": self.poe_warn, "poe_fail": self.poe_fail}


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

    def model(self, name: str) -> _Source:
        """0.3.1 model ``name``: from the snapshot, else rebuilt offline from the RAW
        evidence of the same collection (never by querying the device again)."""
        src = self.feature(name)
        if src.state in ("ok", "failed", "skipped"):
            return src
        from ..exceptions import FeatureNotSupportedError
        from ..ops import get_feature

        try:
            cls = get_feature(name)
            cmds = cls.commands_for(self.os)
        except FeatureNotSupportedError:
            return _Source("unsupported", detail=f"no {name} model for {self.os or '?'}",
                           name=name)
        raw = self.snap.commands.get(self.name, {})
        if not all(c in raw for c in cmds):
            return _Source("absent", detail=f"{name}: {' / '.join(cmds)} not collected",
                           name=name)
        try:
            data = cls(None, os=self.os).learn(outputs={c: raw[c] for c in cmds}).info
        except Exception as exc:
            return _Source("failed", detail=f"{name}: {type(exc).__name__}: {exc}", name=name)
        return _Source("ok", data, name=f"{name} (from RAW evidence)")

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


# --------------------------------------------------------------------------- #
# 0.3.1 checks on the enterprise models. When the data was not collected at all
# they are NOT_ASSESSED (never UNKNOWN), so snapshots taken with older profiles
# keep their status; when it was collected and failed they are UNKNOWN.
# --------------------------------------------------------------------------- #
def _model(dev: _Device, name: str, what: str) -> tuple[_Source, CheckOutcome | None]:
    src = dev.model(name)
    if src.state == "ok":
        return src, None
    if src.state in ("absent", "unsupported"):
        return src, _out(S.NOT_ASSESSED, f"{what}: {src.detail}", source=name)
    if src.state == "skipped":
        return src, _out(S.NOT_APPLICABLE, f"{what}: {src.detail}", source=name)
    return src, _missing(src, what)


def _states(entries: Mapping[str, Any], label: str, source: str, *,
            warn_words: tuple[str, ...] = ()) -> CheckOutcome:
    """PASS/WARNING/FAIL from ``name -> {state, ok, present}`` entries."""
    present = {n: e for n, e in entries.items() if isinstance(e, Mapping)
               and e.get("present") is not False}
    if not present:
        return _out(S.NOT_APPLICABLE, f"{label}: none reported", 0, source)
    warn = sorted(f"{n} ({e.get('state')})" for n, e in present.items()
                  if any(w in str(e.get("state", "")).lower() for w in warn_words))
    bad = sorted(f"{n} ({e.get('state')})" for n, e in present.items()
                 if e.get("ok") is False and f"{n} ({e.get('state')})" not in warn)
    unknown = sorted(n for n, e in present.items() if e.get("ok") is None and
                     f"{n} ({e.get('state')})" not in warn)
    if bad:
        return _out(S.FAIL, f"{len(bad)} {label} not OK: {', '.join(bad[:10])}", len(bad),
                    source)
    if warn:
        return _out(S.WARNING, f"{len(warn)} {label} in warning: {', '.join(warn[:10])}",
                    len(warn), source)
    if unknown:
        return _out(S.UNKNOWN, f"{label}: state not understood for "
                               f"{', '.join(unknown[:10])}", source=source)
    return _out(S.PASS, f"{len(present)} {label} OK", 0, source)


@_check("hardware.power_supplies", "hardware", "critical")
def _psu(dev: _Device, policy: HealthPolicy) -> CheckOutcome:
    src, miss = _model(dev, "environment", "Power supplies")
    if miss:
        return miss
    return _states(src.data.get("power_supplies") or {}, "power supplies", src.name)


@_check("hardware.fans", "hardware", "major")
def _fans(dev: _Device, policy: HealthPolicy) -> CheckOutcome:
    src, miss = _model(dev, "environment", "Fans")
    if miss:
        return miss
    return _states(src.data.get("fans") or {}, "fans", src.name)


@_check("hardware.temperature", "hardware", "critical")
def _temperature(dev: _Device, policy: HealthPolicy) -> CheckOutcome:
    """Uses the device's own state and thresholds: no universal temperature limit."""
    src, miss = _model(dev, "environment", "Temperature")
    if miss:
        return miss
    entries = {**(src.data.get("temperature") or {}), **(src.data.get("sensors") or {})}
    return _states(entries, "temperature sensors", src.name,
                   warn_words=("yellow", "amber", "minor", "warning"))


@_check("hardware.stack", "hardware", "critical")
def _stack(dev: _Device, policy: HealthPolicy) -> CheckOutcome:
    src, miss = _model(dev, "stack", "Stack")
    if miss:
        return miss
    members = src.data.get("members") or {}
    if not members:
        return _out(S.NOT_APPLICABLE, "Stack: no members reported", 0, src.name)
    bad = sorted(f"{n} ({m.get('state')})" for n, m in members.items()
                 if str(m.get("state", "")).lower() != "ready")
    if bad:
        return _out(S.FAIL, f"{len(bad)} stack member(s) not Ready: {', '.join(bad)}",
                    len(bad), src.name)
    roles = sorted(str(m.get("role")) for m in members.values())
    return _out(S.PASS, f"{len(members)} stack member(s) Ready ({', '.join(roles)})", 0,
                src.name)


_ERROR_COUNTERS = ("in_crc", "in_errors", "out_errors", "in_frame", "in_runts", "in_giants",
                   "out_collisions", "out_late_collision")


_ERROR_TABLE = ("align_err", "fcs_err", "xmit_err", "rcv_err", "undersize", "runts",
                "giants", "late_col", "excess_col")
ERROR_COMMANDS = {"ios": ("show interfaces counters errors",),
                  "iosxe": ("show interfaces counters errors",),
                  "eos": ("show interfaces counters errors",)}


@_check("interfaces.errors", "interfaces", "minor")
def _intf_errors(dev: _Device, policy: HealthPolicy) -> CheckOutcome:
    """Cumulative error counters (since the last clear). The change during an activity
    is judged by the counter delta engine of ``compare``, not here."""
    src, miss = _model(dev, "interface_counters", "Interface errors")
    keys: tuple[str, ...] = _ERROR_COUNTERS
    if miss is not None:
        alt = dev.parsed(ERROR_COMMANDS.get(dev.os, ()))
        if alt.state != "ok":
            return miss
        src, keys = alt, _ERROR_TABLE
        src.data = (alt.data or {}).get("interfaces") or {}
    data: Mapping[str, Any] = src.data or {}

    def total(c: Mapping[str, Any]) -> int:
        return sum(int(c.get(k) or 0) for k in keys if isinstance(c.get(k), int))

    def detail(c: Mapping[str, Any]) -> str:
        return ", ".join(f"{k} {c[k]}" for k in keys
                         if isinstance(c.get(k), int) and c[k] > 0)

    with_errors = sorted((n, detail(c)) for n, c in data.items()
                         if isinstance(c, Mapping) and total(c) > 0)
    if not with_errors:
        return _out(S.PASS, f"{len(data)} interfaces without error counters", 0, src.name)
    shown = "; ".join(f"{n} ({v})" for n, v in with_errors[:10])
    return _out(S.WARNING, f"{len(with_errors)} interface(s) with error counters since the "
                           f"last clear: {shown}", len(with_errors), src.name)


@_check("interfaces.flapping", "interfaces", "minor")
def _flapping(dev: _Device, policy: HealthPolicy) -> CheckOutcome:
    return _out(S.NOT_ASSESSED, "Interface flapping: a single snapshot has no reliable "
                                "evidence (compare PRE/POST or review 'show logging')")


@_check("interfaces.optics", "interfaces", "major")
def _optics(dev: _Device, policy: HealthPolicy) -> CheckOutcome:
    """Each module's own alarm/warning thresholds; no universal optical limits."""
    src, miss = _model(dev, "transceiver", "Optics")
    if miss:
        return miss
    alarms: list[str] = []
    warns: list[str] = []
    for name, metrics in (src.data or {}).items():
        for metric, m in (metrics or {}).items():
            flag = (m or {}).get("flag") if isinstance(m, Mapping) else None
            if flag:
                (alarms if "alarm" in flag else warns).append(f"{name} {metric} ({flag})")
    if alarms:
        return _out(S.FAIL, f"optical alarms: {', '.join(alarms[:10])}", len(alarms), src.name)
    if warns:
        return _out(S.WARNING, f"optical warnings: {', '.join(warns[:10])}", len(warns),
                    src.name)
    if not src.data:
        return _out(S.NOT_APPLICABLE, "Optics: no DOM-capable transceivers reported", 0,
                    src.name)
    return _out(S.PASS, f"{len(src.data)} transceiver(s) within their thresholds", 0,
                src.name)


@_check("l2.stp", "l2", "major")
def _stp(dev: _Device, policy: HealthPolicy) -> CheckOutcome:
    src, miss = _model(dev, "stp", "STP")
    if miss:
        return miss
    vlans = src.data.get("vlans") or {}
    if not vlans:
        return _out(S.NOT_APPLICABLE, "STP: no instances", 0, src.name)
    stuck = sorted(v for v, d in vlans.items() if isinstance(d.get("active"), int)
                   and d["active"] > 0 and not d.get("forwarding"))
    if stuck:
        return _out(S.WARNING, f"STP instances without forwarding ports: {', '.join(stuck)}",
                    len(stuck), src.name)
    return _out(S.PASS, f"{len(vlans)} STP instance(s) ({src.data.get('mode', '?')})", 0,
                src.name)


@_check("l2.etherchannel", "l2", "major")
def _etherchannel(dev: _Device, policy: HealthPolicy) -> CheckOutcome:
    src, miss = _model(dev, "etherchannel", "EtherChannel")
    if miss:
        return miss
    pos = src.data or {}
    if not pos:
        return _out(S.NOT_APPLICABLE, "EtherChannel: none configured", 0, src.name)
    down = sorted(p for p, d in pos.items() if str(d.get("status", "")).lower() != "up")
    loose = sorted(f"{p}/{m}" for p, d in pos.items()
                   for m, md in (d.get("members") or {}).items() if not md.get("bundled"))
    if down:
        return _out(S.FAIL, f"port-channel(s) down: {', '.join(down)}", len(down), src.name)
    if loose:
        return _out(S.WARNING, f"members not bundled: {', '.join(loose[:10])}", len(loose),
                    src.name)
    return _out(S.PASS, f"{len(pos)} port-channel(s) up, all members bundled", 0, src.name)


@_check("system.ntp", "system", "minor")
def _ntp(dev: _Device, policy: HealthPolicy) -> CheckOutcome:
    src, miss = _model(dev, "ntp", "NTP")
    if miss:
        return miss
    sync = (src.data or {}).get("synchronized")
    if sync is True:
        return _out(S.PASS, f"NTP synchronized (stratum {src.data.get('stratum')}, "
                            f"reference {src.data.get('reference')})", 0, src.name)
    if sync is False:
        return _out(S.WARNING, "NTP not synchronized", 1, src.name)
    return _out(S.UNKNOWN, "NTP: synchronization state not reported", source=src.name)


@_check("poe.budget", "poe", "minor")
def _poe(dev: _Device, policy: HealthPolicy) -> CheckOutcome:
    src, miss = _model(dev, "poe", "PoE")
    if miss:
        return miss
    faults = sorted(n for n, i in (src.data.get("interfaces") or {}).items()
                    if str(i.get("oper", "")).lower() in ("faulty", "fault", "power-deny"))
    worst_pct, where = 0.0, ""
    for mod, m in (src.data.get("modules") or {}).items():
        avail, used = m.get("available_w"), m.get("used_w")
        if avail and used is not None and avail > 0 and 100.0 * used / avail >= worst_pct:
            worst_pct, where = 100.0 * used / avail, mod
    if faults:
        return _out(S.FAIL, f"PoE faults on {', '.join(faults[:10])}", len(faults), src.name)
    if not src.data.get("modules"):
        return _out(S.NOT_APPLICABLE, "PoE: no power budget reported", source=src.name)
    out = _threshold(worst_pct, policy.poe_warn, policy.poe_fail,
                     f"PoE budget used (module {where})", src.name)
    return out


#: functions Netfish collects in the health profile but cannot assess yet
NOT_ASSESSED_YET = {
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

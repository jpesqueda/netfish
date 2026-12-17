"""Assurance policy (YAML): identity, reload expectations, semantic and counter thresholds.

Example (``netfish compare ... --assurance-policy policy.yaml``)::

    identity:
      allow:
        hardware_replaced: [ACC-SW1]        # planned RMA: accepted, never "verified"
    reload_expected: false                  # true: reloads are CHANGE; false: FAIL
    semantic:
      ignore:                               # feature:object fnmatch patterns
        - "cdp:*|SEP*"                      # IP phones come and go
      thresholds:
        mac_table_drop_pct: 30              # WARNING when MACs drop more than this
        auth_sessions_drop_pct: 20
        dhcp_bindings_drop_pct: 30
        device_tracking_drop_pct: 30
        optical_rx_drop_db: 3.0             # WARNING when Rx power drops more than this
    counters:
      thresholds:                           # delta / rate limits per counter
        in_crc: {max_delta: 0, severity: WARNING}
        out_drops: {max_rate: 10, severity: WARNING}   # per second
      interfaces:                           # overrides by interface (fnmatch)
        "Te*":
          in_crc: {max_delta: 0, severity: FAIL}
      ignore_interfaces: ["Vlan*"]

Nothing in a policy can turn missing evidence into PASS.
"""

from __future__ import annotations

import fnmatch
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from ..assurance.identity import IdentityPolicy
from .status import SemanticStatus

#: error counters evaluated by default (delta must stay at 0, WARNING otherwise)
DEFAULT_ERROR_COUNTERS = ("in_errors", "in_crc", "in_frame", "in_overrun", "in_ignored",
                          "in_runts", "in_giants", "out_errors", "out_collisions",
                          "out_late_collision", "interface_resets", "in_queue_drops",
                          "out_drops", "out_underruns", "out_buffer_failures",
                          "fcs_err", "align_err", "xmit_err", "rcv_err", "undersize",
                          "outdiscards", "late_col", "excess_col")

DEFAULT_SEMANTIC_THRESHOLDS: dict[str, float] = {
    "mac_table_drop_pct": 30.0,
    "auth_sessions_drop_pct": 20.0,
    "dhcp_bindings_drop_pct": 30.0,
    "device_tracking_drop_pct": 30.0,
    "optical_rx_drop_db": 3.0,
}


class PolicyError(ValueError):
    pass


@dataclass(frozen=True)
class CounterThreshold:
    max_delta: float | None = None
    max_rate: float | None = None
    severity: SemanticStatus = SemanticStatus.WARNING

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], where: str) -> CounterThreshold:
        unknown = set(data) - {"max_delta", "max_rate", "severity"}
        if unknown:
            raise PolicyError(f"{where}: unknown keys {sorted(unknown)}")
        sev = str(data.get("severity", "WARNING")).upper()
        if sev not in ("WARNING", "FAIL", "CHANGE"):
            raise PolicyError(f"{where}: severity must be WARNING, FAIL or CHANGE")
        return cls(_num(data.get("max_delta"), where), _num(data.get("max_rate"), where),
                   SemanticStatus(sev))

    def to_dict(self) -> dict[str, Any]:
        return {"max_delta": self.max_delta, "max_rate": self.max_rate,
                "severity": self.severity.value}


def _num(value: Any, where: str) -> float | None:
    if value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError) as exc:
        raise PolicyError(f"{where}: {value!r} is not a number") from exc
    if out < 0:
        raise PolicyError(f"{where}: thresholds cannot be negative")
    return out


@dataclass
class AssurancePolicy:
    identity: IdentityPolicy = field(default_factory=IdentityPolicy)
    #: None: a reload during the window is a WARNING; True: CHANGE; False: FAIL
    reload_expected: bool | None = None
    ignore: list[str] = field(default_factory=list)
    thresholds: dict[str, float] = field(
        default_factory=lambda: dict(DEFAULT_SEMANTIC_THRESHOLDS))
    counter_thresholds: dict[str, CounterThreshold] = field(
        default_factory=lambda: {c: CounterThreshold(max_delta=0)
                                 for c in DEFAULT_ERROR_COUNTERS})
    counter_overrides: dict[str, dict[str, CounterThreshold]] = field(default_factory=dict)
    ignore_interfaces: list[str] = field(default_factory=list)
    source: str | None = None
    #: 0.3.2: ``commands:`` section (netfish.assurance.commands.CommandPolicy)
    commands: Any = None

    # ------------------------------------------------------------------ #
    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None, source: str | None = None
                  ) -> AssurancePolicy:
        data = data or {}
        if not isinstance(data, Mapping):
            raise PolicyError("an assurance policy must be a YAML mapping")
        unknown = set(data) - {"identity", "reload_expected", "semantic", "counters",
                               "commands"}
        if unknown:
            raise PolicyError(f"unknown policy sections {sorted(unknown)}")
        pol = cls(source=source)
        try:
            pol.identity = IdentityPolicy.from_dict(data.get("identity"))
        except ValueError as exc:
            raise PolicyError(str(exc)) from exc
        if data.get("reload_expected") is not None:
            pol.reload_expected = bool(data["reload_expected"])
        sem = data.get("semantic") or {}
        pol.ignore = [str(p) for p in sem.get("ignore") or []]
        for key, value in (sem.get("thresholds") or {}).items():
            if key not in DEFAULT_SEMANTIC_THRESHOLDS:
                raise PolicyError(f"semantic.thresholds: unknown key {key!r} (use "
                                  f"{', '.join(DEFAULT_SEMANTIC_THRESHOLDS)})")
            pol.thresholds[key] = _num(value, f"semantic.thresholds.{key}") or 0.0
        cnt = data.get("counters") or {}
        for name, spec in (cnt.get("thresholds") or {}).items():
            pol.counter_thresholds[str(name)] = CounterThreshold.from_dict(
                spec or {}, f"counters.thresholds.{name}")
        for pattern, specs in (cnt.get("interfaces") or {}).items():
            pol.counter_overrides[str(pattern)] = {
                str(n): CounterThreshold.from_dict(s or {}, f"counters.interfaces.{pattern}.{n}")
                for n, s in (specs or {}).items()}
        pol.ignore_interfaces = [str(p) for p in cnt.get("ignore_interfaces") or []]
        from ..assurance.commands import CommandPolicy, CommandPolicyError

        try:
            pol.commands = CommandPolicy.from_dict(data.get("commands"))
        except (CommandPolicyError, TypeError, ValueError) as exc:
            raise PolicyError(str(exc)) from exc
        return pol

    @classmethod
    def load(cls, path: str | Path) -> AssurancePolicy:
        p = Path(path)
        try:
            data = yaml.safe_load(p.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            raise PolicyError(f"{p}: {exc}") from exc
        return cls.from_dict(data, source=str(p))

    # ------------------------------------------------------------------ #
    def ignored(self, feature: str, obj: str) -> bool:
        return any(fnmatch.fnmatchcase(f"{feature}:{obj}", p) for p in self.ignore)

    def counter_threshold(self, interface: str, counter: str) -> CounterThreshold | None:
        for pattern, specs in self.counter_overrides.items():
            if fnmatch.fnmatchcase(interface, pattern) and counter in specs:
                return specs[counter]
        return self.counter_thresholds.get(counter)

    def interface_ignored(self, interface: str) -> bool:
        return any(fnmatch.fnmatchcase(interface, p) for p in self.ignore_interfaces)

    def to_dict(self) -> dict[str, Any]:
        return {"source": self.source, "identity": self.identity.to_dict(),
                "reload_expected": self.reload_expected, "semantic": {
                    "ignore": list(self.ignore), "thresholds": dict(self.thresholds)},
                "counters": {
                    "thresholds": {k: v.to_dict() for k, v in self.counter_thresholds.items()},
                    "interfaces": {p: {k: v.to_dict() for k, v in s.items()}
                                   for p, s in self.counter_overrides.items()},
                    "ignore_interfaces": list(self.ignore_interfaces)},
                "commands": self.commands.to_dict() if self.commands is not None else None}


__all__ = ["DEFAULT_ERROR_COUNTERS", "DEFAULT_SEMANTIC_THRESHOLDS", "AssurancePolicy",
           "CounterThreshold", "PolicyError"]

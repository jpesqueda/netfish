"""Formal platform support levels, derived from what the installed code provides.

=========== ==========================================================
DISCOVERY   the platform can be identified (fingerprint + identity)
CONNECT     a connection driver is mapped for the platform
EXECUTE     read-only commands can be sent (snapshot command filter)
RAW         raw outputs are collected and kept in snapshots
PARSE       native structured parsers exist
LEARN       operational feature models (``learn`` features) exist
VALIDATE    validation rules can evaluate learned data
ASSURANCE   the PRE/POST workflow is exercised end to end by the test suite
=========== ==========================================================

Every level carries its evidence. "Mapped" and "mock-tested" are not the same as
verified against real devices of every model and release: the matrix says which.
Netfish never claims a vendor is fully supported because an SSH session opens.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class SupportLevel(str, Enum):
    DISCOVERY = "DISCOVERY"
    CONNECT = "CONNECT"
    EXECUTE = "EXECUTE"
    RAW = "RAW"
    PARSE = "PARSE"
    LEARN = "LEARN"
    VALIDATE = "VALIDATE"
    ASSURANCE = "ASSURANCE"

    def __str__(self) -> str:
        return self.value


#: platforms whose identification is covered by fixtures in tests/fixtures/discovery
DISCOVERY_FIXTURES = frozenset({"ios", "iosxe", "nxos", "eos", "f5"})
#: platforms whose PRE -> POST -> compare/report workflow runs in the test suite (mock lab)
ASSURANCE_TESTED = frozenset({"iosxe", "eos"})


@dataclass
class PlatformSupport:
    platform: str
    vendor: str
    levels: dict[SupportLevel, str] = field(default_factory=dict)

    @property
    def highest(self) -> SupportLevel | None:
        order = list(SupportLevel)
        have = [lv for lv in order if lv in self.levels]
        return have[-1] if have else None

    def to_dict(self) -> dict[str, Any]:
        return {"platform": self.platform, "vendor": self.vendor,
                "levels": {lv.value: ev for lv, ev in self.levels.items()},
                "highest": self.highest.value if self.highest else None}


def support_matrix() -> list[PlatformSupport]:
    """Support level of every known platform, with the evidence for each level."""
    from .connectors.base import OS_TO_NETMIKO
    from .discovery.platforms import PLATFORMS
    from .engine import get_engine
    from .ops import get_feature, list_features

    parsers = get_engine().list_parsers()
    out = []
    for name, info in PLATFORMS.items():
        sup = PlatformSupport(name, info.vendor)
        sup.levels[SupportLevel.DISCOVERY] = (
            "fingerprint and identity tested with fixtures" if name in DISCOVERY_FIXTURES
            else "fingerprint pattern only (no fixture yet)")
        driver = OS_TO_NETMIKO.get(name)
        if driver:
            sup.levels[SupportLevel.CONNECT] = f"Netmiko driver {driver} mapped"
            sup.levels[SupportLevel.EXECUTE] = "read-only command filter"
            sup.levels[SupportLevel.RAW] = "raw outputs saved in snapshots"
        cmds = parsers.get(name, [])
        if cmds:
            sup.levels[SupportLevel.PARSE] = f"{len(cmds)} native parser routes"
        feats = [f for f in list_features() if name in get_feature(f).commands]
        if feats:
            sup.levels[SupportLevel.LEARN] = "features: " + ", ".join(feats)
            sup.levels[SupportLevel.VALIDATE] = "rules evaluate the learned features"
        if name in ASSURANCE_TESTED and feats:
            sup.levels[SupportLevel.ASSURANCE] = "PRE/POST/compare/report mock-tested"
        out.append(sup)
    return out


__all__ = ["ASSURANCE_TESTED", "DISCOVERY_FIXTURES", "PlatformSupport", "SupportLevel",
           "support_matrix"]

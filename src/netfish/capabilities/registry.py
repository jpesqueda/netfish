"""Capability states, names and detection rules.

Three levels are kept apart:

* **hardware** - the hardware can support the function (from the model family);
* **software** - the platform/OS supports it;
* **operational** - it is enabled or configured right now (from a read-only
  command on the device).

An operational answer always wins over a hardware/software one. When a
detection command fails for a transport reason the capability is
``DETECTION_FAILED``, never silently ``NOT_CONFIGURED``.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class CapabilityState(str, Enum):
    SUPPORTED = "SUPPORTED"
    ENABLED = "ENABLED"
    DISABLED = "DISABLED"
    NOT_CONFIGURED = "NOT_CONFIGURED"
    UNSUPPORTED = "UNSUPPORTED"
    UNKNOWN = "UNKNOWN"
    DETECTION_FAILED = "DETECTION_FAILED"

    def __str__(self) -> str:
        return self.value


#: states that mean "this function is not in use on the device"
NOT_APPLICABLE = frozenset({CapabilityState.DISABLED, CapabilityState.NOT_CONFIGURED,
                            CapabilityState.UNSUPPORTED})
#: states that mean "we do not know"
UNCERTAIN = frozenset({CapabilityState.UNKNOWN, CapabilityState.DETECTION_FAILED,
                       CapabilityState.SUPPORTED})

CAPABILITIES: tuple[str, ...] = (
    "switching", "routing", "stackwise", "stack_power", "stackwise_virtual", "chassis",
    "modular_hardware", "redundancy", "dual_supervisor", "poe", "etherchannel", "lacp",
    "stp", "vlan", "trunk", "vrf", "ospf", "bgp", "eigrp", "isis", "hsrp", "vrrp", "glbp",
    "vpc", "vxlan", "evpn", "nve", "fex", "mlag", "ntp", "aaa", "tacacs", "radius", "snmp",
    "ltm", "gslb", "bigip_dns", "sdwan", "vpn",
)


@dataclass
class Capability:
    name: str
    state: CapabilityState = CapabilityState.UNKNOWN
    level: str = "unknown"  # hardware, software, operational
    source: str = ""
    evidence: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"state": self.state.value, "level": self.level, "source": self.source,
                "evidence": self.evidence}

    @classmethod
    def from_dict(cls, name: str, data: dict[str, Any] | str) -> Capability:
        if isinstance(data, str):
            return cls(name, CapabilityState(data))
        return cls(name, CapabilityState(data.get("state", "UNKNOWN")),
                   data.get("level", "unknown"), data.get("source", ""),
                   data.get("evidence", ""))


Evaluator = Callable[[str], dict[str, tuple[CapabilityState, str]]]


@dataclass(frozen=True)
class DetectionRule:
    """One read-only command and how to read capabilities from its output."""

    platforms: tuple[str, ...]
    command: str
    evaluate: Evaluator
    #: capabilities this rule can answer (for DETECTION_FAILED / UNSUPPORTED)
    answers: tuple[str, ...]
    #: state of ``answers`` when the device does not know the command
    when_rejected: CapabilityState = CapabilityState.UNSUPPORTED
    extra: dict[str, Any] = field(default_factory=dict)


S = CapabilityState


def _line(text: str, rx: str) -> str:
    m = re.search(rx, text, re.IGNORECASE | re.MULTILINE)
    return m.group(0).strip()[:160] if m else ""


def _ip_protocols(out: str) -> dict[str, tuple[S, str]]:
    res: dict[str, tuple[S, str]] = {}
    any_proto = False
    for cap, rx in (("ospf", r'Routing Protocol is "ospf \d+"'),
                    ("bgp", r'Routing Protocol is "bgp \d+'),
                    ("eigrp", r'Routing Protocol is "eigrp \d+"'),
                    ("isis", r'Routing Protocol is "isis')):
        ev = _line(out, rx)
        # absence is not proof: instances that live only in a VRF are listed by
        # "show ip protocols vrf X", which is not read here
        res[cap] = (S.ENABLED, ev) if ev else (
            S.UNKNOWN, "not in show ip protocols (global table only; VRFs not checked)")
        any_proto = any_proto or bool(ev)
    if any_proto:
        res["routing"] = (S.ENABLED, "dynamic routing protocol running")
    return res


def _show_switch(out: str) -> dict[str, tuple[S, str]]:
    from ..discovery.identity import stack_members

    n = stack_members(out)
    if n is None:
        return {"stackwise": (S.UNKNOWN, "show switch output not recognized")}
    if n > 1:
        return {"stackwise": (S.ENABLED, f"{n} stack members")}
    return {"stackwise": (S.NOT_CONFIGURED, "single member")}


def _svl(out: str) -> dict[str, tuple[S, str]]:
    m = re.search(r"Stackwise Virtual\s*:\s*(Enabled|Disabled)", out, re.IGNORECASE)
    if not m:
        return {"stackwise_virtual": (S.NOT_CONFIGURED, "no StackWise Virtual configuration")}
    state = S.ENABLED if m.group(1).lower() == "enabled" else S.DISABLED
    return {"stackwise_virtual": (state, m.group(0))}


def _redundancy(out: str) -> dict[str, tuple[S, str]]:
    m = re.search(r"Hardware Mode\s*=\s*(\w+)", out, re.IGNORECASE)
    if not m:
        return {"redundancy": (S.UNKNOWN, "no 'Hardware Mode' line")}
    duplex = m.group(1).lower() == "duplex"
    state = S.ENABLED if duplex else S.NOT_CONFIGURED
    return {"redundancy": (state, m.group(0)), "dual_supervisor": (state, m.group(0))}


def _power_inline(out: str) -> dict[str, tuple[S, str]]:
    if not re.search(r"^\s*Interface\s+Admin\s+Oper", out, re.IGNORECASE | re.MULTILINE):
        return {"poe": (S.UNKNOWN, "show power inline output not recognized")}
    on = re.search(r"^\S+\s+auto\s+on\b", out, re.IGNORECASE | re.MULTILINE)
    return {"poe": (S.ENABLED, on.group(0)) if on else (S.SUPPORTED, "no powered device")}


def _etherchannel(out: str) -> dict[str, tuple[S, str]]:
    m = re.search(r"Number of channel-groups in use:\s*(\d+)", out, re.IGNORECASE)
    if not m:
        return {"etherchannel": (S.UNKNOWN, "output not recognized")}
    n = int(m.group(1))
    res = {"etherchannel": (S.ENABLED if n else S.NOT_CONFIGURED, m.group(0))}
    lacp = re.search(r"^\d+\s+\S+\s+LACP\b", out, re.MULTILINE)
    res["lacp"] = (S.ENABLED, lacp.group(0)) if lacp else (S.NOT_CONFIGURED, "no LACP bundle")
    return res


def _rows(cap: str, header_rx: str) -> Evaluator:
    def ev(out: str) -> dict[str, tuple[S, str]]:
        lines = [ln for ln in out.splitlines() if ln.strip()]
        if not lines:
            return {cap: (S.NOT_CONFIGURED, "empty output")}
        idx = next((i for i, ln in enumerate(lines) if re.search(header_rx, ln, re.I)), None)
        if idx is None:
            return {cap: (S.UNKNOWN, "output not recognized")}
        body = [ln for ln in lines[idx + 1:] if not set(ln.strip()) <= {"-", " "}]
        return {cap: (S.ENABLED, body[0].strip()[:160]) if body
                else (S.NOT_CONFIGURED, "no entries")}
    return ev


def _running_services(out: str) -> dict[str, tuple[S, str]]:
    res: dict[str, tuple[S, str]] = {}
    for cap, rx in (("aaa", r"^aaa new-model"), ("ntp", r"^ntp (server|peer)\b"),
                    ("snmp", r"^snmp-server\b"), ("tacacs", r"^(tacacs server|tacacs-server)"),
                    ("radius", r"^(radius server|radius-server)")):
        ev = _line(out, rx)
        # evidence lines may hold keys: keep the keyword only
        res[cap] = (S.ENABLED, ev.split()[0] + " ...") if ev else (
            S.NOT_CONFIGURED, "not in running-config")
    return res


_NXOS_FEATURES = {"bgp": "bgp", "ospf": "ospf", "eigrp": "eigrp", "isis": "isis",
                  "hsrp_engine": "hsrp", "vrrp": "vrrp", "vpc": "vpc", "lacp": "lacp",
                  "nve": "nve", "tacacs": "tacacs", "pim": "pim", "nv overlay": "nve",
                  "interface-vlan": "vlan", "fex": "fex"}


def _show_feature(out: str) -> dict[str, tuple[S, str]]:
    res: dict[str, tuple[S, str]] = {}
    for m in re.finditer(r"^(\S+(?: overlay)?)\s+\d+\s+(enabled|disabled)", out,
                         re.IGNORECASE | re.MULTILINE):
        cap = _NXOS_FEATURES.get(m.group(1).lower())
        if cap is None:
            continue
        state = S.ENABLED if m.group(2).lower() == "enabled" else S.DISABLED
        if res.get(cap, (None,))[0] is not S.ENABLED:  # several instances: any enabled
            res[cap] = (state, " ".join(m.group(0).split()))
    if res.get("nve", (None,))[0] is S.ENABLED:
        res["vxlan"] = (S.ENABLED, "feature nve enabled")
    elif "nve" in res:
        res["vxlan"] = (S.DISABLED, "feature nve disabled")
    if any(res.get(p, (None,))[0] is S.ENABLED for p in ("bgp", "ospf", "eigrp", "isis")):
        res["routing"] = (S.ENABLED, "routing feature enabled")
    return res


def _eos_mlag(out: str) -> dict[str, tuple[S, str]]:
    m = re.search(r"^\s*state\s*:\s*(\w+)", out, re.IGNORECASE | re.MULTILINE)
    if not m:
        return {"mlag": (S.UNKNOWN, "output not recognized")}
    word = m.group(1).lower()
    state = {"active": S.ENABLED, "disabled": S.DISABLED}.get(word, S.NOT_CONFIGURED)
    return {"mlag": (state, " ".join(m.group(0).split()))}


def _eos_bgp(out: str) -> dict[str, tuple[S, str]]:
    if re.search(r"BGP summary information", out, re.IGNORECASE):
        return {"bgp": (S.ENABLED, _line(out, r"BGP summary information.*"))}
    if re.search(r"BGP (inactive|is not running)", out, re.IGNORECASE):
        return {"bgp": (S.NOT_CONFIGURED, _line(out, r"BGP (inactive|is not running).*"))}
    return {"bgp": (S.UNKNOWN, "output not recognized")}


def _f5_provision(out: str) -> dict[str, tuple[S, str]]:
    res: dict[str, tuple[S, str]] = {}
    for module, caps in (("ltm", ("ltm",)), ("gtm", ("gslb", "bigip_dns")),
                         ("dns", ("bigip_dns",))):
        m = re.search(rf"sys provision {module} \{{(.*?)\}}", out, re.DOTALL)
        if not m:
            continue
        level = re.search(r"level\s+(\w+)", m.group(1))
        enabled = bool(level and level.group(1).lower() != "none")
        for cap in caps:
            if res.get(cap, (None,))[0] is S.ENABLED:
                continue
            res[cap] = (S.ENABLED, f"sys provision {module} level {level.group(1)}") \
                if enabled and level else (S.NOT_CONFIGURED, f"{module} not provisioned")
    return res


CISCO_IOS = ("ios", "iosxe")

RULES: tuple[DetectionRule, ...] = (
    DetectionRule(CISCO_IOS, "show ip protocols", _ip_protocols,
                  ("ospf", "bgp", "eigrp", "isis", "routing")),
    DetectionRule(("iosxe",), "show switch", _show_switch, ("stackwise",)),
    DetectionRule(("iosxe",), "show stackwise-virtual", _svl, ("stackwise_virtual",)),
    DetectionRule(CISCO_IOS, "show redundancy", _redundancy, ("redundancy", "dual_supervisor")),
    DetectionRule(CISCO_IOS, "show power inline", _power_inline, ("poe",)),
    DetectionRule(CISCO_IOS, "show etherchannel summary", _etherchannel,
                  ("etherchannel", "lacp")),
    DetectionRule(CISCO_IOS, "show standby brief", _rows("hsrp", r"Interface\s+Grp"),
                  ("hsrp",), when_rejected=S.NOT_CONFIGURED),
    DetectionRule(CISCO_IOS, "show vrrp brief", _rows("vrrp", r"Interface\s+Grp"),
                  ("vrrp",), when_rejected=S.NOT_CONFIGURED),
    DetectionRule(CISCO_IOS, "show vrf", _rows("vrf", r"^\s*Name\s+Default RD"), ("vrf",),
                  when_rejected=S.UNKNOWN),
    DetectionRule(CISCO_IOS, "show running-config | include ^aaa new-model|^ntp |"
                             "^snmp-server|^tacacs|^radius", _running_services,
                  ("aaa", "ntp", "snmp", "tacacs", "radius"), when_rejected=S.UNKNOWN),
    DetectionRule(("nxos",), "show feature", _show_feature,
                  ("bgp", "ospf", "eigrp", "isis", "hsrp", "vrrp", "vpc", "lacp", "nve",
                   "vxlan", "tacacs"), when_rejected=S.DETECTION_FAILED),
    DetectionRule(("eos",), "show mlag", _eos_mlag, ("mlag",)),
    DetectionRule(("eos",), "show ip bgp summary", _eos_bgp, ("bgp",),
                  when_rejected=S.NOT_CONFIGURED),
    DetectionRule(("f5",), "tmsh list sys provision", _f5_provision,
                  ("ltm", "gslb", "bigip_dns"), when_rejected=S.DETECTION_FAILED),
)


def rules_for(platform: str) -> list[DetectionRule]:
    return [r for r in RULES if platform in r.platforms]


__all__ = ["CAPABILITIES", "NOT_APPLICABLE", "RULES", "UNCERTAIN", "Capability",
           "CapabilityState", "DetectionRule", "rules_for"]

"""Device Capability Engine: hardware, software and operational capabilities.

::

    caps = detect_capabilities("iosxe", identity, run=device.execute)
    caps["stackwise"].state      # ENABLED / NOT_CONFIGURED / UNSUPPORTED / ...

Hardware facts come from the model family, software facts from the platform,
operational facts from read-only commands (:data:`~.registry.RULES`). Nothing
is assumed: not every Nexus runs vPC, not every Catalyst 9300 is stacked, not
every BIG-IP has LTM and DNS provisioned.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from typing import Any

from ..status import classify_cli_error
from .hardware import family_rule
from .registry import Capability, CapabilityState, rules_for

log = logging.getLogger(__name__)
S = CapabilityState

#: platform -> capabilities the OS itself supports (software level)
SOFTWARE: dict[str, frozenset[str]] = {
    "iosxe": frozenset({"routing", "switching", "ospf", "bgp", "eigrp", "isis", "hsrp", "vrrp",
                        "glbp", "vrf", "etherchannel", "lacp", "stp", "vlan", "trunk", "ntp",
                        "aaa", "tacacs", "radius", "snmp"}),
    "ios": frozenset({"routing", "switching", "ospf", "bgp", "eigrp", "hsrp", "vrrp", "glbp",
                      "vrf", "etherchannel", "lacp", "stp", "vlan", "trunk", "ntp", "aaa",
                      "tacacs", "radius", "snmp"}),
    "nxos": frozenset({"routing", "switching", "ospf", "bgp", "eigrp", "isis", "hsrp", "vrrp",
                       "vrf", "vpc", "vxlan", "evpn", "nve", "fex", "etherchannel", "lacp",
                       "stp", "vlan", "trunk", "ntp", "aaa", "tacacs", "radius", "snmp"}),
    "eos": frozenset({"routing", "switching", "ospf", "bgp", "isis", "vrrp", "vrf", "mlag",
                      "vxlan", "evpn", "etherchannel", "lacp", "stp", "vlan", "trunk", "ntp",
                      "aaa", "tacacs", "radius", "snmp"}),
    "f5": frozenset({"ltm", "gslb", "bigip_dns", "vlan", "ntp", "snmp"}),
}
#: capabilities that exist only on some platforms (absent elsewhere = UNSUPPORTED)
PLATFORM_ONLY: dict[str, frozenset[str]] = {
    "vpc": frozenset({"nxos"}), "fex": frozenset({"nxos"}), "mlag": frozenset({"eos"}),
    "stackwise": frozenset({"iosxe", "ios"}), "stackwise_virtual": frozenset({"iosxe"}),
    "ltm": frozenset({"f5"}), "gslb": frozenset({"f5"}), "bigip_dns": frozenset({"f5"}),
}


def _baseline(platform: str, identity: Any) -> dict[str, Capability]:
    caps: dict[str, Capability] = {}
    for cap, plats in PLATFORM_ONLY.items():
        if platform not in plats:
            caps[cap] = Capability(cap, S.UNSUPPORTED, "software",
                                   "platform registry", f"not available on {platform}")
    for cap in SOFTWARE.get(platform, frozenset()):
        caps[cap] = Capability(cap, S.SUPPORTED, "software", "platform registry",
                               f"supported by {platform}")
    model = getattr(identity, "model", None) or getattr(identity, "chassis", None)
    rule = family_rule(model)
    if rule is not None:
        src = f"model {model}"
        if "stackwise" not in caps or caps["stackwise"].state is not S.UNSUPPORTED:
            caps["stackwise"] = Capability(
                "stackwise", S.SUPPORTED if rule.stackable else S.UNSUPPORTED, "hardware", src,
                f"{rule.family} {'is' if rule.stackable else 'is not'} stackable")
        caps["modular_hardware"] = Capability(
            "modular_hardware", S.ENABLED if rule.modular else S.UNSUPPORTED, "hardware", src,
            f"{rule.family} {'is' if rule.modular else 'is not'} a modular chassis")
        caps["chassis"] = Capability("chassis", caps["modular_hardware"].state, "hardware",
                                     src, caps["modular_hardware"].evidence)
    return caps


def detect_capabilities(platform: str | None, identity: Any = None, *,
                        run: Callable[[str], str] | None = None,
                        outputs: dict[str, str] | None = None) -> dict[str, Capability]:
    """Capabilities of a device.

    ``run(command)`` executes a read-only command (``Device.execute``); when it
    is None only hardware/software facts are returned. Raw outputs are added to
    ``outputs`` (command -> text) as evidence.
    """
    if platform is None:
        return {}
    caps = _baseline(platform, identity)
    if run is None:
        return caps
    for rule in rules_for(platform):
        if all(caps.get(a) and caps[a].state is S.UNSUPPORTED and caps[a].level == "hardware"
               for a in rule.answers):
            continue  # the hardware cannot do it: no need to ask
        try:
            out = run(rule.command)
        except Exception as exc:
            log.info("capability command %r failed: %s", rule.command, exc)
            for cap in rule.answers:
                if caps.get(cap) is None or caps[cap].level != "hardware" or \
                        caps[cap].state is not S.UNSUPPORTED:
                    caps[cap] = Capability(cap, S.DETECTION_FAILED, "operational",
                                           rule.command, f"{type(exc).__name__}: {exc}")
            continue
        if outputs is not None:
            outputs[rule.command] = out
        rejected = classify_cli_error(out)
        if rejected is not None:
            state = rule.when_rejected
            if rejected.value in ("AUTHORIZATION_ERROR", "PRIVILEGE_ERROR"):
                state = S.DETECTION_FAILED  # refused for us, not unsupported
            for cap in rule.answers:
                caps[cap] = Capability(cap, state, "operational", rule.command,
                                       f"command rejected ({rejected.value})")
            continue
        for cap, (state, evidence) in rule.evaluate(out).items():
            caps[cap] = Capability(cap, state, "operational", rule.command, evidence)
    return caps


def as_states(caps: Mapping[str, Capability | dict[str, Any] | str]) -> dict[str, CapabilityState]:
    out: dict[str, CapabilityState] = {}
    for name, cap in caps.items():
        if isinstance(cap, Capability):
            out[name] = cap.state
        else:
            out[name] = Capability.from_dict(name, cap).state
    return out


__all__ = ["PLATFORM_ONLY", "SOFTWARE", "as_states", "detect_capabilities"]

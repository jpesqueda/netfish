"""Feature ``ospf``: adyacencias OSPF por VRF e interfaz.

Modelo normalizado::

    {"default": {"interfaces": {"GigabitEthernet1": {"neighbors": {
        "2.2.2.2": {"state": "full", "role": "dr", "address": "10.0.0.2",
                    "priority": 1}}}}}}

El dead time y el uptime no se guardan: cambian en cada lectura.
"""

from __future__ import annotations

from typing import Any

from ._normalize import clean, ospf_state
from .base import Feature, register_feature


@register_feature
class Ospf(Feature):
    name = "ospf"
    commands = {
        "iosxe": ("show ip ospf neighbor",),
        "ios": ("show ip ospf neighbor",),
        "eos": ("show ip ospf neighbor",),
        "nxos": ("show ip ospf neighbors vrf all",),  # parser de Genie
    }

    def build(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        data = next(iter(parsed.values()))
        out: dict[str, Any] = {}
        if "vrf" in data:
            for vrf_name, vrf in data["vrf"].items():
                intfs: dict[str, Any] = {}
                if "interfaces" in vrf:  # EOS
                    intfs = vrf["interfaces"]
                else:  # NX-OS (Genie): vrf -> address_family -> instance -> interfaces
                    for af in (vrf.get("address_family") or {}).values():
                        for inst in (af.get("instance") or {}).values():
                            intfs.update(inst.get("interfaces") or {})
                out[vrf_name] = _interfaces(intfs)
        else:  # IOS-XE: sin VRF en la salida
            out["default"] = _interfaces(data.get("interfaces") or {})
        return out


def _interfaces(intfs: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for name, intf in intfs.items():
        neighbors = {}
        for rid, n in (intf.get("neighbors") or {}).items():
            state, role = ospf_state(n.get("state", ""))
            neighbors[rid] = clean({"state": state, "role": role,
                                    "address": n.get("address"),
                                    "priority": n.get("priority")})
        result[name] = {"neighbors": neighbors}
    return {"interfaces": result}

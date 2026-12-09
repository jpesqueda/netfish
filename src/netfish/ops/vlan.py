"""Feature ``vlan``: VLANs, su estado y puertos asignados.

Modelo normalizado::

    {"10": {"name": "USERS", "state": "active",
            "interfaces": ["Gi1/0/10", "Gi1/0/11"]}}
"""

from __future__ import annotations

from typing import Any

from .base import Feature, register_feature


@register_feature
class Vlan(Feature):
    name = "vlan"
    commands = {
        "iosxe": ("show vlan brief",),
        "ios": ("show vlan brief",),
        "eos": ("show vlan",),
        "nxos": ("show vlan",),  # parser de Genie
    }

    def build(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        data = next(iter(parsed.values()))
        out: dict[str, Any] = {}
        if "vlans" in data:  # NX-OS (Genie)
            for vid, v in data["vlans"].items():
                out[str(vid)] = {"name": v.get("name"), "state": v.get("state"),
                                 "interfaces": sorted(v.get("interfaces") or [])}
        else:  # IOS-XE / EOS: {"vlan": {"vlan10": {...}}}
            for key, v in (data.get("vlan") or {}).items():
                out[key.removeprefix("vlan")] = {
                    "name": v.get("vlan_name"),
                    "state": v.get("vlan_status"),
                    "interfaces": sorted(v.get("vlan_port") or []),
                }
        return dict(sorted(out.items(), key=lambda kv: int(kv[0]) if kv[0].isdigit() else 0))

"""Feature ``bgp``: vecinos BGP por VRF.

Modelo normalizado::

    {"router_id": "1.1.1.1", "local_as": 65001,
     "vrf": {"default": {"neighbors": {
         "10.0.0.2": {"remote_as": 65002, "state": "established",
                      "prefixes_received": 3, "up_down": "01:45:10"}}}}}

``up_down`` se ignora por defecto al comparar.
"""

from __future__ import annotations

from typing import Any

from ._normalize import as_int, bgp_state, clean
from .base import Feature, register_feature


@register_feature
class Bgp(Feature):
    name = "bgp"
    commands = {
        "iosxe": ("show ip bgp summary",),
        "ios": ("show ip bgp summary",),
        "eos": ("show ip bgp summary",),
        "nxos": ("show bgp vrf all all summary",),  # parser de Genie
    }
    diff_exclude = ("*.up_down",)

    def _genie_shape(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        """IOS-XE (nativo o Genie) y NX-OS (Genie)."""
        data = next(iter(parsed.values()))
        info: dict[str, Any] = {"vrf": {}}
        for vrf_name, vrf in (data.get("vrf") or {}).items():
            neighbors: dict[str, Any] = {}
            for ip, nbr in (vrf.get("neighbor") or {}).items():
                for af_name, af in (nbr.get("address_family") or {}).items():
                    info.setdefault("router_id", af.get("route_identifier"))
                    info.setdefault("local_as", af.get("local_as"))
                    state, pfx = bgp_state(af.get("state_pfxrcd", af.get("state", "")))
                    entry = clean({
                        "remote_as": af.get("as"),
                        "state": state,
                        "prefixes_received": pfx,
                        "up_down": af.get("up_down"),
                    })
                    if af_name and af_name != "ipv4 unicast":
                        neighbors.setdefault(ip, {}).setdefault("address_family", {})[
                            af_name] = entry
                    else:
                        neighbors.setdefault(ip, {}).update(entry)
            info["vrf"][vrf_name] = {"neighbors": neighbors}
        if info.get("local_as") is None and "bgp_id" in data:
            info["local_as"] = data["bgp_id"]
        return clean(info)

    build_iosxe = _genie_shape
    build_ios = _genie_shape
    build_nxos = _genie_shape

    def build_eos(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        data = next(iter(parsed.values()))
        info: dict[str, Any] = {"vrf": {}}
        for vrf_name, vrf in (data.get("vrf") or {}).items():
            info.setdefault("router_id", vrf.get("router_id"))
            info.setdefault("local_as", vrf.get("local_as"))
            neighbors = {}
            for ip, nbr in (vrf.get("neighbor") or {}).items():
                state, _ = bgp_state(nbr.get("state", ""))
                neighbors[ip] = clean({
                    "remote_as": nbr.get("remote_as"),
                    "state": state,
                    "prefixes_received": as_int(nbr.get("prefix_received")),
                    "up_down": nbr.get("up_down"),
                })
            info["vrf"][vrf_name] = {"neighbors": neighbors}
        return clean(info)

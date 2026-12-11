"""Arista EOS: ``show ip route``.

Ejemplo de salida::

    VRF: default
    ...
     S        0.0.0.0/0 [1/0] via 10.0.0.254, Ethernet1
     C        10.0.0.0/24 is directly connected, Ethernet1
     B E      172.16.0.0/16 [200/0] via 10.0.0.2, Ethernet1
                                    via 10.0.0.3, Ethernet2

Usa el mismo esquema que el parser de IOS-XE (estilo Genie), así el feature
``routing`` trata ambos igual.
"""

from __future__ import annotations

import re
from typing import Any

from ...base import BaseParser
from ..iosxe.show_ip_route import ShowIpRouteSchema

#: primer token del código de EOS -> protocolo
PROTOCOLS = {
    "C": "connected", "S": "static", "K": "kernel", "O": "ospf", "O3": "ospfv3",
    "B": "bgp", "R": "rip", "I": "isis", "A": "aggregate", "NG": "nexthop-group",
    "V": "vxlan", "DH": "dhcp", "M": "martian", "DP": "dynamic-policy", "L": "leaked",
}

_IP = r"\d+\.\d+\.\d+\.\d+"


class ShowIpRoute(BaseParser):
    os = ("eos", "arista")
    commands = ("show ip route", "show ip route vrf {vrf}")
    schema = ShowIpRouteSchema

    _VRF = re.compile(r"^VRF:\s+(?P<vrf>\S+)")
    _ROUTE = re.compile(
        rf"^(?P<code>[A-Z][A-Z0-9]?(?:\s+(?:I|E|L1|L2|IA|E1|E2|N1|N2|B|O))?\*?)\s+"
        rf"(?P<prefix>{_IP}/\d+)\s*(?P<rest>.*)$"
    )
    _VIA = re.compile(
        rf"^(?:\[(?P<pref>\d+)/(?P<metric>\d+)\]\s+)?via\s+(?P<nh>{_IP})"
        r"(?:,\s*(?P<intf>[^,\s]+))?"
    )
    _CONNECTED = re.compile(r"^is directly connected,\s*(?P<intf>[^,\s]+)")

    def cli(self, output: str, vrf: str = "default", **kwargs: Any) -> dict[str, Any]:
        vrfs: dict[str, dict[str, Any]] = {}
        current_vrf = vrf
        route: dict[str, Any] | None = None
        for raw in output.splitlines():
            line = raw.strip()
            if not line:
                continue
            if m := self._VRF.match(line):
                current_vrf = m.group("vrf")
                continue
            if route is not None and line.startswith(("via ", "[")):
                self._add_rest(route, line)
                continue
            m = self._ROUTE.match(line)
            if not m or m.group("code").split()[0].rstrip("*") not in PROTOCOLS:
                route = None
                continue
            code = " ".join(m.group("code").split())
            route = {
                "route": m.group("prefix"),
                "active": True,
                "source_protocol_codes": code,
                "source_protocol": PROTOCOLS[code.split()[0].rstrip("*")],
                "next_hop": {},
            }
            routes = vrfs.setdefault(current_vrf, {"address_family": {"ipv4": {"routes": {}}}})
            routes["address_family"]["ipv4"]["routes"][m.group("prefix")] = route
            if m.group("rest"):
                self._add_rest(route, m.group("rest").strip())
        return {"vrf": vrfs} if vrfs else {}

    def _add_rest(self, route: dict[str, Any], text: str) -> None:
        if m := self._VIA.match(text):
            if m.group("pref"):
                route["route_preference"] = int(m.group("pref"))
                route["metric"] = int(m.group("metric"))
            hops = route["next_hop"].setdefault("next_hop_list", {})
            idx = len(hops) + 1
            entry: dict[str, Any] = {"index": idx, "next_hop": m.group("nh")}
            if m.group("intf"):
                entry["outgoing_interface"] = m.group("intf")
            hops[str(idx)] = entry
        elif m := self._CONNECTED.match(text):
            intf = m.group("intf")
            route["next_hop"].setdefault("outgoing_interface", {})[intf] = {
                "outgoing_interface": intf}

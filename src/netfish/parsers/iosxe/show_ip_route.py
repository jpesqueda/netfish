"""Cisco IOS / IOS-XE: ``show ip route`` (esquema compatible con Genie).

Ejemplo de salida::

    Gateway of last resort is 10.0.0.254 to network 0.0.0.0

    S*    0.0.0.0/0 [1/0] via 10.0.0.254
          2.0.0.0/32 is subnetted, 1 subnets
    O        2.2.2.2 [110/2] via 10.0.0.2, 01:02:03, GigabitEthernet1
    C        10.0.0.0/24 is directly connected, GigabitEthernet1
    O IA     10.20.0.0/24 [110/3] via 10.0.0.2, 01:02:03, GigabitEthernet1
                          [110/3] via 10.0.0.3, 01:02:03, GigabitEthernet1

Produce el mismo subconjunto de claves que ``genie.libs.parser`` (``vrf`` ->
``address_family`` -> ``ipv4`` -> ``routes``), así un script escrito para
Genie funciona igual.
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ConfigDict

from ...base import BaseParser

#: código de IOS -> protocolo (mismos valores que Genie)
PROTOCOLS = {
    "L": "local", "C": "connected", "S": "static", "R": "rip", "M": "mobile",
    "B": "bgp", "D": "eigrp", "O": "ospf", "i": "isis", "o": "odr",
    "P": "periodic downloaded static route", "H": "nhrp", "l": "lisp",
    "a": "application route", "U": "per-user static route", "m": "omp",
}


class NextHopEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    index: int
    next_hop: str
    updated: str | None = None
    outgoing_interface: str | None = None


class OutgoingInterface(BaseModel):
    model_config = ConfigDict(extra="forbid")

    outgoing_interface: str


class NextHop(BaseModel):
    model_config = ConfigDict(extra="forbid")

    next_hop_list: dict[str, NextHopEntry] | None = None
    outgoing_interface: dict[str, OutgoingInterface] | None = None


class Route(BaseModel):
    model_config = ConfigDict(extra="forbid")

    route: str
    active: bool
    metric: int | None = None
    route_preference: int | None = None
    source_protocol_codes: str
    source_protocol: str
    next_hop: NextHop


class AddressFamily(BaseModel):
    model_config = ConfigDict(extra="forbid")

    routes: dict[str, Route]


class Vrf(BaseModel):
    model_config = ConfigDict(extra="forbid")

    address_family: dict[str, AddressFamily]


class ShowIpRouteSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vrf: dict[str, Vrf]


_IP = r"\d+\.\d+\.\d+\.\d+"
_CODE = r"(?P<code>[A-Za-z]{1,2}[*+%]?(?:\s+(?:IA|N1|N2|E1|E2|L1|L2|su|ia|EX))?[*+%]?)"


class ShowIpRoute(BaseParser):
    os = ("iosxe", "ios")
    commands = ("show ip route", "show ip route vrf {vrf}")
    schema = ShowIpRouteSchema

    _VRF = re.compile(r"^Routing Table:\s+(?P<vrf>\S+)")
    _SUBNETTED = re.compile(rf"^(?P<net>{_IP})/(?P<mask>\d+) is (?:variably )?subnetted")
    _ROUTE = re.compile(rf"^{_CODE}\s+(?P<prefix>{_IP})(?:/(?P<mask>\d+))?\s*(?P<rest>.*)$")
    _VIA = re.compile(
        rf"^\[(?P<pref>\d+)/(?P<metric>\d+)\]\s+via\s+(?P<nh>{_IP})"
        r"(?:,\s*(?P<updated>[0-9:.hmdswy]+))?(?:,\s*(?P<intf>\S+))?\s*$"
    )
    _CONNECTED = re.compile(r"^is directly connected,\s*(?P<intf>\S+)")
    _SUMMARY = re.compile(r"^is a summary,\s*(?P<updated>[0-9:.hmdswy]+),\s*(?P<intf>\S+)")

    def cli(self, output: str, vrf: str = "default", **kwargs: Any) -> dict[str, Any]:
        routes: dict[str, dict[str, Any]] = {}
        result_vrf = vrf
        mask: int | None = None
        current: dict[str, Any] | None = None
        for raw in output.splitlines():
            line = raw.strip()
            if not line:
                continue
            if m := self._VRF.match(line):
                result_vrf = m.group("vrf")
                continue
            if m := self._SUBNETTED.match(line):
                mask = int(m.group("mask"))
                continue
            if raw[:1] == " " and line.startswith("[") and current is not None:
                self._add_rest(current, line)
                continue
            m = self._ROUTE.match(line)
            if not m or m.group("code").split()[0].rstrip("*+%") not in PROTOCOLS:
                current = None
                continue
            bits = m.group("mask")
            if bits is None:
                bits = str(mask if mask is not None else _classful(m.group("prefix")))
            else:
                mask = None if raw[:1] != " " else mask
            prefix = f"{m.group('prefix')}/{bits}"
            code = " ".join(m.group("code").split())
            current = {
                "route": prefix,
                "active": True,
                "source_protocol_codes": code,
                "source_protocol": PROTOCOLS[code.split()[0].rstrip("*+%")],
                "next_hop": {},
            }
            routes[prefix] = current
            if m.group("rest"):
                self._add_rest(current, m.group("rest").strip())
        if not routes:
            return {}
        return {"vrf": {result_vrf: {"address_family": {"ipv4": {"routes": routes}}}}}

    def _add_rest(self, route: dict[str, Any], text: str) -> None:
        if m := self._VIA.match(text):
            route["route_preference"] = int(m.group("pref"))
            route["metric"] = int(m.group("metric"))
            hops = route["next_hop"].setdefault("next_hop_list", {})
            idx = len(hops) + 1
            entry: dict[str, Any] = {"index": idx, "next_hop": m.group("nh")}
            if m.group("updated"):
                entry["updated"] = m.group("updated")
            if m.group("intf"):
                entry["outgoing_interface"] = m.group("intf")
            hops[str(idx)] = entry
        elif m := (self._CONNECTED.match(text) or self._SUMMARY.match(text)):
            intf = m.group("intf")
            route["next_hop"].setdefault("outgoing_interface", {})[intf] = {
                "outgoing_interface": intf}


def _classful(ip: str) -> int:
    first = int(ip.split(".")[0])
    if ip == "0.0.0.0":
        return 0
    return 8 if first < 128 else 16 if first < 192 else 24


__all__ = ["PROTOCOLS", "ShowIpRoute"]

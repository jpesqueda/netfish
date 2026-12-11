"""Cisco IOS / IOS-XE: ``show ip arp`` (esquema compatible con Genie).

Ejemplo de salida::

    Protocol  Address          Age (min)  Hardware Addr   Type   Interface
    Internet  10.0.0.1                -   5254.0012.3456  ARPA   GigabitEthernet1
    Internet  10.0.0.2               12   5254.00ab.cdef  ARPA   GigabitEthernet1
    Internet  10.0.0.3                0   Incomplete      ARPA
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ConfigDict

from ...base import BaseParser


class ArpNeighbor(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ip: str
    link_layer_address: str
    type: str
    origin: str
    age: str
    protocol: str


class ArpIpv4(BaseModel):
    model_config = ConfigDict(extra="forbid")

    neighbors: dict[str, ArpNeighbor]


class ArpInterface(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ipv4: ArpIpv4


class StaticEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ip_address: str
    mac_address: str
    encap_type: str
    age: str
    protocol: str


class ShowIpArpSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    interfaces: dict[str, ArpInterface] | None = None
    global_static_table: dict[str, StaticEntry] | None = None


class ShowIpArp(BaseParser):
    os = ("iosxe", "ios")
    commands = ("show ip arp", "show ip arp vrf {vrf}")
    schema = ShowIpArpSchema

    _ROW = re.compile(
        r"^(?P<proto>\S+)\s+(?P<ip>\d+\.\d+\.\d+\.\d+)\s+(?P<age>\S+)\s+(?P<mac>\S+)\s+"
        r"(?P<type>\S+)(?:\s+(?P<intf>\S+))?\s*$"
    )

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for line in output.splitlines():
            m = self._ROW.match(line.strip())
            if not m or m.group("proto") == "Protocol":
                continue
            g = m.groupdict()
            if g["intf"]:
                intf = result.setdefault("interfaces", {}).setdefault(
                    g["intf"], {"ipv4": {"neighbors": {}}})
                intf["ipv4"]["neighbors"][g["ip"]] = {
                    "ip": g["ip"],
                    "link_layer_address": g["mac"],
                    "type": g["type"],
                    "origin": "static" if g["age"] == "-" else "dynamic",
                    "age": g["age"],
                    "protocol": g["proto"],
                }
            else:
                result.setdefault("global_static_table", {})[g["ip"]] = {
                    "ip_address": g["ip"],
                    "mac_address": g["mac"],
                    "encap_type": g["type"],
                    "age": g["age"],
                    "protocol": g["proto"],
                }
        return result

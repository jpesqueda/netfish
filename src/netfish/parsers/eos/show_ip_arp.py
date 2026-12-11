"""Arista EOS: ``show ip arp``.

Ejemplo de salida::

    Address         Age (sec)  Hardware Addr   Interface
    10.0.0.2          0:01:12  5254.00ab.cdef  Ethernet1
    10.10.10.5        0:00:10  5254.0011.2233  Vlan10, Ethernet3
    10.0.0.9              N/A  5254.0044.5566  Ethernet1
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ConfigDict

from ...base import BaseParser


class EosArpEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    age: str
    mac_address: str
    interface: str
    port: str | None = None


class EosShowIpArpSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ipv4: dict[str, EosArpEntry]


class ShowIpArp(BaseParser):
    os = ("eos", "arista")
    commands = ("show ip arp", "show ip arp vrf {vrf}", "show arp")
    schema = EosShowIpArpSchema

    _ROW = re.compile(
        r"^(?P<ip>\d+\.\d+\.\d+\.\d+)\s+(?P<age>\S+)\s+(?P<mac>[\da-fA-F.:-]+)\s+"
        r"(?P<intf>[^,\s]+)(?:,\s*(?P<port>\S+))?\s*$"
    )

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        entries: dict[str, dict[str, Any]] = {}
        for line in output.splitlines():
            m = self._ROW.match(line.strip())
            if not m:
                continue
            entry: dict[str, Any] = {"age": m.group("age"), "mac_address": m.group("mac"),
                                     "interface": m.group("intf")}
            if m.group("port"):
                entry["port"] = m.group("port")
            entries[m.group("ip")] = entry
        return {"ipv4": entries} if entries else {}

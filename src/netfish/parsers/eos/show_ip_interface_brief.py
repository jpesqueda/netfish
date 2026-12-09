"""Arista EOS: ``show ip interface brief``.

Ejemplo de salida::

                                                                                  Address
    Interface         IP Address            Status       Protocol            MTU    Owner
    ----------------- --------------------- ------------ -------------- ---------- -------
    Ethernet1         10.1.1.1/31           up           up                 1500
    Vlan10            unassigned            admin down   down               1500
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ConfigDict

from ...base import BaseParser


class EosInterfaceBriefEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ip_address: str
    status: str
    protocol: str
    mtu: int | None = None
    owner: str | None = None


class EosShowIpInterfaceBriefSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    interface: dict[str, EosInterfaceBriefEntry]


class ShowIpInterfaceBrief(BaseParser):
    os = ("eos", "arista")
    commands = ("show ip interface brief",)
    schema = EosShowIpInterfaceBriefSchema

    _ROW = re.compile(
        r"^(?P<intf>[A-Za-z][\w/.:-]*)\s+"
        r"(?P<ip>unassigned|\d+\.\d+\.\d+\.\d+(?:/\d+)?)\s+"
        r"(?P<status>admin down|up|down|lowerlayerdown|notpresent|disabled)\s+"
        r"(?P<proto>up|down|lowerlayerdown|notpresent|dormant)\s*"
        r"(?P<mtu>\d+)?\s*(?P<owner>\S+)?\s*$",
        re.IGNORECASE,
    )

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        interfaces: dict[str, dict[str, Any]] = {}
        for line in output.splitlines():
            m = self._ROW.match(line.strip())
            if not m or m.group("intf").lower() == "interface":
                continue
            entry: dict[str, Any] = {
                "ip_address": m.group("ip"),
                "status": m.group("status").lower(),
                "protocol": m.group("proto").lower(),
            }
            if m.group("mtu"):
                entry["mtu"] = int(m.group("mtu"))
            if m.group("owner"):
                entry["owner"] = m.group("owner")
            interfaces[m.group("intf")] = entry
        return {"interface": interfaces} if interfaces else {}

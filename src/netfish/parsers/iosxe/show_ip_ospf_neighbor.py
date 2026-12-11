"""Cisco IOS / IOS-XE: ``show ip ospf neighbor`` (esquema compatible con Genie).

Ejemplo de salida::

    Neighbor ID     Pri   State           Dead Time   Address         Interface
    2.2.2.2           1   FULL/DR         00:00:36    10.0.0.2        GigabitEthernet1
    4.4.4.4           0   FULL/  -        00:00:39    10.1.0.2        GigabitEthernet2
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ConfigDict

from ...base import BaseParser


class OspfNeighbor(BaseModel):
    model_config = ConfigDict(extra="forbid")

    priority: int
    state: str
    dead_time: str
    address: str


class OspfInterface(BaseModel):
    model_config = ConfigDict(extra="forbid")

    neighbors: dict[str, OspfNeighbor]


class ShowIpOspfNeighborSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    interfaces: dict[str, OspfInterface]


class ShowIpOspfNeighbor(BaseParser):
    os = ("iosxe", "ios")
    commands = ("show ip ospf neighbor",)
    schema = ShowIpOspfNeighborSchema

    _ROW = re.compile(
        r"^(?P<rid>\d+\.\d+\.\d+\.\d+)\s+(?P<pri>\d+)\s+(?P<state>\S+/\s*\S+|\S+)\s+"
        r"(?P<dead>\S+)\s+(?P<addr>\d+\.\d+\.\d+\.\d+)\s+(?P<intf>\S+)\s*$"
    )

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        interfaces: dict[str, dict[str, Any]] = {}
        for line in output.splitlines():
            m = self._ROW.match(line.strip())
            if not m:
                continue
            intf = interfaces.setdefault(m.group("intf"), {"neighbors": {}})
            intf["neighbors"][m.group("rid")] = {
                "priority": int(m.group("pri")),
                "state": m.group("state"),
                "dead_time": m.group("dead"),
                "address": m.group("addr"),
            }
        return {"interfaces": interfaces} if interfaces else {}

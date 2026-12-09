"""Arista EOS: ``show ip ospf neighbor``.

Ejemplo de salida::

    Neighbor ID     Instance VRF      Pri State          Dead Time   Address         Interface
    2.2.2.2         1        default  1   FULL/DR        00:00:35    10.0.0.2        Ethernet1
    3.3.3.3         1        default  0   FULL           00:00:33    10.1.0.2        Ethernet2
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ConfigDict

from ...base import BaseParser


class EosOspfNeighbor(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instance: int
    priority: int
    state: str
    dead_time: str
    address: str


class EosOspfInterface(BaseModel):
    model_config = ConfigDict(extra="forbid")

    neighbors: dict[str, EosOspfNeighbor]


class EosOspfVrf(BaseModel):
    model_config = ConfigDict(extra="forbid")

    interfaces: dict[str, EosOspfInterface]


class EosShowIpOspfNeighborSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vrf: dict[str, EosOspfVrf]


class ShowIpOspfNeighbor(BaseParser):
    os = ("eos", "arista")
    commands = ("show ip ospf neighbor", "show ip ospf neighbor vrf {vrf}")
    schema = EosShowIpOspfNeighborSchema

    _ROW = re.compile(
        r"^(?P<rid>\d+\.\d+\.\d+\.\d+)\s+(?P<inst>\d+)\s+(?P<vrf>\S+)\s+(?P<pri>\d+)\s+"
        r"(?P<state>\S+)\s+(?P<dead>\S+)\s+(?P<addr>\d+\.\d+\.\d+\.\d+)\s+(?P<intf>\S+)\s*$"
    )

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        vrfs: dict[str, dict[str, Any]] = {}
        for line in output.splitlines():
            m = self._ROW.match(line.strip())
            if not m:
                continue
            intfs = vrfs.setdefault(m.group("vrf"), {"interfaces": {}})["interfaces"]
            intf = intfs.setdefault(m.group("intf"), {"neighbors": {}})
            intf["neighbors"][m.group("rid")] = {
                "instance": int(m.group("inst")),
                "priority": int(m.group("pri")),
                "state": m.group("state"),
                "dead_time": m.group("dead"),
                "address": m.group("addr"),
            }
        return {"vrf": vrfs} if vrfs else {}

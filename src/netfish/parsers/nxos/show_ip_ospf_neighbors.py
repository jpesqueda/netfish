"""Cisco NX-OS: ``show ip ospf neighbors [vrf all]``.

::

     OSPF Process ID 1 VRF default
     Total number of neighbors: 2
     Neighbor ID     Pri State            Up Time  Address         Interface
     2.2.2.2           1 FULL/DR          01:02:03 10.0.0.2        Eth1/1
     3.3.3.3           1 FULL/ -          01:02:03 10.0.0.3        Eth1/2
"""

from __future__ import annotations

import re
from typing import Any

from ...base import BaseParser
from ._common import intf_name

_PROC = re.compile(r"^OSPF Process ID (?P<pid>\S+) VRF (?P<vrf>\S+)", re.IGNORECASE)
_TOTAL = re.compile(r"^Total number of neighbors:\s*(\d+)", re.IGNORECASE)
_ROW = re.compile(r"^(?P<rid>\d+\.\d+\.\d+\.\d+)\s+(?P<pri>\d+)\s+"
                  r"(?P<state>[A-Za-z-]+(?:/\s*\S+)?)\s+(?P<up>\S+)\s+"
                  r"(?P<addr>\d+\.\d+\.\d+\.\d+)\s+(?P<intf>\S+)\s*$")


class ShowIpOspfNeighbors(BaseParser):
    os = ("nxos",)
    commands = ("show ip ospf neighbors", "show ip ospf neighbors vrf {vrf}",
                "show ip ospf neighbor", "show ip ospf neighbor vrf {vrf}")

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        vrfs: dict[str, Any] = {}
        inst: dict[str, Any] | None = None
        for line in output.splitlines():
            line = line.strip()
            m = _PROC.match(line)
            if m:
                inst = vrfs.setdefault(m["vrf"], {"address_family": {"ipv4": {"instance": {}}}})[
                    "address_family"]["ipv4"]["instance"].setdefault(m["pid"], {})
                continue
            m = _TOTAL.match(line)
            if m and inst is not None:
                inst["total_neighbors"] = int(m.group(1))
                continue
            m = _ROW.match(line)
            if m and inst is not None:
                intf = intf_name(m["intf"])
                inst.setdefault("interfaces", {}).setdefault(intf, {"neighbors": {}})[
                    "neighbors"][m["rid"]] = {
                    "neighbor_router_id": m["rid"], "priority": int(m["pri"]),
                    "state": m["state"], "up_time": m["up"], "address": m["addr"]}
        return {"vrf": vrfs} if vrfs else {}

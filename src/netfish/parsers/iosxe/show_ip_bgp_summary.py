"""Cisco IOS / IOS-XE: ``show ip bgp summary`` (subconjunto del esquema Genie).

Ejemplo de salida::

    BGP router identifier 1.1.1.1, local AS number 65001
    BGP table version is 12, main routing table version 12
    ...
    Neighbor        V           AS MsgRcvd MsgSent   TblVer  InQ OutQ Up/Down  State/PfxRcd
    10.0.0.2        4        65002     120     118       12    0    0 01:45:10        3
    10.0.0.3        4        65003       0       0        1    0    0 never    Idle
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ConfigDict

from ...base import BaseParser


class NeighborAf(BaseModel):
    version: int
    # ``as`` es palabra reservada en Python: se usa un alias.
    as_: int | str = 0
    msg_rcvd: int
    msg_sent: int
    tbl_ver: int
    input_queue: int
    output_queue: int
    up_down: str
    state_pfxrcd: str
    route_identifier: str | None = None
    local_as: int | None = None
    bgp_table_version: int | None = None
    routing_table_version: int | None = None

    model_config = ConfigDict(extra="forbid", populate_by_name=True,
                              alias_generator=lambda n: "as" if n == "as_" else n,
                              serialize_by_alias=True)


class Neighbor(BaseModel):
    model_config = ConfigDict(extra="forbid")

    address_family: dict[str, NeighborAf]


class Vrf(BaseModel):
    model_config = ConfigDict(extra="forbid")

    neighbor: dict[str, Neighbor]


class ShowIpBgpSummarySchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bgp_id: int
    vrf: dict[str, Vrf]


class ShowIpBgpSummary(BaseParser):
    os = ("iosxe", "ios")
    commands = (
        "show ip bgp summary",
        "show bgp summary",
        "show bgp ipv4 unicast summary",
        "show ip bgp vpnv4 vrf {vrf} summary",
    )
    schema = ShowIpBgpSummarySchema

    _RID = re.compile(r"^BGP router identifier (?P<rid>\S+), local AS number (?P<asn>[\d.]+)")
    _TBL = re.compile(r"^BGP table version is (?P<tbl>\d+), main routing table version (?P<rt>\d+)")
    _NBR = re.compile(
        r"^(?P<nbr>[\da-fA-F.:]+)\s+(?P<v>\d)\s+(?P<asn>[\d.]+)\s+(?P<rcvd>\d+)\s+(?P<sent>\d+)\s+"
        r"(?P<tblver>\d+)\s+(?P<inq>\d+)\s+(?P<outq>\d+)\s+(?P<updown>\S+)\s+(?P<state>.+?)\s*$"
    )
    _NBR_ONLY = re.compile(r"^(?P<nbr>[\da-fA-F.:]+)$")

    def cli(self, output: str, vrf: str = "default", **kwargs: Any) -> dict[str, Any]:
        common: dict[str, Any] = {}
        local_as: int | str | None = None
        neighbors: dict[str, Any] = {}
        pending: str | None = None  # IPv6 largas parten la fila en dos líneas
        for raw in output.splitlines():
            line = raw.strip()
            if not line:
                continue
            if m := self._RID.match(line):
                local_as = _asn(m.group("asn"))
                common["route_identifier"] = m.group("rid")
                common["local_as"] = local_as
                continue
            if m := self._TBL.match(line):
                common["bgp_table_version"] = int(m.group("tbl"))
                common["routing_table_version"] = int(m.group("rt"))
                continue
            if pending and raw[:1] == " ":
                line = f"{pending} {line}"
            pending = None
            if m := self._NBR.match(line):
                neighbors[m.group("nbr")] = {"address_family": {"": {
                    "version": int(m.group("v")),
                    "as": _asn(m.group("asn")),
                    "msg_rcvd": int(m.group("rcvd")),
                    "msg_sent": int(m.group("sent")),
                    "tbl_ver": int(m.group("tblver")),
                    "input_queue": int(m.group("inq")),
                    "output_queue": int(m.group("outq")),
                    "up_down": m.group("updown"),
                    "state_pfxrcd": m.group("state"),
                }}}
            elif self._NBR_ONLY.match(line) and ":" in line:
                pending = line
        if not neighbors or local_as is None:
            return {}
        for n in neighbors.values():
            n["address_family"][""].update(common)
        return {"bgp_id": local_as, "vrf": {vrf: {"neighbor": neighbors}}}


def _asn(text: str) -> int | str:
    """``65001`` -> 65001; formato asdot ``1.10`` se deja como texto."""
    return int(text) if text.isdigit() else text

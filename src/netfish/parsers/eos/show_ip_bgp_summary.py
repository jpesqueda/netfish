"""Arista EOS: ``show ip bgp summary``.

Ejemplo de salida::

    BGP summary information for VRF default
    Router identifier 10.0.0.10, local AS number 65010
      Neighbor         V  AS      MsgRcvd   MsgSent  InQ OutQ  Up/Down State   PfxRcd PfxAcc
      10.0.0.2         4  65002       120       118    0    0 01:45:10 Estab   3      3
      10.0.0.5         4  65005         0         0    0    0 00:05:00 Active
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ConfigDict

from ...base import BaseParser


class EosBgpNeighbor(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int
    remote_as: int | str
    msg_rcvd: int
    msg_sent: int
    input_queue: int
    output_queue: int
    up_down: str
    state: str
    prefix_received: int | None = None
    prefix_accepted: int | None = None


class EosBgpVrf(BaseModel):
    model_config = ConfigDict(extra="forbid")

    router_id: str
    local_as: int | str
    neighbor: dict[str, EosBgpNeighbor]


class EosShowIpBgpSummarySchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vrf: dict[str, EosBgpVrf]


class ShowIpBgpSummary(BaseParser):
    os = ("eos", "arista")
    commands = ("show ip bgp summary", "show ip bgp summary vrf {vrf}", "show bgp summary")
    schema = EosShowIpBgpSummarySchema

    _VRF = re.compile(r"^BGP summary information for VRF (?P<vrf>\S+)")
    _RID = re.compile(r"^Router identifier (?P<rid>\S+), local AS number (?P<asn>[\d.]+)")
    _NBR = re.compile(
        r"^(?P<nbr>[\da-fA-F.:]+)\s+(?P<v>\d)\s+(?P<asn>[\d.]+)\s+(?P<rcvd>\d+)\s+(?P<sent>\d+)\s+"
        r"(?P<inq>\d+)\s+(?P<outq>\d+)\s+(?P<updown>\S+)\s+(?P<state>\S+)"
        r"(?:\s+(?P<pfxrcd>\d+))?(?:\s+(?P<pfxacc>\d+))?\s*$"
    )

    def cli(self, output: str, vrf: str = "default", **kwargs: Any) -> dict[str, Any]:
        vrfs: dict[str, dict[str, Any]] = {}
        name = vrf
        current: dict[str, Any] | None = None
        for raw in output.splitlines():
            line = raw.strip()
            if m := self._VRF.match(line):
                name = m.group("vrf")
                current = None
                continue
            if m := self._RID.match(line):
                asn = m.group("asn")
                current = vrfs.setdefault(name, {
                    "router_id": m.group("rid"),
                    "local_as": int(asn) if asn.isdigit() else asn,
                    "neighbor": {},
                })
                continue
            if current is not None and (m := self._NBR.match(line)):
                asn = m.group("asn")
                nbr: dict[str, Any] = {
                    "version": int(m.group("v")),
                    "remote_as": int(asn) if asn.isdigit() else asn,
                    "msg_rcvd": int(m.group("rcvd")),
                    "msg_sent": int(m.group("sent")),
                    "input_queue": int(m.group("inq")),
                    "output_queue": int(m.group("outq")),
                    "up_down": m.group("updown"),
                    "state": m.group("state"),
                }
                if m.group("pfxrcd") is not None:
                    nbr["prefix_received"] = int(m.group("pfxrcd"))
                if m.group("pfxacc") is not None:
                    nbr["prefix_accepted"] = int(m.group("pfxacc"))
                current["neighbor"][m.group("nbr")] = nbr
        return {"vrf": vrfs} if vrfs else {}

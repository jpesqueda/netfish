"""Cisco NX-OS: ``show bgp vrf all all summary`` / ``show ip bgp summary [vrf all]``.

::

    BGP summary information for VRF default, address family IPv4 Unicast
    BGP router identifier 1.1.1.1, local AS number 65001
    ...
    Neighbor        V    AS MsgRcvd MsgSent   TblVer  InQ OutQ Up/Down  State/PfxRcd
    10.0.0.2        4 65002     120     118       12    0    0 01:45:10 3
"""

from __future__ import annotations

import re
from typing import Any

from ...base import BaseParser

_HEAD = re.compile(r"^BGP summary information for VRF (?P<vrf>\S+), address family "
                   r"(?P<af>.+?)\s*$", re.IGNORECASE)
_RID = re.compile(r"^BGP router identifier (?P<rid>\S+), local AS number (?P<las>\S+)",
                  re.IGNORECASE)
_ROW = re.compile(r"^(?P<nbr>[0-9a-fA-F:.]+)\s+(?P<v>\d)\s+(?P<as>[\d.]+)\s+(?P<rcvd>\d+)\s+"
                  r"(?P<sent>\d+)\s+(?P<tbl>\d+)\s+(?P<inq>\d+)\s+(?P<outq>\d+)\s+"
                  r"(?P<updown>\S+)\s+(?P<state>.+?)\s*$")


def _asn(text: str) -> int | str:
    return int(text) if text.isdigit() else text  # asdot (1.100) stays text


class ShowBgpSummary(BaseParser):
    os = ("nxos",)
    commands = ("show bgp vrf all all summary", "show bgp vrf {vrf} all summary",
                "show ip bgp summary", "show ip bgp summary vrf {vrf}",
                "show bgp ipv4 unicast summary", "show bgp ipv4 unicast summary vrf {vrf}")

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        vrfs: dict[str, Any] = {}
        vrf = af = rid = las = None
        for line in output.splitlines():
            line = line.strip()
            m = _HEAD.match(line)
            if m:
                vrf, af, rid, las = m["vrf"], m["af"].lower(), None, None
                continue
            m = _RID.match(line)
            if m:
                rid, las = m["rid"], _asn(m["las"])
                continue
            m = _ROW.match(line)
            if not m or vrf is None or af is None:
                continue
            state = m["state"]
            entry: dict[str, Any] = {
                "as": _asn(m["as"]), "msg_rcvd": int(m["rcvd"]), "msg_sent": int(m["sent"]),
                "tbl_ver": int(m["tbl"]), "inq": int(m["inq"]), "outq": int(m["outq"]),
                "up_down": m["updown"],
                "state_pfxrcd": state if state.isdigit() else state.lower(),
                "state": "established" if state.isdigit() else state.lower(),
            }
            if state.isdigit():
                entry["prefix_received"] = state
            if rid is not None:
                entry["route_identifier"] = rid
            if las is not None:
                entry["local_as"] = las
            vrfs.setdefault(vrf, {"neighbor": {}})["neighbor"].setdefault(
                m["nbr"], {"address_family": {}})["address_family"][af] = entry
        return {"vrf": vrfs} if vrfs else {}

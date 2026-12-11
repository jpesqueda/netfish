"""Cisco NX-OS: ``show vlan`` / ``show vlan brief``.

::

    VLAN Name                             Status    Ports
    ---- -------------------------------- --------- -------------------------------
    1    default                          active    Eth1/3, Eth1/4
    10   USERS                            active    Po10, Eth1/10
                                                    Eth1/11
    20   VOICE                            suspend

    VLAN Type         Vlan-mode
    ---- -----        ----------
    1    enet         CE
"""

from __future__ import annotations

import re
from typing import Any

from ...base import BaseParser
from ._common import intf_name

_ROW = re.compile(r"^(?P<id>\d{1,4})\s+(?P<name>\S+)\s+(?P<status>active|suspend|act/lshut|"
                  r"sus/lshut|act/ishut|sus/ishut|act/unsup)\b\s*(?P<ports>.*)$")
_PORTS_ONLY = re.compile(r"^\s{20,}(?P<ports>[A-Za-z][\w/.:-]*(?:\s*,\s*[A-Za-z][\w/.:-]*)*)\s*$")
_TYPE = re.compile(r"^(?P<id>\d{1,4})\s+(?P<type>enet|fddi|tr|fdnet|trnet)\s+(?P<mode>\S+)\s*$",
                   re.IGNORECASE)


def _ports(text: str) -> list[str]:
    return [intf_name(p) for p in re.split(r"\s*,\s*", text.strip()) if p]


class ShowVlan(BaseParser):
    os = ("nxos",)
    commands = ("show vlan", "show vlan brief")

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        vlans: dict[str, Any] = {}
        last: dict[str, Any] | None = None
        for raw in output.splitlines():
            m = _ROW.match(raw.strip())
            if m:
                status = m["status"]
                last = vlans[m["id"]] = {
                    "vlan_id": m["id"], "name": m["name"],
                    "state": "active" if status.startswith("act") else "suspend",
                    "shutdown": "shut" in status, "interfaces": _ports(m["ports"])}
                continue
            m = _TYPE.match(raw.strip())
            if m and m["id"] in vlans:
                vlans[m["id"]].update(type=m["type"].lower(), mode=m["mode"].lower())
                last = None
                continue
            m = _PORTS_ONLY.match(raw)
            if m and last is not None:
                last["interfaces"].extend(_ports(m["ports"]))
            elif raw.strip() == "":
                last = None
        return {"vlans": vlans} if vlans else {}

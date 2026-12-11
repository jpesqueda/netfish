"""Cisco NX-OS: ``show interface brief``.

The output has one table per interface type (Ethernet, mgmt, Vlan,
Port-channel, loopback, ...), each with its own columns. Every row starts with
the interface name; the status is the first known status word, and
``Administratively down`` in the reason marks an admin shutdown::

    Eth1/1        1       eth  trunk  up      none                       10G(D) 10
    Eth1/2        1       eth  access down    Administratively down      auto(D) --
    mgmt0  --           up     10.1.1.10                               1000     1500
    Vlan1         --                                      down   Administratively down
    loopback0                up         --
"""

from __future__ import annotations

import re
from typing import Any

from ...base import BaseParser
from ._common import intf_name

_NAME = re.compile(r"^(?:Eth|Ethernet|Po|Port-channel|mgmt|Vlan|Lo|loopback|Tunnel|nve|"
                   r"sup-eth)\S*\d", re.IGNORECASE)
_STATUS = ("up", "down", "sfpAbsent", "xcvrAbsen", "notconnec", "disabled", "err-disabled",
           "errDisabl", "suspnd", "noOperMem", "noOperMembers", "linkFlapE", "channelDo",
           "inactive", "monitor")
_IPV4 = re.compile(r"^\d+\.\d+\.\d+\.\d+$")


class ShowInterfaceBrief(BaseParser):
    os = ("nxos",)
    commands = ("show interface brief",)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        interfaces: dict[str, Any] = {}
        for line in output.splitlines():
            if not _NAME.match(line.strip()) or line.startswith("-"):
                continue
            tokens = line.split()
            name = intf_name(tokens[0])
            status = next((t for t in tokens[1:] if t in _STATUS), None)
            if status is None:
                continue
            idx = tokens.index(status)
            reason = " ".join(tokens[idx + 1:])
            entry: dict[str, Any] = {"status": status,
                                     "admin_down": "administratively down" in reason.lower()}
            for t in tokens[idx + 1:]:
                if _IPV4.match(t):
                    entry["ip_address"] = t
                    break
            interfaces[name] = entry
        return {"interface": interfaces} if interfaces else {}

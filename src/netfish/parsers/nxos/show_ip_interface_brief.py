"""Cisco NX-OS: ``show ip interface brief [vrf all]``.

::

    IP Interface Status for VRF "default"(1)
    Interface            IP Address      Interface Status
    Vlan10               10.10.10.1      protocol-up/link-up/admin-up
    Eth1/5               10.0.0.5        protocol-down/link-down/admin-down

An L2-only switch prints the headers and no rows: that is a valid, empty result.
"""

from __future__ import annotations

import re
from typing import Any

from ...base import BaseParser
from ._common import intf_name

_VRF = re.compile(r'^IP Interface Status for VRF "(?P<vrf>[^"]+)"', re.IGNORECASE)
_ROW = re.compile(r"^(?P<intf>\S+)\s+(?P<ip>\d+\.\d+\.\d+\.\d+)\s+"
                  r"protocol-(?P<proto>\w+)/link-(?P<link>\w+)/admin-(?P<admin>\w+)")


class ShowIpInterfaceBrief(BaseParser):
    os = ("nxos",)
    commands = ("show ip interface brief", "show ip interface brief vrf {vrf}")
    raise_on_empty = False

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        vrfs: dict[str, Any] = {}
        vrf = "default"
        seen_header = False
        for line in output.splitlines():
            line = line.strip()
            m = _VRF.match(line)
            if m:
                vrf, seen_header = m["vrf"], True
                vrfs.setdefault(vrf, {"interface": {}})
                continue
            m = _ROW.match(line)
            if m:
                vrfs.setdefault(vrf, {"interface": {}})["interface"][intf_name(m["intf"])] = {
                    "ip_address": m["ip"], "protocol": m["proto"], "link": m["link"],
                    "admin": m["admin"]}
        if not vrfs and not seen_header and output.strip():
            return {}
        return {"vrf": vrfs}

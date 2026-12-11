"""Cisco NX-OS: ``show ip arp [vrf all]``.

::

    IP ARP Table for all contexts
    Total number of entries: 3
    Address         Age       MAC Address     Interface       Flags
    10.0.0.2        00:05:12  5254.00ab.cdef  Ethernet1/1
    10.0.0.9        -         5254.00ab.0009  Vlan10          *
"""

from __future__ import annotations

import re
from typing import Any

from ...base import BaseParser

_ROW = re.compile(r"^(?P<ip>\d+\.\d+\.\d+\.\d+)\s+(?P<age>\S+)\s+(?P<mac>\S+)\s+"
                  r"(?P<intf>\S+)(?:\s+(?P<flags>\S+))?\s*$")
_TOTAL = re.compile(r"^Total number of entries:\s*(\d+)", re.IGNORECASE)


class ShowIpArp(BaseParser):
    os = ("nxos",)
    commands = ("show ip arp", "show ip arp vrf {vrf}")

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        interfaces: dict[str, Any] = {}
        total = None
        for line in output.splitlines():
            line = line.strip()
            m = _TOTAL.match(line)
            if m:
                total = (total or 0) + int(m.group(1))
                continue
            m = _ROW.match(line)
            if not m:
                continue
            g = m.groupdict()
            interfaces.setdefault(g["intf"], {"ipv4": {"neighbors": {}}})["ipv4"]["neighbors"][
                g["ip"]] = {"ip": g["ip"], "age": g["age"], "link_layer_address": g["mac"],
                            "physical_interface": g["intf"],
                            "origin": "static" if g["age"] == "-" else "dynamic"}
        if not interfaces:
            return {}
        out: dict[str, Any] = {"interfaces": interfaces}
        if total is not None:
            out["statistics"] = {"entries_total": total}
        return out

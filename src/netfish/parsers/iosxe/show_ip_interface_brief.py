"""Cisco IOS / IOS-XE: ``show ip interface brief``.

Ejemplo de salida::

    Interface              IP-Address      OK? Method Status                Protocol
    GigabitEthernet1       10.0.0.1        YES NVRAM  up                    up
    GigabitEthernet2       unassigned      YES NVRAM  administratively down down
"""

from __future__ import annotations

import ipaddress
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, field_validator

from ...base import BaseParser


# --------------------------------------------------------------------------- #
# Esquema (Pydantic v2)
# --------------------------------------------------------------------------- #
class InterfaceBriefEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    ip_address: str
    interface_is_ok: Literal["YES", "NO"]
    method: str
    status: Literal["up", "down", "administratively down", "deleted"]
    protocol: Literal["up", "down"]

    @field_validator("ip_address")
    @classmethod
    def _valid_ip(cls, v: str) -> str:
        if v == "unassigned":
            return v
        ipaddress.ip_address(v)  # lanza ValueError si no es una IP válida
        return v


class ShowIpInterfaceBriefSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    interface: dict[str, InterfaceBriefEntry]


# --------------------------------------------------------------------------- #
# Parser
# --------------------------------------------------------------------------- #
class ShowIpInterfaceBrief(BaseParser):
    os = ("iosxe", "ios")
    commands = (
        "show ip interface brief",
        "show ip interface brief {interface}",
    )
    schema = ShowIpInterfaceBriefSchema

    _HEADER = re.compile(r"^Interface\s+IP-Address\s+OK\?", re.IGNORECASE)
    _ROW = re.compile(
        r"^(?P<interface>\S+)\s+"
        r"(?P<ip_address>\S+)\s+"
        r"(?P<ok>YES|NO)\s+"
        r"(?P<method>\S+)\s+"
        r"(?P<status>up|down|administratively\s+down|deleted)\s+"
        r"(?P<protocol>up|down)\s*$",
        re.IGNORECASE,
    )

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        interfaces: dict[str, dict[str, str]] = {}
        for line in output.splitlines():
            line = line.strip()
            if not line or self._HEADER.match(line):
                continue
            m = self._ROW.match(line)
            if not m:
                continue
            g = m.groupdict()
            interfaces[g["interface"]] = {
                "ip_address": g["ip_address"],
                "interface_is_ok": g["ok"].upper(),
                "method": g["method"],
                "status": " ".join(g["status"].lower().split()),
                "protocol": g["protocol"].lower(),
            }
        return {"interface": interfaces} if interfaces else {}

"""Cisco IOS / IOS-XE: ``show vlan brief`` (esquema compatible con Genie).

Ejemplo de salida::

    VLAN Name                             Status    Ports
    ---- -------------------------------- --------- -------------------------------
    1    default                          active    Gi1/0/1, Gi1/0/2
                                                    Gi1/0/5
    10   USERS                            active    Gi1/0/10
    20   VOICE                            active

A diferencia de Genie, también se leen los puertos de las líneas de
continuación.
"""

from __future__ import annotations

import re
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict

from ...base import BaseParser


class VlanEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vlan_name: str
    vlan_status: str
    vlan_port: list[str] | None = None


class ShowVlanBriefSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vlan: dict[str, VlanEntry]


class ShowVlanBrief(BaseParser):
    os: ClassVar[tuple[str, ...]] = ("iosxe", "ios")
    commands: ClassVar[tuple[str, ...]] = ("show vlan brief",)
    schema = ShowVlanBriefSchema

    _ROW = re.compile(r"^(?P<id>\d+)\s+(?P<name>\S+)\s+(?P<status>\S+)(?:\s+(?P<ports>.*?))?\s*$")
    _PORTS = re.compile(r"^\s{20,}(?P<ports>\S.*?)\s*$")

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        vlans: dict[str, dict[str, Any]] = {}
        current: dict[str, Any] | None = None
        for raw in output.splitlines():
            if m := self._ROW.match(raw.strip() if raw[:1] != " " else "~"):
                current = {"vlan_name": m.group("name"), "vlan_status": m.group("status")}
                vlans[f"vlan{m.group('id')}"] = current
                _add_ports(current, m.group("ports"))
            elif current is not None and (m := self._PORTS.match(raw)):
                _add_ports(current, m.group("ports"))
            else:
                current = None if raw.strip() else current
        return {"vlan": vlans} if vlans else {}


def _add_ports(entry: dict[str, Any], text: str | None) -> None:
    ports = [p.strip() for p in (text or "").split(",") if p.strip()]
    if ports:
        entry.setdefault("vlan_port", []).extend(ports)

"""Cisco IOS / IOS-XE: ``show access-lists`` / ``show ip access-lists``.

Ejemplo de salida::

    Standard IP access list 10
        10 permit 10.0.0.0, wildcard bits 0.0.0.255 (5 matches)
        20 deny   any
    Extended IP access list MGMT-IN
        10 permit tcp 10.0.0.0 0.0.0.255 any eq 22 (12 matches)

Esquema propio de netfish (más simple que el de Genie): cada entrada guarda
la acción, el texto de la regla y el contador de coincidencias.
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ConfigDict

from ...base import BaseParser


class Ace(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: str
    entry: str
    matches: int = 0


class Acl(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str
    aces: dict[str, Ace]


class ShowAccessListsSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    acl: dict[str, Acl]


class ShowAccessLists(BaseParser):
    os = ("iosxe", "ios")
    commands = ("show access-lists", "show ip access-lists", "show access-lists {acl}",
                "show ip access-lists {acl}")
    schema = ShowAccessListsSchema

    _HEAD = re.compile(
        r"^(?P<type>Standard|Extended|Reflexive|Role-based)?\s*"
        r"IP(?P<v6>v6)? access list (?P<name>\S+)",
        re.IGNORECASE,
    )
    _ACE = re.compile(
        r"^(?:sequence\s+)?(?P<seq>\d+)\s+(?P<action>permit|deny|remark|evaluate)\s+(?P<rest>.*?)"
        r"(?:\s+\((?P<hits>\d+) match(?:es)?\))?\s*$",
        re.IGNORECASE,
    )

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        acls: dict[str, dict[str, Any]] = {}
        current: dict[str, Any] | None = None
        for raw in output.splitlines():
            line = raw.strip()
            if not line:
                continue
            if m := self._HEAD.match(line):
                kind = "ipv6" if m.group("v6") else (m.group("type") or "extended").lower()
                current = {"type": kind, "aces": {}}
                acls[m.group("name")] = current
                continue
            if current is not None and (m := self._ACE.match(line)):
                action = m.group("action").lower()
                rest = " ".join(m.group("rest").split())
                current["aces"][m.group("seq")] = {
                    "action": action,
                    "entry": f"{action} {rest}",
                    "matches": int(m.group("hits") or 0),
                }
        return {"acl": acls} if acls else {}

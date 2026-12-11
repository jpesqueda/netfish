"""Arista EOS: ``show ip access-lists`` (mismo esquema que IOS-XE).

Ejemplo de salida::

    IP Access List MGMT-IN
            10 permit tcp 10.0.0.0/24 any eq ssh [match 12, 0:10:00 ago]
            20 deny ip any any log
    Standard IP Access List MGMT-STD
            10 permit 10.0.0.0/24 [match 5, 1 day, 2:03:04 ago]
"""

from __future__ import annotations

import re
from typing import Any

from ...base import BaseParser
from ..iosxe.show_access_lists import ShowAccessListsSchema


class ShowIpAccessLists(BaseParser):
    os = ("eos", "arista")
    commands = ("show ip access-lists", "show ip access-lists {acl}")
    schema = ShowAccessListsSchema

    _HEAD = re.compile(r"^(?P<std>Standard\s+)?IP(?P<v6>v6)? Access List (?P<name>\S+)",
                       re.IGNORECASE)
    _ACE = re.compile(
        r"^(?P<seq>\d+)\s+(?P<action>permit|deny|remark)\s+(?P<rest>.*?)"
        r"(?:\s+\[match (?P<hits>\d+)[^\]]*\])?\s*$",
        re.IGNORECASE,
    )

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        acls: dict[str, dict[str, Any]] = {}
        current: dict[str, Any] | None = None
        for raw in output.splitlines():
            line = raw.strip()
            if m := self._HEAD.match(line):
                kind = "ipv6" if m.group("v6") else ("standard" if m.group("std") else "extended")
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

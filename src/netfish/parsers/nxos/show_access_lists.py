"""Cisco NX-OS: ``show access-lists`` / ``show ip access-lists``.

::

    IP access list MGMT-IN
            10 permit tcp 10.0.0.0/24 any eq 22
            20 deny ip any any log
            30 permit udp any any eq snmp [match=1203]

Each entry keeps its original text in ``entry`` (the ``acl`` feature uses it as
is); ``matches`` comes from ``[match=N]`` when statistics are enabled.
"""

from __future__ import annotations

import re
from typing import Any

from ...base import BaseParser

_HEAD = re.compile(r"^(?P<kind>IP|IPv6|MAC) access list (?P<name>\S+)", re.IGNORECASE)
_ACE = re.compile(r"^(?P<seq>\d+)\s+(?P<action>permit|deny)\s+(?P<rest>.*?)"
                  r"(?:\s+\[match=(?P<hits>\d+)\])?\s*$", re.IGNORECASE)
_REMARK = re.compile(r"^\d+\s+remark\b", re.IGNORECASE)


class ShowAccessLists(BaseParser):
    os = ("nxos",)
    commands = ("show access-lists", "show ip access-lists", "show access-lists {name}",
                "show ip access-lists {name}")

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        acls: dict[str, Any] = {}
        current: dict[str, Any] | None = None
        for line in output.splitlines():
            line = line.strip()
            m = _HEAD.match(line)
            if m:
                kind = {"ip": "extended", "ipv6": "ipv6", "mac": "mac"}[m["kind"].lower()]
                current = acls[m["name"]] = {"type": kind, "aces": {}}
                continue
            if current is None or _REMARK.match(line):
                continue
            m = _ACE.match(line)
            if m:
                action = m["action"].lower()
                current["aces"][m["seq"]] = {
                    "action": action, "entry": f"{action} {' '.join(m['rest'].split())}",
                    "matches": int(m["hits"]) if m["hits"] else 0}
        return {"acl": acls} if acls else {}

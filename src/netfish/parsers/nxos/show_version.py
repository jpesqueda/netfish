"""Cisco NX-OS: ``show version``.

::

    Cisco Nexus Operating System (NX-OS) Software
    Software
      BIOS: version 07.69
      NXOS: version 9.3(8)
      NXOS image file is: bootflash:///nxos.9.3.8.bin
    Hardware
      cisco Nexus9000 C93180YC-EX chassis
      Intel(R) Xeon(R) CPU  @ 1.80GHz with 24569968 kB of memory.
      Processor Board ID FDO21120U8N
      Device name: N9K-1
    Kernel uptime is 120 day(s), 3 hour(s), 25 minute(s), 10 second(s)

Older releases print ``system:    version 7.0(3)I7(9)`` and
``system image file is: ...``; both forms are accepted.
"""

from __future__ import annotations

import re
from typing import Any

from ...base import BaseParser

_PATTERNS = {
    "version": re.compile(r"^(?:NXOS|system):\s+version\s+(?P<v>\S+)", re.IGNORECASE),
    "bios_version": re.compile(r"^BIOS:\s+version\s+(?P<v>\S+)", re.IGNORECASE),
    "image": re.compile(r"^(?:NXOS|system) image file is:\s+(?P<v>\S+)", re.IGNORECASE),
    "chassis": re.compile(r"^cisco\s+(?P<v>.+?)\s+[Cc]hassis\b"),
    "memory_kb": re.compile(r"\bwith\s+(?P<v>\d+)\s+kB of memory", re.IGNORECASE),
    "serial": re.compile(r"^Processor Board ID\s+(?P<v>\S+)", re.IGNORECASE),
    "hostname": re.compile(r"^Device name:\s+(?P<v>\S+)", re.IGNORECASE),
    "uptime": re.compile(r"^Kernel uptime is\s+(?P<v>.+?)\s*$", re.IGNORECASE),
    "last_reset_reason": re.compile(r"^Reason:\s+(?P<v>.+?)\s*$", re.IGNORECASE),
}


class ShowVersion(BaseParser):
    os = ("nxos",)
    commands = ("show version",)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        if "NX-OS" not in output and "Nexus" not in output:
            return {}
        info: dict[str, Any] = {"os": "NX-OS"}
        for line in output.splitlines():
            line = line.strip()
            for key, rx in _PATTERNS.items():
                if key in info:
                    continue
                m = rx.search(line)
                if m:
                    value = m["v"]
                    info[key] = int(value) if key == "memory_kb" else value
        return {"version": info} if len(info) > 1 else {}

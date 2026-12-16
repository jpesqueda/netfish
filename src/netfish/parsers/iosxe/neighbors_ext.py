"""Cisco IOS / IOS-XE neighbor discovery (0.3.1).

* ``show cdp neighbors detail``
* ``show lldp neighbors detail``

Entries are keyed by ``"<local interface>|<remote device>"`` so that two neighbors
behind the same port stay apart. ``holdtime`` / ``time_remaining`` are kept but
are dynamic (the learn models exclude them from comparisons).
"""

from __future__ import annotations

import re
from typing import Any

from ...base import BaseParser
from .._util import unique_key

_ADDR = re.compile(r"^(?:IP(?:v4)? address|IPv6 address|IP)\s*:\s*(?P<a>\S+)", re.IGNORECASE)


class ShowCdpNeighborsDetail(BaseParser):
    os = ("iosxe", "ios")
    commands = ("show cdp neighbors detail",)
    raise_on_empty = False

    _BLOCK = re.compile(r"^-{5,}\s*$")
    _PLATFORM = re.compile(r"^Platform:\s*(?P<p>.*?),\s*Capabilities:\s*(?P<c>.*)$")
    _INTF = re.compile(r"^Interface:\s*(?P<l>[^,]+),\s*Port ID \(outgoing port\):\s*(?P<r>.*)$")
    _TOTAL = re.compile(r"^Total cdp entries displayed\s*:\s*(?P<n>\d+)")

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        entries: list[dict[str, Any]] = []
        cur: dict[str, Any] | None = None
        mode: str | None = None
        total: int | None = None
        for raw in output.splitlines():
            line = raw.strip()
            if self._BLOCK.match(line):
                cur, mode = None, None
                continue
            if m := self._TOTAL.match(line):
                total = int(m.group("n"))
                continue
            if line.startswith("Device ID:"):
                cur = {"device_id": line.split(":", 1)[1].strip(), "entry_addresses": [],
                       "management_addresses": []}
                entries.append(cur)
                mode = None
                continue
            if cur is None:
                continue
            if not line:
                if mode == "version":
                    mode = None
                continue
            if line.startswith("Entry address(es)"):
                mode = "entry"
            elif line.startswith("Management address(es)"):
                mode = "mgmt"
            elif line.startswith("Version"):
                mode = "version"
            elif mode in ("entry", "mgmt") and (m := _ADDR.match(line)):
                cur["entry_addresses" if mode == "entry" else "management_addresses"].append(
                    m.group("a"))
            elif mode == "version":
                cur.setdefault("software_version", line)
            elif m := self._PLATFORM.match(line):
                cur["platform"] = m.group("p").strip()
                cur["capabilities"] = m.group("c").split()
                mode = None
            elif m := self._INTF.match(line):
                cur["local_interface"] = m.group("l").strip()
                cur["remote_interface"] = m.group("r").strip()
                mode = None
            elif line.startswith("Holdtime"):
                hold = re.search(r"(\d+)", line)
                cur["holdtime"] = int(hold.group(1)) if hold else None
                mode = None
            elif line.startswith("Native VLAN:"):
                cur["native_vlan"] = line.split(":", 1)[1].strip()
            elif line.startswith("Duplex:"):
                cur["duplex"] = line.split(":", 1)[1].strip()
            elif line.lower().startswith("vtp management domain:"):
                cur["vtp_domain"] = line.split(":", 1)[1].strip().strip("'")
        if not entries and total is None:
            return {}
        out: dict[str, Any] = {}
        for e in entries:
            key = unique_key(out, f"{e.get('local_interface', '?')}|{e['device_id']}")
            out[key] = e
        return {"neighbors": out, "total": total if total is not None else len(out)}


class ShowLldpNeighborsDetail(BaseParser):
    os = ("iosxe", "ios")
    commands = ("show lldp neighbors detail",)
    raise_on_empty = False

    _BLOCK = re.compile(r"^-{5,}\s*$")
    _TOTAL = re.compile(r"^Total entries displayed\s*:\s*(?P<n>\d+)")
    _FIELDS = {"local intf": "local_interface", "chassis id": "chassis_id",
               "port id": "port_id", "port description": "port_description",
               "system name": "system_name", "time remaining": "time_remaining",
               "system capabilities": "system_capabilities",
               "enabled capabilities": "enabled_capabilities", "vlan id": "vlan_id"}

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        entries: list[dict[str, Any]] = []
        cur: dict[str, Any] | None = None
        mode: str | None = None
        total: int | None = None
        for raw in output.splitlines():
            line = raw.strip()
            if self._BLOCK.match(line):
                cur, mode = None, None
                continue
            if m := self._TOTAL.match(line):
                total = int(m.group("n"))
                continue
            if line.startswith("Local Intf:"):
                cur = {"local_interface": line.split(":", 1)[1].strip(),
                       "management_addresses": []}
                entries.append(cur)
                mode = None
                continue
            if cur is None:
                if not line.startswith("Chassis id:"):
                    continue
                # some IOS releases do not print "Local Intf" in the detail view
                cur = {"local_interface": None, "management_addresses": []}
                entries.append(cur)
            if not line:
                if mode == "sysdesc" and "system_description" in cur:
                    mode = None
                continue
            if line.startswith("System Description:"):
                mode = "sysdesc"
                rest = line.split(":", 1)[1].strip()
                if rest:
                    cur["system_description"] = rest
                continue
            if line.startswith("Management Addresses"):
                mode = "mgmt" if "not advertised" not in line else None
                continue
            if mode == "sysdesc" and ":" not in line[:20]:
                cur["system_description"] = (cur.get("system_description", "") + " "
                                             + line).strip()
                continue
            if mode == "mgmt" and (m := _ADDR.match(line)):
                cur["management_addresses"].append(m.group("a"))
                continue
            if " - not advertised" in line:
                label = line.split(" - ", 1)[0].strip().lower()
                if label in self._FIELDS:
                    cur[self._FIELDS[label]] = None
                mode = None
                continue
            label, sep, value = line.partition(":")
            key = self._FIELDS.get(label.strip().lower()) if sep else None
            if key is None:
                if sep:
                    mode = None
                continue
            mode = None
            value = value.strip()
            if key == "time_remaining":
                n = re.match(r"(\d+)", value)
                cur[key] = int(n.group(1)) if n else None
            elif key in ("system_capabilities", "enabled_capabilities"):
                cur[key] = [c.strip() for c in value.split(",") if c.strip()]
            else:
                cur[key] = value
        if not entries and total is None:
            return {}
        out: dict[str, Any] = {}
        for e in entries:
            remote = e.get("system_name") or e.get("chassis_id") or "?"
            key = unique_key(out, f"{e.get('local_interface') or '?'}|{remote}")
            out[key] = e
        return {"neighbors": out, "total": total if total is not None else len(out)}

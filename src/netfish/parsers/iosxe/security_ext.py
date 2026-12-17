"""Cisco IOS / IOS-XE access security (0.3.1).

* ``show port-security``
* ``show authentication sessions`` (and ``show access-session``, same table)
* ``show ip dhcp snooping``
* ``show ip dhcp snooping binding``
* ``show ip arp inspection interfaces``
* ``show device-tracking database``
"""

from __future__ import annotations

import re
from typing import Any

from ...base import BaseParser
from .._util import SEPARATOR, expand_vlans, to_int

_MAC = r"[0-9a-fA-F]{4}\.[0-9a-fA-F]{4}\.[0-9a-fA-F]{4}|(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}"


class ShowPortSecurity(BaseParser):
    os = ("iosxe", "ios")
    commands = ("show port-security",)
    raise_on_empty = False

    _ROW = re.compile(r"^(?P<port>[A-Za-z][\w/.-]*\d)\s+(?P<max>\d+)\s+(?P<cur>\d+)\s+"
                      r"(?P<viol>\d+)\s+(?P<action>\S+)\s*$")
    _TOTAL = re.compile(r"^Total Addresses in System.*:\s*(?P<n>\d+)", re.IGNORECASE)
    _MAX = re.compile(r"^Max Addresses limit in System.*:\s*(?P<n>\d+)", re.IGNORECASE)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        ports: dict[str, Any] = {}
        total: int | None = None
        maximum: int | None = None
        header = False
        for raw in output.splitlines():
            line = raw.strip()
            if line.startswith("Secure Port"):
                header = True
            elif m := self._ROW.match(line):
                ports[m.group("port")] = {"max_addresses": int(m.group("max")),
                                          "current_addresses": int(m.group("cur")),
                                          "violations": int(m.group("viol")),
                                          "action": m.group("action")}
            elif m := self._TOTAL.match(line):
                header, total = True, int(m.group("n"))
            elif m := self._MAX.match(line):
                maximum = int(m.group("n"))
        if not ports and not header:
            return {}
        result: dict[str, Any] = {"interfaces": ports}
        if total is not None:
            result["total_addresses"] = total
        if maximum is not None:
            result["max_addresses"] = maximum
        return result


class ShowAuthenticationSessions(BaseParser):
    os = ("iosxe", "ios")
    commands = ("show authentication sessions", "show access-session")
    raise_on_empty = False

    _ROW = re.compile(rf"^(?P<intf>[A-Za-z][\w/.-]*\d)\s+(?P<mac>{_MAC}|\(unknown\))\s+"
                      r"(?P<method>\S+)\s+(?P<domain>\S+)\s+(?P<rest>.+?)\s*$")
    _COUNT = re.compile(r"^\*?Session count\s*=\s*(?P<n>\d+)", re.IGNORECASE)
    _STATUS_WORDS = ("auth", "unauth", "authz", "success", "failed", "running", "no",
                     "methods", "held", "stopped", "pending")

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        sessions: dict[str, Any] = {}
        count: int | None = None
        header = False
        for raw in output.splitlines():
            line = raw.strip()
            if line.startswith("Interface") and "MAC" in line:
                header = True
                continue
            if m := self._COUNT.match(line):
                count = int(m.group("n"))
                continue
            m = self._ROW.match(line)
            if not m:
                continue
            tok = m.group("rest").split()
            session_id = tok[-1] if len(tok) > 1 and re.fullmatch(r"[0-9A-Fa-f]{16,}", tok[-1]) \
                else None
            words = tok[:-1] if session_id else tok
            status_words = [w for w in words if w.lower() in self._STATUS_WORDS]
            status = " ".join(status_words) if status_words else " ".join(words)
            low = status.lower()
            authorized = None
            if low.startswith("unauth") or "fail" in low:
                authorized = False
            elif low.startswith("auth"):
                authorized = True
            entry = {"interface": m.group("intf"), "mac": m.group("mac").lower(),
                     "method": m.group("method"), "domain": m.group("domain"),
                     "status": status, "authorized": authorized}
            if session_id:
                entry["session_id"] = session_id
            sessions[f"{m.group('intf')}|{m.group('mac').lower()}"] = entry
        if not sessions and not header and count is None:
            return {}
        return {"sessions": sessions, "count": count if count is not None else len(sessions)}


class ShowIpDhcpSnooping(BaseParser):
    os = ("iosxe", "ios")
    commands = ("show ip dhcp snooping",)

    _IFROW = re.compile(r"^(?P<intf>[A-Za-z][\w/.-]*\d)\s+(?P<trusted>yes|no)\s+"
                        r"(?P<allow>yes|no)\s+(?P<rate>\S+)", re.IGNORECASE)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        out: dict[str, Any] = {}
        interfaces: dict[str, Any] = {}
        pending: str | None = None
        for raw in output.splitlines():
            line = raw.strip()
            if not line or SEPARATOR.match(line):
                continue
            low = line.lower()
            if pending and re.fullmatch(r"[\d,\-\s]+", line):
                out[pending] = (out.get(pending, "") + line).replace(" ", "")
                continue
            pending = None
            if low.startswith("switch dhcp snooping is"):
                out["enabled"] = low.endswith("enabled")
            elif low.startswith("switch dhcp gleaning is"):
                out["gleaning"] = low.endswith("enabled")
            elif low.startswith("dhcp snooping is configured on following vlans"):
                pending, out["configured_vlans"] = "configured_vlans", ""
            elif low.startswith("dhcp snooping is operational on following vlans"):
                pending, out["operational_vlans"] = "operational_vlans", ""
            elif low.startswith("insertion of option 82 is"):
                out["option82"] = low.endswith("enabled")
            elif low.startswith("verification of hwaddr field is"):
                out["verify_mac"] = low.endswith("enabled")
            elif m := self._IFROW.match(line):
                interfaces[m.group("intf")] = {
                    "trusted": m.group("trusted").lower() == "yes",
                    "allow_option": m.group("allow").lower() == "yes",
                    "rate_limit": m.group("rate")}
        if "enabled" not in out and not interfaces:
            return {}
        for key in ("configured_vlans", "operational_vlans"):
            if key in out:
                out[f"{key}_list"] = expand_vlans(out[key]) or []
        out["interfaces"] = interfaces
        return out


class ShowIpDhcpSnoopingBinding(BaseParser):
    os = ("iosxe", "ios")
    commands = ("show ip dhcp snooping binding",)
    raise_on_empty = False

    _ROW = re.compile(rf"^(?P<mac>{_MAC})\s+(?P<ip>[\d.]+)\s+(?P<lease>\d+|infinite)\s+"
                      r"(?P<type>\S+)\s+(?P<vlan>\d+)\s+(?P<intf>\S+)\s*$")
    _TOTAL = re.compile(r"^Total number of bindings\s*:\s*(?P<n>\d+)", re.IGNORECASE)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        out: dict[str, Any] = {}
        total: int | None = None
        header = False
        for raw in output.splitlines():
            line = raw.strip()
            if line.startswith("MacAddress"):
                header = True
            elif m := self._ROW.match(line):
                out[m.group("mac").lower()] = {
                    "ip": m.group("ip"), "lease_sec": to_int(m.group("lease")),
                    "type": m.group("type"), "vlan": int(m.group("vlan")),
                    "interface": m.group("intf")}
            elif m := self._TOTAL.match(line):
                total = int(m.group("n"))
        if not out and not header and total is None:
            return {}
        return {"bindings": out, "total": total if total is not None else len(out)}


class ShowIpArpInspectionInterfaces(BaseParser):
    os = ("iosxe", "ios")
    commands = ("show ip arp inspection interfaces",)
    raise_on_empty = False

    _ROW = re.compile(r"^(?P<intf>[A-Za-z][\w/.-]*\d)\s+(?P<trust>Trusted|Untrusted)\s+"
                      r"(?P<rate>\S+)\s+(?P<burst>\S+)\s*$", re.IGNORECASE)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        out: dict[str, Any] = {}
        header = False
        for raw in output.splitlines():
            line = raw.strip()
            if line.startswith("Interface") and "Trust" in line:
                header = True
            elif m := self._ROW.match(line):
                out[m.group("intf")] = {"trusted": m.group("trust").lower() == "trusted",
                                        "rate_pps": to_int(m.group("rate")),
                                        "burst_interval": to_int(m.group("burst"))}
        if not out and not header:
            return {}
        return {"interfaces": out}


class ShowDeviceTrackingDatabase(BaseParser):
    os = ("iosxe",)
    commands = ("show device-tracking database",)
    raise_on_empty = False

    _HEAD = re.compile(r"Binding Table has (?P<n>\d+) entries(?:,\s*(?P<d>\d+) dynamic)?",
                       re.IGNORECASE)
    _ROW = re.compile(rf"^(?P<code>ARP|DH4|DH6|ND|L|S|PKT|API|DHCP\S*)\s+(?P<ip>[0-9a-fA-F:.]+)\s+"
                      rf"(?P<mac>{_MAC})\s+(?P<intf>\S+)\s+(?P<vlan>\d+)\s+(?P<prlvl>\S+)\s+"
                      r"(?P<age>\S+)\s+(?P<state>[A-Z][A-Z-]+)")

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        entries: dict[str, Any] = {}
        total: int | None = None
        dynamic: int | None = None
        for raw in output.splitlines():
            line = raw.strip()
            if m := self._HEAD.search(line):
                total = int(m.group("n"))
                dynamic = int(m.group("d")) if m.group("d") else None
                continue
            if m := self._ROW.match(line):
                entries[f"{m.group('ip')}|{m.group('vlan')}"] = {
                    "source": m.group("code"), "ip": m.group("ip"),
                    "mac": m.group("mac").lower(), "interface": m.group("intf"),
                    "vlan": int(m.group("vlan")), "state": m.group("state"),
                    "age": m.group("age")}
        if not entries and total is None:
            return {}
        out: dict[str, Any] = {"entries": entries,
                               "total": total if total is not None else len(entries)}
        if dynamic is not None:
            out["dynamic"] = dynamic
        return out

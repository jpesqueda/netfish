"""Cisco IOS / IOS-XE first-hop redundancy, EIGRP and NTP (0.3.1).

* ``show standby brief``     - HSRP groups
* ``show vrrp brief``        - VRRP groups (classic and IOS-XE 16+ formats)
* ``show ip eigrp neighbors`` - EIGRP neighbors per AS
* ``show ntp status``        - synchronization, stratum and reference (also EOS)
"""

from __future__ import annotations

import re
from typing import Any

from ...base import BaseParser
from .._util import SEPARATOR, to_int


class ShowStandbyBrief(BaseParser):
    os = ("iosxe", "ios")
    commands = ("show standby brief",)
    raise_on_empty = False

    _ROW = re.compile(r"^(?P<intf>[A-Za-z][\w/.:-]*)\s+(?P<grp>\d+)\s+(?P<pri>\d+)\s+"
                      r"(?:(?P<p>P)\s+)?(?P<state>Active|Standby|Speak|Listen|Init|Learn|"
                      r"Disabled|Init\S*)\s+(?P<active>\S+)\s+(?P<standby>\S+)\s+(?P<vip>\S+)")

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        out: dict[str, Any] = {}
        header = False
        pending: str | None = None
        for raw in output.splitlines():
            line = raw.strip()
            if line.startswith("Interface") and "Grp" in line:
                header = True
                continue
            if header and re.fullmatch(r"[A-Za-z][\w/.:-]*", line):
                pending = line  # long interface name: the row continues on the next line
                continue
            if pending and line[:1].isdigit():
                line = f"{pending} {line}"
            pending = None
            if m := self._ROW.match(line):
                out[f"{m.group('intf')}:{m.group('grp')}"] = {
                    "interface": m.group("intf"), "group": int(m.group("grp")),
                    "priority": int(m.group("pri")), "preempt": bool(m.group("p")),
                    "state": m.group("state"), "active": m.group("active"),
                    "standby": m.group("standby"), "virtual_ip": m.group("vip")}
        if not out and not header:
            return {}
        return {"groups": out}


class ShowVrrpBrief(BaseParser):
    os = ("iosxe", "ios")
    commands = ("show vrrp brief",)
    raise_on_empty = False

    _STATES = ("master", "backup", "init")

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        out: dict[str, Any] = {}
        header = False
        for raw in output.splitlines():
            line = raw.strip()
            if line.startswith("Interface") and "Grp" in line:
                header = True
                continue
            if not header or not line or SEPARATOR.match(line):
                continue
            tok = line.split()
            idx = next((i for i, t in enumerate(tok) if t.lower() in self._STATES), None)
            if idx is None or len(tok) < 3 or to_int(tok[1]) is None:
                continue
            ints = [to_int(t) for t in tok[2:idx]]
            numbers = [n for n in ints if n is not None]
            after = tok[idx + 1:]
            entry: dict[str, Any] = {"interface": tok[0], "group": int(tok[1]),
                                     "state": tok[idx].capitalize()}
            if numbers:
                entry["priority"] = numbers[0]
            if "IPv6" in tok[2:idx]:
                entry["address_family"] = "IPv6"
            elif "IPv4" in tok[2:idx]:
                entry["address_family"] = "IPv4"
            if after:
                first = after[0]
                pair = re.match(r"^(?P<m>[^()\s]+)\((?P<g>[^)]+)\)$", first)
                if pair and pair.group("g").lower() != "local":
                    # IOS-XE 16+: "Master addr(Group addr)" in one token.
                    entry["master"], entry["virtual_ip"] = pair.group("m"), pair.group("g")
                    entry["master_is_local"] = False
                else:
                    entry["master"] = first.replace("(local)", "")
                    entry["master_is_local"] = "(local)" in first
            if len(after) > 1:
                entry["virtual_ip"] = after[1]
            out[f"{tok[0]}:{tok[1]}"] = entry
        if not out and not header:
            return {}
        return {"groups": out}


class ShowIpEigrpNeighbors(BaseParser):
    os = ("iosxe", "ios")
    commands = ("show ip eigrp neighbors",)
    raise_on_empty = False

    _AS = re.compile(r"Neighbors for AS\s*\(\s*(?P<asn>\d+)\s*\)(?:\s*VRF\s*\((?P<vrf>[^)]*)\))?",
                     re.IGNORECASE)
    _VR = re.compile(r"VR\((?P<vr>[^)]*)\)", re.IGNORECASE)
    _PROC = re.compile(r"neighbors for process\s+(?P<asn>\d+)", re.IGNORECASE)
    _ROW = re.compile(r"^(?P<h>\d+)\s+(?P<addr>[0-9a-fA-F.:]+)\s+(?P<intf>\S+)\s+(?P<hold>\d+)\s+"
                      r"(?P<up>\S+)\s+(?P<srtt>\d+)\s+(?P<rto>\d+)\s+(?P<q>\d+)\s+(?P<seq>\d+)")

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        out: dict[str, Any] = {}
        cur: dict[str, Any] | None = None
        for raw in output.splitlines():
            line = raw.strip()
            if (m := self._PROC.search(line)) and not self._AS.search(line):
                cur = out.setdefault(m.group("asn"), {"neighbors": {}})
                continue
            if m := self._AS.search(line):
                vr = self._VR.search(line)
                asn, vrf = m.group("asn"), m.group("vrf")
                name = f"{asn}:{vrf}" if vrf else asn
                cur = out.setdefault(name, {"neighbors": {}})
                if vr:
                    cur["virtual_instance"] = vr.group("vr")
                continue
            if cur is not None and (m := self._ROW.match(line)):
                cur["neighbors"][m.group("addr")] = {
                    "interface": m.group("intf"), "hold": int(m.group("hold")),
                    "uptime": m.group("up"), "srtt_ms": int(m.group("srtt")),
                    "rto_ms": int(m.group("rto")), "q_count": int(m.group("q")),
                    "seq": int(m.group("seq"))}
        return {"as": out} if out else {}


class ShowNtpStatus(BaseParser):
    os = ("iosxe", "ios", "eos")
    commands = ("show ntp status",)

    _IOS = re.compile(r"^Clock is (?P<s>synchronized|unsynchronized)"
                      r"(?:,\s*stratum (?P<st>\d+))?(?:,\s*reference is (?P<ref>\S+))?",
                      re.IGNORECASE)
    _EOS = re.compile(r"^(?P<s>synchronised|unsynchronised)(?: to NTP server \((?P<ref>[^)]*)\))?"
                      r"(?: at stratum (?P<st>\d+))?", re.IGNORECASE)
    _OFFSET = re.compile(r"clock offset is (?P<o>-?[\d.]+) msec", re.IGNORECASE)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for raw in output.splitlines():
            line = raw.strip()
            m = self._IOS.match(line) or self._EOS.match(line)
            if m:
                out["synchronized"] = m.group("s").lower().startswith("synchroni")
                if m.group("st"):
                    out["stratum"] = int(m.group("st"))
                out["reference"] = m.group("ref") if m.group("ref") else None
            if mo := self._OFFSET.search(line):
                out["offset_ms"] = float(mo.group("o"))
        return out

"""Cisco IOS / IOS-XE layer 2 commands (0.3.1).

* ``show spanning-tree summary``   - mode, root bridge list, per-VLAN port counts
* ``show spanning-tree root``      - root bridge, cost and root port per VLAN
* ``show etherchannel summary``    - port-channels, protocol and member flags
* ``show mac address-table count`` - MAC address counts per VLAN
"""

from __future__ import annotations

import re
from typing import Any

from ...base import BaseParser
from .._util import SEPARATOR, key_of, to_int


class ShowSpanningTreeSummary(BaseParser):
    os = ("iosxe", "ios")
    commands = ("show spanning-tree summary",)

    _MODE = re.compile(r"^Switch is in (?P<mode>\S+) mode")
    _ROOT = re.compile(r"^Root bridge for\s*:\s*(?P<list>.*)$")
    _SETTING = re.compile(r"^(?P<name>[A-Za-z][\w /.-]*?)\s+is\s+(?P<state>enabled|disabled)"
                          r"(?:\s*\(.*\))?\s*$", re.IGNORECASE)
    _ROW = re.compile(r"^(?P<name>VLAN\d+|MST\d+|\d+ (?:vlans?|msts?))\s+(?P<blk>\d+)\s+"
                      r"(?P<lis>\d+)\s+(?P<lrn>\d+)\s+(?P<fwd>\d+)\s+(?P<act>\d+)\s*$")

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        out: dict[str, Any] = {"settings": {}, "vlans": {}}
        in_root = False
        roots: list[str] = []
        for raw in output.splitlines():
            line = raw.strip()
            if not line:
                in_root = False
                continue
            if m := self._MODE.match(line):
                out["mode"] = m.group("mode")
                in_root = False
            elif m := self._ROOT.match(line):
                text = m.group("list").strip()
                if text.lower() not in ("none", ""):
                    roots += [v.strip() for v in text.split(",") if v.strip()]
                in_root = True
            elif in_root and re.match(r"^(VLAN|MST)\d+", line):
                roots += [v.strip() for v in line.split(",") if v.strip()]
            elif m := self._ROW.match(line):
                in_root = False
                counts = {"blocking": int(m.group("blk")), "listening": int(m.group("lis")),
                          "learning": int(m.group("lrn")), "forwarding": int(m.group("fwd")),
                          "active": int(m.group("act"))}
                name = m.group("name")
                if name[0].isdigit():
                    out["totals"] = {"instances": int(name.split()[0]), **counts}
                else:
                    out["vlans"][name] = counts
            elif m := self._SETTING.match(line):
                in_root = False
                out["settings"][key_of(m.group("name"))] = m.group("state").lower() == "enabled"
        if "mode" not in out and not out["vlans"]:
            return {}
        out["root_bridge_for"] = roots
        return out


class ShowSpanningTreeRoot(BaseParser):
    os = ("iosxe", "ios")
    commands = ("show spanning-tree root",)
    raise_on_empty = False

    _ROW = re.compile(r"^(?P<vlan>(?:VLAN|MST)\d+)\s+(?P<prio>\d+)\s+(?P<mac>[0-9a-fA-F.]{14})\s+"
                      r"(?P<cost>\d+)\s+(?P<hello>\d+)\s+(?P<age>\d+)\s+(?P<fwd>\d+)"
                      r"(?:\s+(?P<port>\S+))?\s*$")

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        out: dict[str, Any] = {}
        header = False
        for raw in output.splitlines():
            line = raw.strip()
            if line.startswith("Vlan") and "Root" in line:
                header = True
                continue
            m = self._ROW.match(line)
            if not m:
                continue
            port = m.group("port")
            out[m.group("vlan")] = {
                "root_priority": int(m.group("prio")), "root_mac": m.group("mac").lower(),
                "root_cost": int(m.group("cost")), "hello_time": int(m.group("hello")),
                "max_age": int(m.group("age")), "forward_delay": int(m.group("fwd")),
                "root_port": port, "is_root": port is None}
        if not out and not header:
            return {}
        return {"vlans": out}


class ShowEtherchannelSummary(BaseParser):
    os = ("iosxe", "ios")
    commands = ("show etherchannel summary",)
    raise_on_empty = False

    _ROW = re.compile(r"^(?P<group>\d+)\s+(?P<po>Po\d+)\((?P<flags>[A-Za-z]+)\)\s*"
                      r"(?P<proto>LACP|PAgP|-|NONE)?\s*(?P<members>.*)$")
    _MEMBER = re.compile(r"(?P<port>[A-Za-z][\w/.:-]*?)\((?P<flags>[A-Za-z]+)\)")
    _COUNT = re.compile(r"^Number of (?P<what>channel-groups in use|aggregators)\s*:\s*(?P<n>\d+)")

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        out: dict[str, Any] = {}
        totals: dict[str, int] = {}
        current: dict[str, Any] | None = None
        header = False
        for raw in output.splitlines():
            line = raw.replace("\t", "    ").rstrip()
            if not line.strip():
                continue
            if m := self._COUNT.match(line.strip()):
                totals[key_of(m.group("what"))] = int(m.group("n"))
                continue
            if line.startswith("Group") and "Port-channel" in line:
                header = True
                continue
            if not header or SEPARATOR.match(line):
                continue
            if m := self._ROW.match(line.strip()):
                flags = m.group("flags")
                current = out[m.group("po")] = {
                    "group": int(m.group("group")), "flags": flags,
                    "protocol": (m.group("proto") or "-"),
                    "layer": "L3" if "R" in flags else ("L2" if "S" in flags else None),
                    "status": "up" if "U" in flags else ("down" if "D" in flags else "unknown"),
                    "members": {}}
                self._members(m.group("members"), current)
            elif raw[:1].isspace() and current is not None:
                self._members(line, current)
            else:
                current = None  # legend lines after the table
        if not out and not header:
            return {}
        return {"port_channels": out, **totals}

    def _members(self, text: str, po: dict[str, Any]) -> None:
        for m in self._MEMBER.finditer(text):
            flags = m.group("flags")
            po["members"][m.group("port")] = {"flags": flags,
                                              "bundled": flags in ("P", "bndl")}


class ShowMacAddressTableCount(BaseParser):
    os = ("iosxe", "ios")
    commands = ("show mac address-table count", "show mac-address-table count")

    _VLAN = re.compile(r"^Mac Entries for Vlan\s*:?\s*(?P<v>\d+)", re.IGNORECASE)
    _LINE = re.compile(r"^(?P<label>[A-Za-z][A-Za-z ()/-]*?)\s*:\s*(?P<n>\d+)\s*$")

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        vlans: dict[str, dict[str, int]] = {}
        out: dict[str, Any] = {}
        cur: dict[str, int] | None = None
        for raw in output.splitlines():
            line = raw.strip()
            if not line or SEPARATOR.match(line):
                continue
            if m := self._VLAN.match(line):
                cur = vlans.setdefault(m.group("v"), {})
                continue
            m = self._LINE.match(line)
            if not m:
                continue
            label, n = m.group("label").lower(), int(m.group("n"))
            if "available" in label or "space" in label:
                out["space_available"] = n
                cur = None
                continue
            key = ("dynamic" if label.startswith("dynamic") else "static"
                   if label.startswith("static") else "total" if label.startswith("total")
                   else key_of(label))
            if cur is not None:
                cur[key] = n
            else:
                out[key] = n
        if not vlans and not out:
            return {}
        if vlans:
            out["vlans"] = vlans
            out.setdefault("total", sum(v.get("total", 0) for v in vlans.values()))
        return out

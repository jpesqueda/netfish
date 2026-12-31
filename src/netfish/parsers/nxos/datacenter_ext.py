# ruff: noqa: E501
"""Nexus operational tables used during data-center changes."""
from __future__ import annotations

import re
from typing import Any

from ...base import BaseParser
from .._util import key_of
from ..cisco_operational import _lines, _model, _port, _put


class ShowVpc(BaseParser):
    os = ("nxos",)
    commands = ("show vpc", "show vpc brief")

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        rows: dict[str, Any] = {"domain": {}}
        domain = rows["domain"]
        table = ""
        for line in _lines(output):
            clean = " ".join(line.split())
            if clean.startswith("Legend:") or clean.startswith("(*) -") or clean.startswith(
                    "vPC peer-link is down"):
                continue
            if clean in {"vPC Peer-link status", "vPC status"}:
                table = ""
                continue
            if clean == "id Port Status Active vlans":
                table = "peer"
                continue
            if clean in {"Id Port Status Consistency Reason Active vlans",
                         "id Port Status Consistency Reason Active vlans"}:
                table = "member"
                continue
            if m := re.fullmatch(r"([A-Za-z][\w /()-]*?)\s*:\s*(.*)", line):
                key = key_of(m[1])
                if key in domain:
                    raise ValueError(f"duplicate vPC field: {key}")
                domain[key] = m[2]
                continue
            if table == "peer" and (m := re.fullmatch(r"(\d+)\s+(\S+)\s+(\S+)\s+(.+)", line)):
                _put(rows, f"peer-link {m[1]}", {"interface": _port(m[2]), "status": m[3],
                                                "active_vlans": m[4]})
                continue
            if table == "member" and (m := re.fullmatch(
                    r"(\d+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(.+?)\s+(\S+)", line)):
                _put(rows, f"vPC {m[1]}", {"interface": _port(m[2]), "status": m[3],
                     "consistency": m[4], "reason": m[5], "active_vlans": m[6]})
                continue
            # Preserve wrapped VLANs and unfamiliar supplementary text.
            domain["other_lines"] = domain.get("other_lines", "") + clean + "\n"
        if "vpc_domain_id" not in domain or "peer_status" not in domain:
            raise ValueError("unrecognized vPC domain")
        return _model(rows)


class ShowPortChannelSummary(BaseParser):
    os = ("nxos",)
    commands = ("show port-channel summary",)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        rows: dict[str, Any] = {}
        header = False
        current = ""
        member = re.compile(r"(\S+?)\(([A-Za-z]+)\)")
        for line in _lines(output):
            clean = " ".join(line.split())
            if clean == "Group Port-Channel Type Protocol Member Ports" or clean.lower() == (
                    "group port-channel type protocol member ports"):
                header = True
                continue
            if not header:
                if clean.startswith("Flags:") or re.search(r"\b\w - ", clean):
                    continue
                raise ValueError(f"unrecognized port-channel header: {line}")
            if m := re.fullmatch(r"(\d+)\s+(\S+?)\(([A-Za-z]+)\)\s+(\S+)\s+(\S+)(?:\s+(.*))?", line):
                current = _port(m[2])
                _put(rows, current, {"group": int(m[1]), "interface": current, "flags": m[3],
                     "status": "up" if "U" in m[3] else "down" if "D" in m[3] else m[3],
                     "type": m[4], "protocol": m[5]})
                tail = m[6] or ""
            else:
                tail = line
            if not current:
                raise ValueError("member without port-channel")
            if tail in {"", "--", "-"}:
                continue
            if not member.fullmatch(tail.split()[0]) or any(
                    not member.fullmatch(token) for token in tail.split()):
                raise ValueError(f"unrecognized port-channel member: {tail}")
            for m in member.finditer(tail):
                iface = _port(m[1])
                _put(rows, f"{current} / {iface}", {"interface": iface, "flags": m[2],
                     "bundled": "P" in m[2]})
        if not header:
            raise ValueError("missing port-channel header")
        return _model(rows)


class ShowNvePeers(BaseParser):
    os = ("nxos",)
    commands = ("show nve peers",)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        rows: dict[str, Any] = {}
        header = False
        for line in _lines(output):
            if " ".join(line.split()).lower() in {
                    "interface peer-ip state learn type uptime router-mac",
                    "interface peer-ip state learntype uptime router-mac"}:
                header = True
                continue
            m = re.fullmatch(r"(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)", line)
            if not header or not m:
                raise ValueError(f"unrecognized NVE peer: {line}")
            _put(rows, f"{m[1]} / {m[2]}", {"interface": _port(m[1]), "peer_ip": m[2],
                 "state": m[3], "learn_type": m[4], "uptime": m[5], "router_mac": m[6]})
        if not header:
            raise ValueError("missing NVE peers header")
        return _model(rows)


class ShowNveVni(BaseParser):
    os = ("nxos",)
    commands = ("show nve vni",)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        rows: dict[str, Any] = {}
        header = False
        for line in _lines(output):
            clean = " ".join(line.split())
            if clean.lower() in {"interface vni multicast-group state mode type [bd/vrf]",
                                 "interface vni multicast-group state mode type [bd/vrf] flags"}:
                header = True
                continue
            m = re.fullmatch(r"(\S+)\s+(\d+)\s+(\S+)\s+(\S+)\s+(\S+)\s+"
                             r"(L[23])\s+\[([^]]+)\](?:\s+(.*))?", line)
            if not header or not m:
                raise ValueError(f"unrecognized NVE VNI: {line}")
            _put(rows, f"{m[1]} / {m[2]}", {"interface": _port(m[1]), "vni": int(m[2]),
                 "multicast_group": m[3], "state": m[4], "mode": m[5], "type": m[6],
                 "bd_vrf": m[7], **({"flags": m[8]} if m[8] else {})})
        if not header:
            raise ValueError("missing NVE VNI header")
        return _model(rows)


class ShowFex(BaseParser):
    os = ("nxos",)
    commands = ("show fex",)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        rows: dict[str, Any] = {}
        header = False
        for line in _lines(output):
            if " ".join(line.split()) == "FEX FEX FEX FEX FEX":
                continue
            if " ".join(line.split()).lower() == "number description state model serial":
                header = True
                continue
            m = re.fullmatch(r"(\d+)\s+(.+?)\s{2,}(\S+)\s+(\S+)\s+(\S+)", line)
            if not header or not m:
                raise ValueError(f"unrecognized FEX row: {line}")
            _put(rows, m[1], {"fex_id": int(m[1]), "description": m[2], "state": m[3],
                              "model": m[4], "serial": m[5]})
        if not header:
            raise ValueError("missing FEX header")
        return _model(rows)


class ShowInterfaceStatus(BaseParser):
    os = ("nxos",)
    commands = ("show interface status",)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        rows: dict[str, Any] = {}
        header = False
        for line in _lines(output):
            if " ".join(line.split()) == "Port Name Status Vlan Duplex Speed Type":
                header = True
                continue
            # Description may contain spaces; anchor the known status values from the right.
            m = re.fullmatch(r"(\S+)\s+(.*?)\s*(connected|notconnect|disabled|err-disabled|"
                             r"xcvrAbsent|sfpAbsent|suspnd|inactive|noOperMem|linkFlapE|"
                             r"up|down)\s+(\S+)\s+(\S+)\s+(\S+)\s+(.+)", line, re.I)
            if not header or not m:
                raise ValueError(f"unrecognized Nexus interface status: {line}")
            iface = _port(m[1])
            _put(rows, iface, {"interface": iface, "description": m[2].strip(), "status": m[3],
                  "vlan": m[4], "duplex": m[5], "speed": m[6], "type": m[7]})
        if not header:
            raise ValueError("missing interface status header")
        return _model(rows)

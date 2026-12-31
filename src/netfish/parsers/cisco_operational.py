# ruff: noqa: E501
"""Conservative Catalyst and Nexus operational models for assurance.

Each object has a stable identity and separate state/telemetry fields.
Unrecognized nonempty rows fail rather than silently dropping evidence.
"""
from __future__ import annotations

import re
from typing import Any

from ..base import BaseParser
from ..normalize import interface_name
from ..parsing.ospf_summary import parse_ospf_summary
from ._util import SEPARATOR, key_of

IOS = ("ios", "iosxe")
CISCO = (*IOS, "nxos")
_MAC = r"(?:[0-9a-fA-F]{4}\.){2}[0-9a-fA-F]{4}"


def _put(rows: dict[str, Any], key: str, fields: dict[str, Any]) -> dict[str, Any]:
    if key in rows:
        raise ValueError(f"duplicate object: {key}")
    rows[key] = fields
    return fields


def _lines(output: str) -> list[str]:
    return [s.strip() for s in output.splitlines() if s.strip() and not SEPARATOR.fullmatch(s)]


def _port(value: str) -> str:
    return str(interface_name(value))


def _model(rows: dict[str, Any]) -> dict[str, Any]:
    return {"objects": rows}


class ShowClock(BaseParser):
    os = CISCO
    commands = ("show clock", "show clock detail")

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        from ..rawnorm import normalize_raw

        rows = _lines(normalize_raw(output, command="show clock"))
        if not rows:
            raise ValueError("missing clock")
        m = re.fullmatch(r"([*.]?)\s*(\d{1,2}:\d\d:\d\d(?:\.\d+)?)\s+"
                         r"(\S+)\s+(\w{3}\s+\w{3}\s+\d{1,2}\s+\d{4})", rows[0])
        if not m:
            raise ValueError("unrecognized clock format")
        fields: dict[str, Any] = {"clock": f"{m[2]} {m[4]}", "timezone": m[3],
                                  "clock_marker": m[1]}
        for line in rows[1:]:
            if line.lower().startswith("time source is "):
                fields["time_source"] = line[15:]
            else:
                fields["details"] = fields.get("details", "") + line + "\n"
        return {**_model({"system": fields}), "time": m[2]}


class ShowMacTable(BaseParser):
    os = CISCO
    commands = ("show mac address-table", "show mac-address-table",
                "show mac address-table dynamic", "show mac address-table static")

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        rows: dict[str, Any] = {}
        header = ""
        count: int | None = None
        for line in _lines(output):
            clean = " ".join(line.split())
            low = clean.lower()
            if low in {"mac address table", "legend:"} or re.match(
                    r"^(?:\*|[GRO]|\+|\(T\)|\(R\)|\(\d+\)|age)\s*[-:]", clean, re.I):
                continue
            if low == "vlan mac address type ports":
                header = "ios"
                continue
            if low in {"vlan mac address type age secure ntfy ports",
                       "vlan mac address type age secure notify ports"}:
                header = "nx"
                continue
            if m := re.fullmatch(r"Total Mac Addresses for this criterion:\s*(\d+)", line, re.I):
                count = int(m[1])
                continue
            if header == "ios":
                m = re.fullmatch(r"(\d+|All|---)\s+(" + _MAC + r")\s+(\S+)\s+(.+)", line, re.I)
                if m:
                    vlan, mac, kind, ports = m.groups()
                    _put(rows, f"{vlan.lower()} / {mac.lower()}",
                         {"vlan": vlan.lower(), "mac": mac.lower(), "type": kind.lower(),
                          "ports": [_port(x.strip()) for x in ports.split(",")]})
                    continue
            if header == "nx":
                m = re.fullmatch(r"[*+GRO ]*\s*(\d+|-|All)\s+(" + _MAC +
                                 r")\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(.+)", line, re.I)
                if m:
                    vlan, mac, kind, age, secure, notify, ports = m.groups()
                    _put(rows, f"{vlan.lower()} / {mac.lower()}",
                         {"vlan": vlan.lower(), "mac": mac.lower(), "type": kind.lower(),
                          "age": age, "secure": secure, "notify": notify,
                          "flags": line[:m.start(1)].strip(),
                          "ports": [_port(x.strip()) for x in ports.split(",")]})
                    continue
            raise ValueError(f"unrecognized MAC table line: {line}")
        if not header or (count is not None and count != len(rows)):
            raise ValueError("missing MAC header or mismatched count")
        return _model(rows)


class ShowSpanningTree(BaseParser):
    os = CISCO
    commands = ("show spanning-tree",)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        rows: dict[str, Any] = {}
        instance = section = ""
        cur: dict[str, Any] | None = None
        ports = False
        for line in _lines(output):
            if re.fullmatch(r"(?:VLAN|MST)\d+", line):
                instance, section, ports = line, "", False
                cur = _put(rows, instance, {"instance": instance})
                continue
            if cur is None:
                raise ValueError("missing spanning-tree instance")
            if m := re.fullmatch(r"Spanning tree enabled protocol (\S+)", line):
                cur["protocol"] = m[1]
                continue
            if m := re.fullmatch(r"(Root|Bridge) ID\s+Priority\s+(\d+)(.*)", line):
                section = m[1].lower()
                cur[section + "_priority"] = int(m[2])
                if m[3].strip():
                    cur[section + "_priority_detail"] = m[3].strip()
                continue
            if section and (m := re.fullmatch(r"Address\s+(" + _MAC + r")", line)):
                cur[section + "_mac"] = m[1].lower()
                continue
            if section == "root" and line == "This bridge is the root":
                cur["is_root"] = True
                continue
            if section == "root" and (m := re.fullmatch(r"Cost\s+(\d+)", line)):
                cur["root_cost"] = int(m[1])
                cur["is_root"] = False
                continue
            if section == "root" and (m := re.fullmatch(r"Port\s+(\d+)\s+\(([^)]+)\)", line)):
                cur["root_port"] = _port(m[2])
                cur["root_port_number"] = int(m[1])
                continue
            if section and (m := re.fullmatch(
                    r"Hello Time\s+(\d+) sec\s+Max Age\s+(\d+) sec\s+Forward Delay\s+(\d+) sec", line)):
                for key, value in zip(("hello_seconds", "max_age_seconds", "forward_delay_seconds"),
                                      m.groups(), strict=True):
                    cur[f"{section}_{key}"] = int(value)
                continue
            if m := re.fullmatch(r"Aging Time\s+(\d+)\s+sec", line):
                cur["aging_seconds"] = int(m[1])
                continue
            if " ".join(line.split()) == "Interface Role Sts Cost Prio.Nbr Type":
                ports = True
                continue
            if ports and (m := re.fullmatch(r"(\S+)\s+(\S+)\s+(\S+)\s+(\d+)\s+"
                                            r"(\d+\.\d+)\s+(.+)", line)):
                port = _port(m[1])
                _put(rows, f"{instance} / {port}", {"instance": instance, "interface": port,
                     "role": m[2], "state": m[3], "cost": int(m[4]), "priority_port": m[5],
                     "type": " ".join(m[6].split())})
                continue
            # Non-standard fields are retained verbatim, never dropped from the comparison.
            cur["other_lines"] = cur.get("other_lines", "") + " ".join(line.split()) + "\n"
        if any("protocol" not in obj or "root_mac" not in obj or "bridge_mac" not in obj
               for obj in rows.values() if "interface" not in obj):
            raise ValueError("incomplete spanning-tree instance")
        if not rows:
            raise ValueError("no spanning-tree instance")
        return _model(rows)


class ShowSpanningTreeInconsistent(BaseParser):
    os = CISCO
    commands = ("show spanning-tree inconsistentports",)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        rows: dict[str, Any] = {}
        header = False
        count: int | None = None
        for line in _lines(output):
            if " ".join(line.split()) in {"Name Interface Inconsistency",
                                          "VLAN Interface Inconsistency"}:
                header = True
            elif m := re.fullmatch(r"Number of inconsistent ports\s*\(segments\)\s*"
                                   r"in the system\s*:\s*(\d+)", line, re.I):
                count = int(m[1])
            elif header and (m := re.fullmatch(r"(\S+)\s+(\S+)\s+(.+)", line)):
                port = _port(m[2])
                _put(rows, f"{m[1]} / {port}", {"instance": m[1], "interface": port,
                     "inconsistency": m[3]})
            else:
                raise ValueError(f"unrecognized STP inconsistency: {line}")
        if not header or count != len(rows):
            raise ValueError("inconsistentports count not confirmed")
        # Count is an actual state, including a known zero.
        return _model({"summary": {"blocked_count": count, "reported": True}, **rows})


class ShowOspfInterfaceBrief(BaseParser):
    os = IOS
    commands = ("show ip ospf interface brief",)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        rows: dict[str, Any] = {}
        header = False
        for line in _lines(output):
            if " ".join(line.split()) == "Interface PID Area IP Address/Mask Cost State Nbrs F/C":
                header = True
                continue
            m = re.fullmatch(r"(\S+)\s+(\d+)\s+(\S+)\s+(\S+)\s+(\d+)\s+(\S+)\s+(\d+)/(\d+)", line)
            if not header or not m:
                raise ValueError(f"unrecognized OSPF interface row: {line}")
            port = _port(m[1])
            _put(rows, f"{m[2]} / {port}", {"interface": port, "process_id": int(m[2]),
                 "area": m[3], "ip_address": m[4], "cost": int(m[5]), "state": m[6],
                 "full_neighbors": int(m[7]), "total_neighbors": int(m[8])})
        return _model(rows)


class ShowOspfDatabase(BaseParser):
    os = IOS
    commands = ("show ip ospf database",)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        if not output.strip():
            return _model({})
        rows = parse_ospf_summary(output)
        if rows is None:
            raise ValueError("unrecognized OSPF database summary")
        return _model(rows)


class ShowStandby(BaseParser):
    os = IOS
    commands = ("show standby",)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        rows: dict[str, Any] = {}
        cur: dict[str, Any] | None = None
        for line in _lines(output):
            if m := re.fullmatch(r"(\S+) - Group (\d+)(?:\s+\(version (\d+)\))?", line):
                port = _port(m[1])
                cur = _put(rows, f"{port} / {m[2]}", {"interface": port, "group": int(m[2])})
                if m[3]:
                    cur["version"] = int(m[3])
                continue
            if cur is None:
                raise ValueError(f"unrecognized HSRP group: {line}")
            if m := re.fullmatch(r"(\d+) state changes?, last state change (.+)", line):
                cur["state_changes"] = int(m[1])
                cur["last_state_change"] = m[2]
            elif m := re.fullmatch(r"Next hello sent in ([\d.]+) secs?", line):
                cur["next_hello"] = float(m[1])
            elif m := re.fullmatch(r"(Active|Standby) router is (.+?)(?: \(expires in ([\d.]+) sec\))?", line):
                cur[m[1].lower() + "_router"] = m[2]
                if m[3]:
                    cur[m[1].lower() + "_expires"] = float(m[3])
            elif m := re.fullmatch(r"(.+?) is (.+)", line):
                key = key_of(m[1])
                if key in cur:
                    raise ValueError(f"duplicate HSRP field: {key}")
                cur[key] = m[2]
            else:
                cur["settings"] = cur.get("settings", "") + " ".join(line.split()) + "\n"
        if any("state" not in row or "virtual_ip_address" not in row for row in rows.values()):
            raise ValueError("incomplete HSRP group")
        return _model(rows)


class ShowVtpStatus(BaseParser):
    os = IOS
    commands = ("show vtp status",)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        rows: dict[str, Any] = {"system": {}}
        cur = rows["system"]
        for line in _lines(output):
            if m := re.fullmatch(r"Feature (.+):", line):
                cur = _put(rows, m[1], {})
            elif line.startswith("Configuration last modified by "):
                cur["last_modified"] = line
            elif m := re.fullmatch(r"([A-Za-z][^:]+):\s*(.*)", line):
                key = key_of(m[1])
                if key in cur:
                    raise ValueError(f"duplicate VTP field: {key}")
                cur[key] = m[2]
            elif "md5_digest" in cur and re.fullmatch(r"(?:0x[\da-fA-F]+\s*)+", line):
                cur["md5_digest"] += " " + line
            else:
                raise ValueError(f"unrecognized VTP status: {line}")
        if not rows["system"]:
            raise ValueError("empty VTP status")
        return _model(rows)


class ShowVrf(BaseParser):
    os = CISCO
    commands = ("show vrf",)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        rows: dict[str, Any] = {}
        header = ""
        current: dict[str, Any] | None = None
        for line in _lines(output):
            clean = " ".join(line.split())
            if clean == "Name Default RD Protocols Interfaces":
                header = "ios"
                continue
            if clean in {"VRF-Name VRF-ID State Reason", "VRF-Name VRF-ID State"}:
                header = "nx"
                continue
            if header == "ios":
                if m := re.fullmatch(r"(\S+)\s+(\S+)\s+(\S+)(?:\s+(.+))?", line):
                    current = _put(rows, m[1], {"vrf": m[1], "rd": m[2], "protocols": m[3],
                                    "interfaces": [_port(x) for x in (m[4] or "").split()]})
                    continue
                if current is not None and re.fullmatch(r"[A-Za-z-]+\d[\d/.]*", line):
                    current["interfaces"].append(_port(line))
                    continue
            if header == "nx" and (m := re.fullmatch(r"(\S+)\s+(\d+)\s+(\S+)(?:\s+(.+))?", line)):
                _put(rows, m[1], {"vrf": m[1], "vrf_id": int(m[2]), "state": m[3],
                                  "reason": m[4] or ""})
                continue
            raise ValueError(f"unrecognized VRF row: {line}")
        if not header:
            raise ValueError("missing VRF header")
        return _model(rows)


class ShowNeighborSummary(BaseParser):
    """Common CDP summary table, with wrapped device IDs and platform names."""
    os = CISCO
    commands = ("show cdp neighbors",)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        rows: dict[str, Any] = {}
        header = False
        pending = ""
        count: int | None = None
        # IOS uses 'Gig 0/1', Nexus often 'Eth1/1'.
        port = r"[A-Za-z][A-Za-z-]*\s*\d[\d/.:]*"
        pattern = re.compile(r"(\S+)\s+(" + port + r")\s+(\d+)\s+"
                             r"([A-Z ]+?)\s+(\S(?:.*?\S)?)\s+(" + port + r")")
        for line in _lines(output):
            if line.startswith("Capability Codes:") or (not header and " - " in line):
                continue
            if re.fullmatch(r"Device[ -]ID\s+Local (?:Intrfce|Interface)\s+Holdtme\s+"
                            r"Capability\s+Platform\s+Port ID", line, re.I):
                header = True
                continue
            if m := re.fullmatch(r"Total cdp entries displayed\s*:\s*(\d+)", line, re.I):
                count = int(m[1])
                continue
            if not header:
                raise ValueError("missing CDP header")
            candidate = f"{pending} {line}".strip()
            if m := pattern.fullmatch(candidate):
                iface, remote = _port(m[2].replace(" ", "")), _port(m[6].replace(" ", ""))
                _put(rows, f"{iface} / {m[1]} / {remote}", {"device_id": m[1],
                     "local_interface": iface, "remote_interface": remote, "holdtime": int(m[3]),
                     "capabilities": m[4].split(), "platform": m[5]})
                pending = ""
            elif not pending and len(line.split()) == 1:
                pending = line
            else:
                raise ValueError(f"unrecognized CDP row: {candidate}")
        if not header or pending or (count is not None and count != len(rows)):
            raise ValueError("incomplete CDP summary")
        return _model(rows)


class ShowLldpSummary(BaseParser):
    os = CISCO
    commands = ("show lldp neighbors",)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        rows: dict[str, Any] = {}
        header = False
        count: int | None = None
        pending = ""
        for line in _lines(output):
            if line.startswith("Capability codes:") or line.startswith("Capability Codes:") or (
                    not header and " - " in line):
                continue
            if re.fullmatch(r"Device[ -]ID\s+Local (?:Intf|Interface)\s+Hold-?time\s+"
                            r"Capability\s+Port ID", line, re.I):
                header = True
                continue
            if m := re.fullmatch(r"Total (?:entries displayed|lldp entries displayed)\s*:\s*(\d+)",
                                 line, re.I):
                count = int(m[1])
                continue
            candidate = f"{pending} {line}".strip()
            m = re.fullmatch(r"(\S+)\s+(\S+)\s+(\d+)\s+([A-Z, ]+)\s+(\S+)", candidate)
            if header and m:
                iface, remote = _port(m[2]), _port(m[5])
                _put(rows, f"{iface} / {m[1]} / {remote}", {"device_id": m[1],
                     "local_interface": iface, "remote_interface": remote, "holdtime": int(m[3]),
                     "capabilities": re.split(r"[,\s]+", m[4].strip())})
                pending = ""
            elif header and not pending and len(line.split()) == 1:
                pending = line
            else:
                raise ValueError(f"unrecognized LLDP row: {candidate}")
        if not header or pending or (count is not None and count != len(rows)):
            raise ValueError("incomplete LLDP summary")
        return _model(rows)


class ShowRouteSummary(BaseParser):
    os = IOS
    commands = ("show ip route summary",)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        rows: dict[str, Any] = {}
        header = False
        table = "default"
        for line in _lines(output):
            if m := re.fullmatch(r"IP routing table name is (\S+)(?:\s+\(.*\))?", line):
                table = m[1]
                header = False
                continue
            if m := re.fullmatch(r"IP routing table maximum-paths is (\d+)", line):
                _put(rows, f"{table} / settings", {"maximum_paths": int(m[1])})
                continue
            if " ".join(line.split()) in {"Route Source Networks Subnets Replicates Overhead Memory (bytes)",
                                         "Route Source Networks Subnets Overhead Memory (bytes)"}:
                header = True
                continue
            if header and (m := re.fullmatch(r"(.+?)\s+(\d+)\s+(\d+)\s+(?:(\d+)\s+)?(\d+)\s+(\d+)", line)):
                values: dict[str, Any] = {"vrf": table, "source": m[1], "networks": int(m[2]),
                                          "subnets": int(m[3]), "overhead": int(m[5]),
                                          "memory_bytes": int(m[6])}
                if m[4] is not None:
                    values["replicates"] = int(m[4])
                _put(rows, f"{table} / {m[1]}", values)
                continue
            raise ValueError(f"unrecognized route summary: {line}")
        if not header or not rows:
            raise ValueError("empty route summary")
        return _model(rows)


class ShowRedundancy(BaseParser):
    os = IOS
    commands = ("show redundancy", "show redundancy states")

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        rows: dict[str, Any] = {"system": {}}
        current = rows["system"]
        # Only named fields; unknown lines are retained so their changes remain visible.
        for line in _lines(output):
            if line in {"Redundant System Information", "Current Processor Information",
                        "Peer Processor Information"}:
                current = _put(rows, line, {})
                continue
            if m := re.fullmatch(r"([A-Za-z][\w /()_-]*?)\s*[:=]\s*(.*)", line):
                key = key_of(m[1])
                if key in current:
                    raise ValueError(f"duplicate redundancy field: {key}")
                current[key] = m[2]
            else:
                current["other_lines"] = current.get("other_lines", "") + line + "\n"
        if not any("operating_redundancy_mode" in row or "my_state" in row or
                   "configured_redundancy_mode" in row for row in rows.values()):
            raise ValueError("unrecognized redundancy output")
        return _model(rows)


class ShowModule(BaseParser):
    os = CISCO
    commands = ("show module",)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        rows: dict[str, Any] = {}
        header = ""
        extra: list[str] = []
        for line in _lines(output):
            clean = " ".join(line.split())
            if clean in {"Mod Ports Module-Type Model Status", "Mod Ports Card Type Model Serial No."}:
                header = "status" if clean.endswith("Status") else "serial"
                continue
            if clean.startswith("Mod ") or clean.startswith("Mod# "):
                header = ""
            if header:
                m = re.fullmatch(r"(\d+)\s+(\d+)\s+(.+?)\s{2,}(\S+)\s+(\S+)", line)
                if not m:
                    raise ValueError(f"unrecognized module row: {line}")
                _put(rows, m[1], {"module": int(m[1]), "ports": int(m[2]),
                     "type": " ".join(m[3].split()), "model": m[4], header: m[5]})
            else:
                extra.append(clean)
        if not rows:
            raise ValueError("missing module table")
        if extra:
            rows["supplementary"] = {"details": "\n".join(extra)}
        return _model(rows)


class ShowSpanningTreeDetail(BaseParser):
    os = IOS
    commands = ("show spanning-tree detail",)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        rows: dict[str, Any] = {}
        instance = ""
        cur: dict[str, Any] | None = None
        for line in _lines(output):
            if m := re.fullmatch(r"((?:VLAN|MST)\d+) is executing the (\S+) compatible "
                                 r"Spanning Tree protocol", line, re.I):
                instance = m[1].upper()
                cur = _put(rows, instance, {"instance": instance, "protocol": m[2]})
                continue
            if m := re.fullmatch(r"Port (\d+) \(([^)]+)\) of ((?:VLAN|MST)\d+) is (.+)", line):
                iface = _port(m[2])
                if m[3].upper() != instance or not instance:
                    raise ValueError("STP port without matching instance")
                cur = _put(rows, f"{instance} / {iface}", {"instance": instance, "interface": iface,
                           "port_number": int(m[1]), "state": m[4]})
                continue
            if cur is None:
                raise ValueError(f"unrecognized spanning-tree detail header: {line}")
            if m := re.fullmatch(r"Number of topology changes (\d+) last change occurred (.+)", line):
                cur["topology_changes"] = int(m[1])
                cur["last_topology_change"] = m[2]
            elif m := re.fullmatch(r"Number of transitions to forwarding state:\s*(\d+)", line):
                cur["forwarding_transitions"] = int(m[1])
            elif m := re.fullmatch(r"BPDU: sent (\d+), received (\d+)", line):
                cur["bpdu_sent"], cur["bpdu_received"] = int(m[1]), int(m[2])
            else:
                cur["details"] = cur.get("details", "") + " ".join(line.split()) + "\n"
        if not rows:
            raise ValueError("no recognized STP detail instances")
        return _model(rows)

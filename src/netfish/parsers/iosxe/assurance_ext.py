"""Native IOS operational parsers for snapshot assurance.

Recognized timers are separate from operational state. Unknown EtherChannel
lines are retained as evidence, not silently discarded.
"""
from __future__ import annotations

import re
from typing import Any

from ...base import BaseParser
from ...normalize import interface_name
from ...rawnorm import _LACP_FIELDS

_DURATION = r"(\d+)d:(\d+)h:(\d+)m:(\d+)s"
_AGE = re.compile(r"Age of the (port in the current state|Port-channel)\s*[:=]\s*"
                  + _DURATION, re.I)
_EVENT = re.compile(r"Time since last port (bundled|un-bundled):\s*"
                    + _DURATION + r"\s+(\S+)", re.I)
_ASSIGN = re.compile(r"([\w][\w /-]*?)\s*=\s*(.*?)(?=\s{2,}[\w][\w /-]*?\s*=|$)")
_SOURCE = re.compile(r"(\d{1,3}(?:\.\d{1,3}){3})\s+(\d+)\s+(\S+)")
_LACP_HEADERS = {"LACPDUs Marker Marker Response LACPDUs",
                 "Port Sent Recv Sent Recv Sent Recv Pkts Err"}


def _seconds(parts: tuple[str, ...]) -> int:
    d, h, m, s = map(int, parts)
    return d * 86400 + h * 3600 + m * 60 + s


def _clean(line: str) -> str:
    return " ".join(line.split())


def _put(objects: dict[str, Any], key: str, values: dict[str, Any]) -> dict[str, Any]:
    if key in objects:
        raise ValueError(f"duplicate object: {key}")
    objects[key] = values
    return values


class ShowEtherchannelDetail(BaseParser):
    os = ("ios", "iosxe")
    commands = ("show etherchannel detail",)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        objects: dict[str, Any] = {}
        group = ""
        port = ""
        channel = ""
        table = ""
        cur: dict[str, Any] | None = None
        for raw in output.splitlines():
            line = raw.strip()
            if not line or re.fullmatch(r"[-+ ]+", line):
                continue
            if line.startswith("Channel-group listing:"):
                continue
            if m := re.fullmatch(r"Group:\s*(\d+)", line):
                group, port, channel, table = m[1], "", "", ""
                cur = _put(objects, f"Group {group}", {"group": int(group)})
                continue
            if cur is None:
                raise ValueError(f"unrecognized EtherChannel header: {line}")
            if m := re.fullmatch(r"Port:\s*(\S+)", line):
                port, channel, table = str(interface_name(m[1])), "", ""
                cur = _put(objects, f"Group {group} / {port}", {"interface": port})
                continue
            if m := re.fullmatch(r"Port-channel:\s*(\S+)(?:\s+(.*))?", line):
                channel, port, table = str(interface_name(m[1])), "", ""
                cur = _put(objects, f"Group {group} / {channel}",
                           {"port_channel": channel, "aggregator": m[2] or ""})
                continue
            if line in {"Ports in the group:", "Port-channels in the group:"}:
                table = ""
                continue
            if line in {"Local information:", "Partner's information:",
                        "Ports in the Port-channel:"}:
                table = {"Local information:": "local", "Partner's information:": "partner",
                         "Ports in the Port-channel:": "members"}[line]
                continue
            if line.startswith("Flags:") or line.startswith("A - Device is in active mode."):
                continue
            clean = _clean(line)
            if clean in {"LACP port Admin Oper Port Port",
                         "Port Flags State Priority Key Key Number State",
                         "Port Flags Priority Dev ID Age key Key Number State",
                         "Index Load Port EC state No of bits"}:
                continue
            cells = line.split()
            if table == "local" and port and len(cells) == 8 and interface_name(cells[0]) == port:
                for field, value in zip(("flags", "state", "priority", "admin_key",
                                         "oper_key", "port_number", "port_state"),
                                        cells[1:], strict=True):
                    cur["local_" + field] = value
                continue
            if (table == "partner" and port and len(cells) == 9
                    and interface_name(cells[0]) == port and re.fullmatch(r"\d+s", cells[4])):
                for field, value in zip(("flags", "priority", "device_id", "age", "admin_key",
                                         "oper_key", "port_number", "port_state"),
                                        cells[1:], strict=True):
                    cur["partner_" + field] = int(value[:-1]) if field == "age" else value
                continue
            if table == "members" and channel and len(cells) == 5 and cells[0].isdigit():
                member = str(interface_name(cells[2]))
                _put(objects, f"Group {group} / {channel} / {member}",
                     {"interface": member, "index": int(cells[0]), "load": cells[1],
                      "ec_state": cells[3], "bits": int(cells[4])})
                continue
            if m := _AGE.fullmatch(line):
                field = "state_age_seconds" if port else "channel_age_seconds"
                if field in cur:
                    raise ValueError(f"duplicate age: {field}")
                cur[field] = _seconds(m.groups()[1:])
                continue
            if m := _EVENT.fullmatch(line):
                event = "last_unbundle" if m[1].lower() == "un-bundled" else "last_bundle"
                if event + "_age_seconds" in cur:
                    raise ValueError(f"duplicate event: {event}")
                cur[event + "_age_seconds"] = _seconds(m.groups()[1:5])
                cur[event + "_port"] = interface_name(m[6])
                continue
            if m := re.fullmatch(r"Ports:\s*(\d+)\s+Maxports\s*=\s*(\d+)", line):
                cur.update(ports=int(m[1]), max_ports=int(m[2]))
                continue
            if m := re.fullmatch(r"Port-channels:\s*(\d+)\s+Max Port-channels\s*=\s*(\d+)", line):
                cur.update(port_channels=int(m[1]), max_port_channels=int(m[2]))
                continue
            if m := re.fullmatch(r"(Protocol|Minimum Links):\s*(.+)", line):
                cur[m[1].lower().replace(" ", "_")] = m[2]
                continue
            pairs = list(_ASSIGN.finditer(line))
            if pairs and pairs[0].start() == 0 and pairs[-1].end() == len(line):
                for p in pairs:
                    name = p[1].strip().lower().replace(" ", "_").replace("/", "_")
                    value = _clean(p[2])
                    if name in cur:
                        raise ValueError(f"duplicate EtherChannel field: {name}")
                    cur[name] = value
                    if port and name == "port_state":
                        cur["bundled"] = "In-Bndl" in value.split()
                continue
            # Preserve unfamiliar forms as static text instead of reporting false PASS.
            cur["other_lines"] = cur.get("other_lines", "") + clean + "\n"
        if not objects:
            raise ValueError("no recognized EtherChannel groups")
        return {"objects": objects}


class ShowLacpCounters(BaseParser):
    os = ("ios", "iosxe")
    commands = ("show lacp counters",)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        group = ""
        objects: dict[str, Any] = {}
        for raw in output.splitlines():
            line = _clean(raw)
            if not line or line in _LACP_HEADERS or re.fullmatch(r"[- ]+", line):
                continue
            if m := re.fullmatch(r"Channel group:\s*(\d+)", line):
                group = m[1]
                continue
            if group and (m := re.fullmatch(r"(\S+)\s+(\d+(?:\s+\d+){6})", line)):
                port = str(interface_name(m[1]))
                _put(objects, f"Group {group} / {port}",
                     {"group": int(group), "interface": port,
                      **dict(zip(_LACP_FIELDS, map(int, m[2].split()), strict=True))})
            else:
                raise ValueError(f"unrecognized LACP counter row: {line}")
        if not objects:
            raise ValueError("no recognized LACP counter rows")
        return {"objects": objects}


class ShowIpProtocols(BaseParser):
    os = ("ios", "iosxe")
    commands = ("show ip protocols",)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        objects: dict[str, Any] = {}
        protocol = ""
        cur: dict[str, Any] | None = None
        sources = False
        for raw in output.splitlines():
            line = _clean(raw)
            if not line:
                continue
            if line.startswith("*** IP Routing is ") and not protocol:
                _put(objects, "system", {"routing_status": line})
                continue
            if m := re.fullmatch(r'Routing Protocol is "([^"]+)"', line):
                protocol, sources = m[1], False
                cur = _put(objects, protocol, {"protocol": protocol})
                continue
            if cur is None:
                raise ValueError(f"unrecognized IP protocols output: {line}")
            if line == "Routing Information Sources:":
                sources = True
                continue
            if sources and line == "Gateway Distance Last Update":
                continue
            if sources and (m := _SOURCE.fullmatch(line)):
                _put(objects, f"{protocol} / {m[1]}",
                     {"gateway": m[1], "distance": int(m[2]), "last_update": m[3]})
                continue
            sources = False
            # Keep all other operational settings, including configured timers.
            indent = raw[:len(raw) - len(raw.lstrip())]
            cur["settings"] = cur.get("settings", "") + indent + line + "\n"
        if not objects:
            raise ValueError("no recognized routing protocol information")
        return {"objects": objects}


class ShowSpanningTreeBlockedports(BaseParser):
    os = ("ios", "iosxe")
    commands = ("show spanning-tree blockedports",)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        objects: dict[str, Any] = {}
        count: int | None = None
        header = False
        for raw in output.splitlines():
            line = _clean(raw)
            if not line or re.fullmatch(r"[- ]+", line):
                continue
            if line == "Name Blocked Interfaces List":
                header = True
                continue
            if m := re.fullmatch(r"Number of blocked ports \(segments\) in the system\s*:\s*(\d+)",
                                 line):
                count = int(m[1])
                continue
            if header and (m := re.fullmatch(r"(\S+)\s+(.+)", line)):
                for token in m[2].split(","):
                    port = str(interface_name(token.strip()))
                    if not re.fullmatch(r"[A-Za-z][-A-Za-z]*\d+(?:[/.]\d+)*", port):
                        raise ValueError(f"unrecognized blocked port: {port}")
                    _put(objects, f"{m[1]} / {port}", {"instance": m[1], "interface": port})
            else:
                raise ValueError(f"unrecognized STP blockedports row: {line}")
        if not header or count != len(objects):
            raise ValueError("STP blocked port count does not match rows")
        return {"objects": objects}

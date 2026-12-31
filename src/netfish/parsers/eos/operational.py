# ruff: noqa: E501
"""Native EOS operational evidence; unsupported formats fall back to other parsers."""
from __future__ import annotations

import re
from typing import Any

from ...base import BaseParser
from ...normalize import interface_name
from .._util import key_of
from ..cisco_operational import _lines, _model, _put


def port(value: str) -> str:
    return str(interface_name(value.strip().strip('"')))


class ShowLldpNeighborsDetail(BaseParser):
    os = ("eos",)
    commands = ("show lldp neighbors detail",)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        rows: dict[str, Any] = {}
        local = ""
        current: dict[str, Any] | None = None
        expected = seen = 0
        recognized = False

        def finish() -> None:
            nonlocal current
            if current is not None:
                if not current.get("port_id") or not (current.get("system_name") or current.get("chassis_id")):
                    raise ValueError("incomplete EOS LLDP neighbor")
                key = f"{current['local_interface']}|{current.get('system_name') or current['chassis_id']}|{current['port_id']}"
                _put(rows, key, current)
                current = None

        for raw in _lines(output):
            line = raw.strip()
            if m := re.fullmatch(r"Interface (\S+) detected (\d+) LLDP neighbors?:", line, re.I):
                finish()
                if seen != expected:
                    raise ValueError("LLDP neighbor count mismatch")
                local, expected, seen = port(m[1]), int(m[2]), 0
                recognized = True
                continue
            if m := re.match(r"Neighbor\s+(.+?),\s*age\s+(\d+)\s+seconds?", line, re.I):
                finish()
                if not local:
                    raise ValueError("LLDP neighbor without local interface")
                current = {"local_interface": local, "age": int(m[2]), "management_addresses": []}
                seen += 1
                continue
            if current is None:
                if line.lower().startswith("last table change") or line.lower().startswith("number of"):
                    continue
                if not recognized:
                    raise ValueError("unrecognized EOS LLDP header")
                continue
            clean = line.lstrip("- ").strip()
            label, sep, val = clean.partition(":")
            field = key_of(label)
            val = val.strip().strip('"')
            if field in {"chassis_id", "port_id", "system_name", "port_description", "system_description"} and sep:
                current[field] = val
            elif field in {"system_capabilities", "enabled_capabilities"} and sep:
                current[field] = [v.strip() for v in val.split(",")]
            elif field == "management_address" and sep:
                current["management_addresses"].append(val)
            elif field in {"time_to_live", "ttl"} and sep and (m := re.search(r"\d+", val)):
                current["time_remaining"] = int(m[0])
            elif clean.startswith("Discovered"):
                # Age is operational telemetry, not identity.
                continue
            elif field not in {"chassis_id_type", "port_id_type", "management_address_subtype",
                               "interface_number", "interface_numbering_subtype", "oid"}:
                current["details"] = current.get("details", "") + clean + "\n"
        finish()
        if not recognized or seen != expected:
            raise ValueError("unrecognized or incomplete LLDP detail")
        return {"neighbors": rows}


class ShowLldpNeighbors(BaseParser):
    os = ("eos",)
    commands = ("show lldp neighbors",)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        rows: dict[str, Any] = {}
        header = False
        for line in _lines(output):
            clean = " ".join(line.split())
            if clean.lower() in {"port neighbor device id neighbor port id ttl",
                                 "port neighbor device id neighbor port id ttl (sec)"}:
                header = True
                continue
            if not header and re.match(r"(?i)(last table change|number of)", clean):
                continue
            m = re.fullmatch(r"(\S+)\s+(\S+)\s+(\S+)\s+(\d+)", clean)
            if not header or not m:
                raise ValueError("unrecognized EOS LLDP summary")
            _put(rows, f"{port(m[1])}|{m[2]}|{port(m[3])}", {
                "local_interface": port(m[1]), "system_name": m[2],
                "port_id": port(m[3]), "holdtime": int(m[4])})
        if not header:
            raise ValueError("missing LLDP header")
        return _model(rows)


class ShowInterfaceStatus(BaseParser):
    os = ("eos",)
    commands = ("show interfaces status", "show interface status")

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        rows: dict[str, Any] = {}
        header = False
        for line in _lines(output):
            if " ".join(line.split()).lower() == "port name status vlan duplex speed type":
                header = True
                continue
            m = re.fullmatch(r"(\S+)\s+(.*?)\s*(connected|notconnect|disabled|errdisabled|"
                             r"err-disabled|inactive|suspended|xcvrAbsent|up|down)\s+(\S+)\s+(\S+)\s+(\S+)\s+(.+)", line, re.I)
            if not header or not m:
                raise ValueError("unrecognized EOS interface status row")
            name = port(m[1])
            _put(rows, name, {"name": m[2].strip(), "status": m[3], "vlan": m[4],
                              "duplex": m[5], "speed": m[6], "type": m[7]})
        if not header:
            raise ValueError("missing interface status header")
        return {"interfaces": rows}


class ShowInterfaceDescription(BaseParser):
    os = ("eos",)
    commands = ("show interfaces description", "show interface description")

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        rows: dict[str, Any] = {}
        header = False
        for line in _lines(output):
            if " ".join(line.split()).lower() == "interface status protocol description":
                header = True
                continue
            m = re.fullmatch(r"(\S+)\s+(up|down|admin down|administratively down)\s+(\S+)(?:\s+(.*))?", line, re.I)
            if not header or not m:
                raise ValueError("unrecognized EOS interface description")
            _put(rows, port(m[1]), {"status": m[2], "protocol": m[3], "description": m[4] or ""})
        if not header:
            raise ValueError("missing interface description header")
        return {"interfaces": rows}


class ShowInterfaceErrors(BaseParser):
    os = ("eos",)
    commands = ("show interfaces counters errors", "show interface counters errors")
    names = {"FCS": "fcs_errors", "Align": "alignment_errors", "Symbol": "symbol_errors",
             "Rx": "rx_errors", "Runts": "runts", "Giants": "giants", "Tx": "tx_errors"}

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        rows: dict[str, Any] = {}
        fields: list[str] = []
        for line in _lines(output):
            tokens = line.split()
            if tokens[0] == "Port" and all(x in self.names for x in tokens[1:]):
                fields = [self.names[x] for x in tokens[1:]]
                continue
            if not fields or len(tokens) != len(fields) + 1 or not all(x.isdecimal() for x in tokens[1:]):
                raise ValueError("unrecognized EOS interface counter row")
            _put(rows, port(tokens[0]), {"interface": port(tokens[0]),
                                        **dict(zip(fields, map(int, tokens[1:]), strict=True))})
        if not fields:
            raise ValueError("missing counter header")
        return _model(rows)


class ShowMlag(BaseParser):
    os = ("eos",)
    commands = ("show mlag",)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        fields: dict[str, Any] = {}
        section = ""
        for line in _lines(output):
            if line.lower() in {"mlag configuration:", "mlag status:", "mlag ports:"}:
                section = key_of(line.rstrip(":"))
                continue
            m = re.fullmatch(r"([A-Za-z][\w -]+?)\s*:\s*(.*)", line)
            if not m:
                raise ValueError("unrecognized MLAG line")
            k = key_of(m[1])
            if k in fields:
                k = section + "_" + k
            if not k or k in fields:
                raise ValueError("duplicate MLAG field")
            fields[k] = m[2]
        if "domain_id" not in fields or "state" not in fields:
            raise ValueError("missing MLAG domain or state")
        return _model({"domain": fields})


class ShowMlagInterfaces(BaseParser):
    os = ("eos",)
    commands = ("show mlag interfaces",)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        rows: dict[str, Any] = {}
        header = False
        for line in _lines(output):
            if " ".join(line.split()).lower() == "mlag desc state local remote status":
                header = True
                continue
            m = re.fullmatch(r"(\d+)\s+(.*?)\s*(active-full|active-partial|inactive|disabled|"
                             r"configured|active)\s+(\S+)\s+(\S+)\s+(\S+)", line, re.I)
            if not header or not m:
                raise ValueError("unrecognized MLAG interface")
            _put(rows, m[1], {"description": m[2], "state": m[3],
                              "local": port(m[4]), "remote": port(m[5]), "status": m[6]})
        if not header:
            raise ValueError("missing MLAG interfaces header")
        return _model(rows)


class ShowVxlanVtep(BaseParser):
    os = ("eos",)
    commands = ("show vxlan vtep",)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        import ipaddress

        rows: dict[str, Any] = {}
        header = False
        count: int | None = None
        for line in _lines(output):
            if " ".join(line.split()).lower() == "vtep ip address":
                header = True
                continue
            if m := re.fullmatch(r"Total number of remote VTEPs:\s*(\d+)", line, re.I):
                count = int(m[1])
                continue
            if not header:
                raise ValueError("unrecognized VTEP header")
            ip = str(ipaddress.ip_address(line))
            _put(rows, ip, {"peer_ip": ip})
        if not header or (count is not None and count != len(rows)):
            raise ValueError("incomplete VTEP table")
        return _model(rows)


class ShowPortChannelSummary(BaseParser):
    os = ("eos",)
    commands = ("show port-channel summary",)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        rows: dict[str, Any] = {}
        header = False
        group = ""
        for line in _lines(output):
            clean = " ".join(line.split())
            if clean.lower() in {"group port-channel protocol ports", "group port-channel protocol member ports"}:
                header = True
                continue
            if not header:
                if "Flags:" in clean or " - " in clean or "Number of" in clean:
                    continue
                raise ValueError("unrecognized EOS port-channel legend")
            if m := re.fullmatch(r"(\d+)\s+(\S+?)\(([A-Za-z+*-]+)\)\s+(\S+)(?:\s+(.*))?", line):
                group = port(m[2])
                _put(rows, group, {"group": int(m[1]), "flags": m[3], "protocol": m[4]})
                tail = m[5] or ""
            else:
                tail = line
            if not group:
                raise ValueError("member without port-channel")
            for token in tail.split():
                if token == "--":
                    continue
                m = re.fullmatch(r"(\S+?)\(([A-Za-z+*-]+)\)", token)
                if not m:
                    raise ValueError("unrecognized EOS port-channel member")
                _put(rows, f"{group}/{port(m[1])}", {"interface": port(m[1]),
                                                     "flags": m[2], "bundled": "P" in m[2]})
        if not header:
            raise ValueError("missing port-channel header")
        return _model(rows)


class ShowMacAddressTable(BaseParser):
    os = ("eos",)
    commands = ("show mac address-table", "show mac address-table dynamic",
                "show mac address-table static")

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        rows: dict[str, Any] = {}
        header = False
        for line in _lines(output):
            clean = " ".join(line.split())
            if clean.lower() == "mac address table" or clean.startswith("Total Mac Addresses"):
                continue
            if clean.lower() in {"vlan mac address type ports moves last move",
                                 "vlan mac address type ports"}:
                header = True
                continue
            m = re.fullmatch(r"(\d+|All)\s+([\da-fA-F.]{14})\s+(\S+)\s+(\S+)"
                             r"(?:\s+(\d+)\s+(.+))?", line)
            if not header or not m:
                raise ValueError("unrecognized EOS MAC table row")
            data: dict[str, Any] = {"vlan": m[1], "mac": m[2].lower(),
                                    "type": m[3], "port": port(m[4])}
            if m[5] is not None:
                data.update(moves=int(m[5]), last_move=m[6])
            _put(rows, f"{m[1]}/{m[2]}", data)
        if not header:
            raise ValueError("missing MAC header")
        return _model(rows)


class ShowVrf(BaseParser):
    os = ("eos",)
    commands = ("show vrf",)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        rows: dict[str, Any] = {}
        header = False
        current: dict[str, Any] | None = None
        for line in _lines(output):
            clean = " ".join(line.split())
            if clean.lower() == "vrf rd protocols state interfaces":
                header = True
                continue
            if not header and " - " in clean:
                continue
            m = re.fullmatch(r"(\S+)\s+(\S+)\s+(\S+)\s+(\S+)(?:\s+(.+))?", clean)
            if header and m:
                current = _put(rows, m[1], {"vrf": m[1], "rd": m[2], "protocols": m[3],
                                            "state": m[4], "interfaces": (m[5] or "").split(",")})
            elif header and current is not None and re.fullmatch(r"[A-Za-z][\w/.]+(?:,\s*[\w/.]+)*", clean):
                current["interfaces"].extend(clean.split(","))
            else:
                raise ValueError("unrecognized EOS VRF row")
        if not header:
            raise ValueError("missing VRF header")
        for r in rows.values():
            r["interfaces"] = sorted(port(x) for x in r["interfaces"] if x.strip())
        return _model(rows)


class ShowVxlanVni(BaseParser):
    os = ("eos",)
    commands = ("show vxlan vni",)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        rows: dict[str, Any] = {}
        header = ""
        for line in _lines(output):
            clean = " ".join(line.split())
            if clean.lower() in {"vni to vlan mapping", "vni to vrf mapping"}:
                continue
            if clean.lower() in {"vni vlan source interface", "vni vrf source interface"}:
                header = clean.split()[1].lower()
                continue
            m = re.fullmatch(r"(\d+)\s+(\S+)\s+(\S+)\s+(\S+)", clean)
            if not header or not m:
                raise ValueError("unrecognized EOS VNI mapping")
            _put(rows, f"{header}/{m[1]}", {"vni": int(m[1]), header: m[2],
                                             "source": m[3], "interface": port(m[4])})
        if not header:
            raise ValueError("missing VNI header")
        return _model(rows)

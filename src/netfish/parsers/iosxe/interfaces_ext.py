"""Cisco IOS / IOS-XE interface commands (0.3.1).

* ``show interfaces``                  - state, L1/L2 attributes and counters
* ``show interfaces status``           - Catalyst port status table
* ``show interfaces description``      - status / protocol / description table
* ``show interfaces switchport``       - administrative and operational switchport
* ``show interfaces trunk``            - trunk ports and their VLAN lists
* ``show interfaces counters errors``  - per-port error counter tables (also EOS)
* ``show interfaces transceiver detail`` - optical values with the module's thresholds

Values are taken from the output as printed; nothing is invented. Fields the
device does not print are absent.
"""

from __future__ import annotations

import re
from typing import Any, ClassVar

from ...base import BaseParser
from .._util import SEPARATOR, header_positions, key_of, to_float, to_int

# --------------------------------------------------------------------------- #
# show interfaces
# --------------------------------------------------------------------------- #
_HEAD = re.compile(
    r"^(?P<name>\S+) is (?P<admin>administratively down|up|down|deleted|reset|testing|"
    r"dormant|standby mode|initializing)(?:\s*\([^)]*\))?\s*,\s*line protocol is "
    r"(?P<proto>up|down|testing|dormant|unknown|notpresent|not present)"
    r"(?:\s*\((?P<reason>[^)]*)\))?")
_HW = re.compile(r"^Hardware is (?P<hw>[^,]+?)(?:,\s*address is (?P<mac>[0-9a-fA-F.]+)"
                 r"(?:\s*\(bia (?P<bia>[0-9a-fA-F.]+)\))?)?\s*$")
_DESC = re.compile(r"^Description:\s?(?P<d>.*)$")
_INET = re.compile(r"^Internet address is (?P<ip>[\d.]+/\d+)")
_MTU = re.compile(r"^MTU (?P<mtu>\d+) bytes(?:, BW (?P<bw>\d+) Kbit(?:/sec)?)?"
                  r"(?:, DLY (?P<dly>\d+) usec)?")
_ENCAP = re.compile(r"^Encapsulation (?P<enc>[^,]+)")
_DUPLEX = re.compile(
    r"^(?P<duplex>(?:[Ff]ull|[Hh]alf|[Aa]uto)[ -]?[Dd]uplex|Unknown|[Aa]uto-duplex)\s*,\s*"
    r"(?P<speed>[^,]+?)\s*(?:,(?P<rest>.*))?$")
_MEDIA = re.compile(r"media type is (?P<media>.+?)\s*$")
_CLEAR = re.compile(r'^Last clearing of "show interface" counters (?P<when>.+)$')
_QUEUE = re.compile(r"^Input queue: (?P<size>\d+)/(?P<max>\d+)/(?P<drops>\d+)/(?P<flushes>\d+)"
                    r".*?(?:Total output drops: (?P<out>\d+))?\s*$")
_RATE = re.compile(r"^(?P<period>\d+ (?:minute|second)s?) (?P<dir>input|output) rate "
                   r"(?P<bps>\d+) bits/sec, (?P<pps>\d+) packets/sec")
_RECV = re.compile(r"^Received (?P<b>\d+) broadcasts \((?P<m>\d+)(?: IP)? multicasts?\)")
_OUTB = re.compile(r"^Output (?P<b>\d+) broadcasts \((?P<m>\d+)(?: IP)? multicasts?\)")
_COUNTER_PART = re.compile(r"^(?P<n>\d+)\s+(?P<name>[A-Za-z][A-Za-z0-9 ()-]*?)\s*$")

_RENAME = {
    "input_errors": "in_errors", "crc": "in_crc", "frame": "in_frame",
    "overrun": "in_overrun", "ignored": "in_ignored", "abort": "in_abort",
    "runts": "in_runts", "giants": "in_giants", "throttles": "in_throttles",
    "no_buffer": "in_no_buffer", "watchdog": "in_watchdog", "multicast": "in_mac_multicast",
    "pause_input": "in_mac_pause", "input_packets_with_dribble_condition_detected":
        "in_dribble", "output_errors": "out_errors", "collisions": "out_collisions",
    "interface_resets": "interface_resets", "underruns": "out_underruns",
    "babbles": "out_babbles", "late_collision": "out_late_collision",
    "deferred": "out_deferred", "lost_carrier": "out_lost_carrier",
    "no_carrier": "out_no_carrier", "pause_output": "out_mac_pause",
    "output_buffer_failures": "out_buffer_failures",
    "output_buffers_swapped_out": "out_buffers_swapped_out",
    "unknown_protocol_drops": "unknown_protocol_drops",
}


class ShowInterfaces(BaseParser):
    os = ("iosxe", "ios")
    commands = ("show interfaces",)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        out: dict[str, Any] = {}
        cur: dict[str, Any] | None = None
        for raw in output.splitlines():
            line = raw.strip()
            if not line:
                continue
            m = _HEAD.match(raw.rstrip()) if not raw[:1].isspace() else None
            if m:
                cur = out[m.group("name")] = {
                    "admin_state": "down" if m.group("admin") == "administratively down"
                    else "up", "link_state": m.group("admin"),
                    "line_protocol": m.group("proto").replace(" ", ""), "counters": {}}
                if m.group("reason"):
                    cur["line_protocol_reason"] = m.group("reason").strip()
                continue
            if cur is None:
                continue
            if m := _HW.match(line):
                cur["hardware"] = m.group("hw").strip()
                if m.group("mac"):
                    cur["mac_address"] = m.group("mac")
                if m.group("bia"):
                    cur["burned_in_address"] = m.group("bia")
            elif m := _DESC.match(line):
                cur["description"] = m.group("d").strip()
            elif m := _INET.match(line):
                cur["ipv4"] = m.group("ip")
            elif m := _MTU.match(line):
                cur["mtu"] = int(m.group("mtu"))
                if m.group("bw"):
                    cur["bandwidth_kbps"] = int(m.group("bw"))
                if m.group("dly"):
                    cur["delay_usec"] = int(m.group("dly"))
            elif m := _ENCAP.match(line):
                cur["encapsulation"] = m.group("enc").strip()
            elif (m := _DUPLEX.match(line)) and "duplex" not in cur:
                cur["duplex"] = m.group("duplex").lower().replace(" ", "-")
                cur["speed"] = m.group("speed").strip()
                mm = _MEDIA.search(m.group("rest") or "")
                if mm:
                    cur["media_type"] = mm.group("media")
            elif m := _CLEAR.match(line):
                cur["last_clearing"] = m.group("when").strip()
            elif m := _QUEUE.match(line):
                c = cur["counters"]
                c["in_queue_drops"] = int(m.group("drops"))
                c["in_queue_flushes"] = int(m.group("flushes"))
                if m.group("out") is not None:
                    c["out_drops"] = int(m.group("out"))
            elif m := _RATE.match(line):
                rates = cur.setdefault("rates", {})
                prefix = "in" if m.group("dir") == "input" else "out"
                rates[f"{prefix}_bps"] = int(m.group("bps"))
                rates[f"{prefix}_pps"] = int(m.group("pps"))
                rates["period"] = m.group("period")
            elif m := _RECV.match(line):
                cur["counters"]["in_broadcasts"] = int(m.group("b"))
                cur["counters"]["in_multicasts"] = int(m.group("m"))
            elif m := _OUTB.match(line):
                cur["counters"]["out_broadcasts"] = int(m.group("b"))
                cur["counters"]["out_multicasts"] = int(m.group("m"))
            elif line[0].isdigit():
                self._counters(line, cur["counters"])
        return {"interfaces": out} if out else {}

    @staticmethod
    def _counters(line: str, c: dict[str, Any]) -> None:
        parts = [p.strip() for p in line.split(",")]
        if "packets input" in line:
            names = {"packets input": "in_pkts", "bytes": "in_octets", "no buffer": "in_no_buffer"}
        elif "packets output" in line:
            names = {"packets output": "out_pkts", "bytes": "out_octets",
                     "underruns": "out_underruns"}
        else:
            names = {}
        for part in parts:
            m = _COUNTER_PART.match(part)
            if not m:
                continue
            name = m.group("name").strip()
            key = names.get(name) or _RENAME.get(key_of(name)) or key_of(name)
            c[key] = int(m.group("n"))


# --------------------------------------------------------------------------- #
# show interfaces status
# --------------------------------------------------------------------------- #
_DUPLEX_WORDS = ("auto", "full", "half", "a-full", "a-half")


_STATUS_WORD = re.compile(
    r"^(connected|notconnect|disabled|err-disabled|inactive|monitoring|suspended|sfpAbsent|"
    r"xcvrAbsent|noOperMem|faulty|notPresent|linkFlapE|bpduguard|psecure-err|"
    r"err-disable)(:.*)?$", re.IGNORECASE)


class ShowInterfacesStatus(BaseParser):
    """Columns are found from the right (duplex, speed, type) and by the status word,
    so long descriptions and misaligned rows do not shift the values."""

    os = ("iosxe", "ios")
    commands = ("show interfaces status", "show interface status")
    raise_on_empty = False

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        pos: dict[str, int] | None = None
        out: dict[str, Any] = {}
        for raw in output.splitlines():
            if not raw.strip() or SEPARATOR.match(raw):
                continue
            if raw.lstrip().startswith("Port") and "Status" in raw and "Vlan" in raw:
                pos = header_positions(raw, ["Name", "Status"])
                continue
            if pos is None:
                continue
            tok = raw.split()
            idx = next((i for i, t in enumerate(tok) if i >= 3 and t in _DUPLEX_WORDS), None)
            if idx is None:
                continue
            vlan_i = idx - 2 if idx >= 4 and tok[idx - 2] == "pvlan" else idx - 1
            st_i = next((i for i in range(vlan_i - 1, 0, -1) if _STATUS_WORD.match(tok[i])),
                        None)
            if st_i is not None:
                name = " ".join(tok[1:st_i])
                status = " ".join(tok[st_i:vlan_i])
            else:  # unknown status word: fall back to the header columns
                name = raw[pos["Name"]:pos["Status"]].strip()
                status = " ".join(raw[pos["Status"]:].split()[:max(vlan_i - len(
                    raw[:pos["Status"]].split()), 1)])
            entry: dict[str, Any] = {"name": name, "status": status.split(":", 1)[0],
                                     "vlan": " ".join(tok[vlan_i:idx]), "duplex": tok[idx]}
            if ":" in status:
                entry["status_detail"] = status
            if idx + 1 < len(tok):
                entry["speed"] = tok[idx + 1]
            if idx + 2 < len(tok):
                entry["type"] = " ".join(tok[idx + 2:])
            out[tok[0]] = entry
        return {"interfaces": out} if pos is not None else {}


# --------------------------------------------------------------------------- #
# show interfaces description
# --------------------------------------------------------------------------- #
class ShowInterfacesDescription(BaseParser):
    os = ("iosxe", "ios")
    commands = ("show interfaces description", "show interface description")
    raise_on_empty = False

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        pos: dict[str, int] | None = None
        out: dict[str, Any] = {}
        for raw in output.splitlines():
            if not raw.strip():
                continue
            if raw.startswith("Interface") and "Protocol" in raw:
                pos = header_positions(raw, ["Status", "Protocol", "Description"])
                continue
            if pos is None:
                continue
            name = raw[:pos["Status"]].strip()
            if not name:
                continue
            out[name] = {"status": raw[pos["Status"]:pos["Protocol"]].strip(),
                         "protocol": raw[pos["Protocol"]:pos["Description"]].strip(),
                         "description": raw[pos["Description"]:].strip()}
        return {"interfaces": out} if pos is not None else {}


# --------------------------------------------------------------------------- #
# show interfaces switchport
# --------------------------------------------------------------------------- #
_SWP_KEYS = {
    "switchport": "switchport", "administrative mode": "admin_mode",
    "operational mode": "oper_mode",
    "administrative trunking encapsulation": "admin_encapsulation",
    "operational trunking encapsulation": "oper_encapsulation",
    "negotiation of trunking": "negotiation", "access mode vlan": "access_vlan",
    "trunking native mode vlan": "native_vlan", "voice vlan": "voice_vlan",
    "administrative native vlan tagging": "native_vlan_tagging",
    "trunking vlans enabled": "trunking_vlans", "pruning vlans enabled": "pruning_vlans",
    "administrative private-vlan host-association": "pvlan_host_association",
    "protected": "protected", "unknown unicast blocked": "unknown_unicast_blocked",
    "unknown multicast blocked": "unknown_multicast_blocked",
    "operational private-vlan": "pvlan_operational",
}


class ShowInterfacesSwitchport(BaseParser):
    os = ("iosxe", "ios")
    commands = ("show interfaces switchport", "show interface switchport")

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        out: dict[str, Any] = {}
        cur: dict[str, Any] | None = None
        last: str | None = None
        for raw in output.splitlines():
            line = raw.strip()
            if not line:
                last = None
                continue
            if line.startswith("Name:"):
                cur = out[line.split(":", 1)[1].strip()] = {}
                last = None
                continue
            if cur is None:
                continue
            if ":" in line:
                label, _, value = line.partition(":")
                key = _SWP_KEYS.get(label.strip().lower())
                last = key
                if key is None:
                    continue
                value = value.strip()
                if key in ("access_vlan", "native_vlan"):
                    m = re.match(r"(\d+)(?:\s*\((?P<n>[^)]*)\))?", value)
                    if m:
                        cur[key] = int(m.group(1))
                        if m.group("n"):
                            cur[f"{key}_name"] = m.group("n")
                    else:
                        cur[key] = value
                elif key == "switchport":
                    cur[key] = value.lower() == "enabled"
                else:
                    cur[key] = value
            elif last in ("trunking_vlans", "pruning_vlans") and re.match(r"^[\d,\-]+$", line):
                cur[last] = cur.get(last, "") + line  # wrapped VLAN list
        return {"interfaces": out} if out else {}


# --------------------------------------------------------------------------- #
# show interfaces trunk
# --------------------------------------------------------------------------- #
_TRUNK_SECTIONS = (("vlans allowed and active", "vlans_active"),
                   ("vlans in spanning tree forwarding", "vlans_forwarding"),
                   ("vlans allowed on trunk", "vlans_allowed"))


class ShowInterfacesTrunk(BaseParser):
    os = ("iosxe", "ios")
    commands = ("show interfaces trunk", "show interface trunk")
    raise_on_empty = False

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        out: dict[str, Any] = {}
        section: str | None = None
        last_port: str | None = None
        seen_header = False
        for raw in output.splitlines():
            line = raw.strip()
            if not line:
                continue
            low = line.lower()
            if low.startswith("port"):
                seen_header = True
                last_port = None
                if "mode" in low and "encapsulation" in low:
                    section = "mode"
                else:
                    section = next((k for txt, k in _TRUNK_SECTIONS if txt in low), None)
                continue
            if section is None:
                continue
            if raw[:1].isspace() and last_port and section != "mode":
                out[last_port][section] += line  # wrapped VLAN list
                continue
            parts = line.split()
            port = parts[0]
            entry = out.setdefault(port, {})
            last_port = port
            if section == "mode":
                if len(parts) >= 5:
                    entry.update({"mode": parts[1], "encapsulation": parts[2],
                                  "status": parts[3], "native_vlan": to_int(parts[4])
                                  if to_int(parts[4]) is not None else parts[4]})
            else:
                entry[section] = parts[1] if len(parts) > 1 else "none"
        return {"interfaces": out} if seen_header else {}


# --------------------------------------------------------------------------- #
# show interfaces counters errors (IOS / IOS-XE / EOS)
# --------------------------------------------------------------------------- #
class ShowInterfacesCountersErrors(BaseParser):
    os = ("iosxe", "ios", "eos")
    commands = ("show interfaces counters errors", "show interface counters errors")
    raise_on_empty = False

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        out: dict[str, Any] = {}
        cols: list[str] | None = None
        for raw in output.splitlines():
            line = raw.strip()
            if not line or SEPARATOR.match(line):
                continue
            parts = line.split()
            if parts[0] == "Port" and len(parts) > 1:
                cols = [key_of(c) for c in parts[1:]]
                continue
            if cols is None or len(parts) != len(cols) + 1:
                continue
            values = [to_int(p) for p in parts[1:]]
            if any(v is None for v in values):
                continue
            out.setdefault(parts[0], {}).update(dict(zip(cols, values, strict=True)))
        return {"interfaces": out} if cols is not None else {}


# --------------------------------------------------------------------------- #
# show interfaces transceiver detail
# --------------------------------------------------------------------------- #
_METRICS = (("temperature", "temperature_c"), ("voltage", "voltage_v"),
            ("current", "current_ma"), ("transmit power", "tx_power_dbm"),
            ("tx power", "tx_power_dbm"), ("receive power", "rx_power_dbm"),
            ("rx power", "rx_power_dbm"))
_NUM = r"(-?\d+(?:\.\d+)?|N/A|n/a)"
_XCVR_ROW = re.compile(
    r"^(?P<port>[A-Za-z][\w/.:-]*\d)(?:\s+(?P<lane>\d|N/A))?\s+" + _NUM.replace("(", "(?P<v>", 1)
    + r"\s*(?P<flag>\+\+|--|\+|-)?\s+" + _NUM.replace("(", "(?P<ha>", 1) + r"\s+"
    + _NUM.replace("(", "(?P<hw>", 1) + r"\s+" + _NUM.replace("(", "(?P<lw>", 1) + r"\s+"
    + _NUM.replace("(", "(?P<la>", 1) + r"\s*$")
_FLAGS = {"++": "high_alarm", "+": "high_warning", "-": "low_warning", "--": "low_alarm"}


class ShowInterfacesTransceiverDetail(BaseParser):
    """Thresholds are the ones the module reports: no universal limits are assumed."""

    os = ("iosxe", "ios")
    commands = ("show interfaces transceiver detail", "show interface transceiver detail")
    raise_on_empty = False

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        out: dict[str, Any] = {}
        metric: str | None = None
        recognized = False
        for raw in output.splitlines():
            line = raw.strip()
            if not line or SEPARATOR.match(line):
                continue
            m = _XCVR_ROW.match(line)
            if m and metric:
                entry = out.setdefault(m.group("port"), {})
                values: dict[str, Any] = {
                    "value": to_float(m.group("v")), "high_alarm": to_float(m.group("ha")),
                    "high_warning": to_float(m.group("hw")),
                    "low_warning": to_float(m.group("lw")), "low_alarm": to_float(m.group("la"))}
                if m.group("flag"):
                    values["flag"] = _FLAGS[m.group("flag")]
                lane = m.group("lane")
                if lane and lane.isdigit():
                    entry.setdefault(metric, {}).setdefault("lanes", {})[lane] = values
                else:
                    entry[metric] = values
                continue
            low = line.lower()
            if "threshold" in low or "port" in low or "(" in low:
                for word, key in _METRICS:
                    if word in low:
                        metric, recognized = key, True
                        break
            if "transceiver is internally calibrated" in low or "mA: milliamperes" in line:
                recognized = True
        if not out and not recognized:
            return {}
        return {"interfaces": out}

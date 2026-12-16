"""Cisco IOS / IOS-XE hardware and environment (0.3.1).

* ``show inventory``        - every field replaceable unit (name, PID, VID, serial)
* ``show switch``           - StackWise members, role, priority and state
* ``show environment all``  - fans, power supplies, temperature (best effort: the
  format differs between Catalyst families; unknown lines are ignored and every
  state word Netfish does not understand stays ``ok: null``)
* ``show power inline``     - PoE budget per module and per-port power

Environment thresholds are only those printed by the device.
"""

from __future__ import annotations

import re
from typing import Any

from ...base import BaseParser
from .._util import SEPARATOR, header_positions, state_ok, to_float, to_int, unique_key


class ShowInventory(BaseParser):
    os = ("iosxe", "ios")
    commands = ("show inventory",)

    _NAME = re.compile(r'^NAME:\s*"(?P<name>[^"]*)"\s*,\s*DESCR:\s*"(?P<descr>[^"]*)"')
    _PID = re.compile(r"^PID:\s*(?P<pid>[^,]*?)\s*,\s*VID:\s*(?P<vid>[^,]*?)\s*,\s*"
                      r"SN:\s*(?P<sn>.*?)\s*$")

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        items: dict[str, Any] = {}
        cur: dict[str, Any] | None = None
        for raw in output.splitlines():
            line = raw.strip()
            if m := self._NAME.match(line):
                key = unique_key(items, m.group("name"))
                cur = items[key] = {"description": m.group("descr").strip()}
            elif cur is not None and (m := self._PID.match(line)):
                for k, v in (("pid", m.group("pid")), ("vid", m.group("vid")),
                             ("serial", m.group("sn"))):
                    v = v.strip()
                    if v:
                        cur[k] = v
                cur = None
        return {"items": items} if items else {}


class ShowSwitch(BaseParser):
    os = ("iosxe",)
    commands = ("show switch",)

    _MAC = re.compile(r"^Switch/Stack Mac Address\s*:\s*(?P<mac>[0-9a-fA-F.]+)")
    _ROW = re.compile(r"^\s*(?P<cur>\*)?\s*(?P<num>\d+)\s+(?P<role>[A-Za-z]+)\s+"
                      r"(?P<mac>[0-9a-fA-F]{4}\.[0-9a-fA-F]{4}\.[0-9a-fA-F]{4})\s+(?P<rest>.+)$")

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        out: dict[str, Any] = {"members": {}}
        for raw in output.splitlines():
            if m := self._MAC.match(raw.strip()):
                out["stack_mac"] = m.group("mac").lower()
                continue
            m = self._ROW.match(raw)
            if not m:
                continue
            tokens = m.group("rest").split()
            prio = to_int(tokens[0]) if tokens else None
            member: dict[str, Any] = {"role": m.group("role"), "mac": m.group("mac").lower(),
                                      "priority": prio, "current": bool(m.group("cur"))}
            rest = tokens[1:] if prio is not None else tokens
            if len(rest) >= 2 and re.match(r"^(V\d+|\d+|N/A)$", rest[0]):
                member["hw_version"], member["state"] = rest[0], " ".join(rest[1:])
            elif rest:
                member["state"] = " ".join(rest)
            out["members"][m.group("num")] = member
        return out if out["members"] else {}


class ShowEnvironmentAll(BaseParser):
    os = ("iosxe", "ios")
    commands = ("show environment all", "show environment")

    _IS = re.compile(r"^(?P<what>(?:SYSTEM\s+)?(?:FAN|TEMPERATURE|POWER)(?:\s+SUPPLY)?"
                     r"(?:\s+[\w-]+)?)\s+is\s+(?P<state>.+?)\s*$", re.IGNORECASE)
    _FAN_ROW = re.compile(r"^\s*(?P<sw>\d+)\s+(?P<fan>\d+)\s+(?P<speed>\d+)\s+(?P<state>\S+)"
                          r"(?:\s+(?P<air>.+?))?\s*$")
    _PS_ROW = re.compile(r"^\s*(?P<id>\d+[A-Z])\s+(?P<rest>.+?)\s*$")
    _TEMP_VALUE = re.compile(r"^(?:System )?Temperature Value\s*:\s*(?P<v>-?\d+)", re.IGNORECASE)
    _TEMP_STATE = re.compile(r"^(?:System )?Temperature State\s*:\s*(?P<s>\S+)", re.IGNORECASE)
    _TEMP_THR = re.compile(r"^(?P<color>Yellow|Red|Green)\s+Threshold\s*:\s*(?P<v>-?\d+)",
                           re.IGNORECASE)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        fans: dict[str, Any] = {}
        psus: dict[str, Any] = {}
        temps: dict[str, Any] = {}
        sensors: dict[str, Any] = {}
        section: str | None = None
        sensor_pos: dict[str, int] | None = None
        for raw in output.splitlines():
            line = raw.strip()
            if not line or SEPARATOR.match(line):
                continue
            low = line.lower()
            if low.startswith("sensor") and "state" in low and "reading" in low:
                section = "sensor"
                sensor_pos = header_positions(raw, ["Location", "State", "Reading"])
                continue
            if low.startswith("switch") and "fan" in low and "speed" in low:
                section = "fan"
                continue
            if (low.startswith("sw ") or low.startswith("sw\t")) and "pid" in low and \
                    "status" in low:
                section = "ps"
                continue
            if m := self._TEMP_VALUE.match(line):
                temps.setdefault("system", {})["value_c"] = int(m.group("v"))
                continue
            if m := self._TEMP_STATE.match(line):
                st = m.group("s")
                temps.setdefault("system", {}).update({"state": st, "ok": state_ok(st)})
                continue
            if m := self._TEMP_THR.match(line):
                temps.setdefault("system", {})[f"{m.group('color').lower()}_threshold_c"] = \
                    int(m.group("v"))
                continue
            if m := self._IS.match(line):
                what, state = m.group("what").upper(), m.group("state").strip()
                entry = {"state": state, "ok": state_ok(state)}
                if "FAN" in what:
                    fans[what.title()] = entry
                elif "TEMPERATURE" in what:
                    temps[what.title()] = {**temps.get(what.title(), {}), **entry}
                else:
                    psus[what.title()] = entry
                section = None
                continue
            if section == "sensor" and sensor_pos is not None:
                name = raw[:sensor_pos["Location"]].strip()
                loc = raw[sensor_pos["Location"]:sensor_pos["State"]].strip()
                state = raw[sensor_pos["State"]:sensor_pos["Reading"]].strip()
                reading = raw[sensor_pos["Reading"]:].strip()
                if name and state:
                    key = unique_key(sensors, f"{loc} {name}".strip())
                    sensors[key] = {"sensor": name, "location": loc, "state": state,
                                    "ok": state_ok(state), "reading": reading}
                continue
            if section == "fan" and (m := self._FAN_ROW.match(raw)):
                fans[f"Switch {m.group('sw')} Fan {m.group('fan')}"] = {
                    "state": m.group("state"), "ok": state_ok(m.group("state")),
                    "speed_rpm": int(m.group("speed")), "airflow": m.group("air")}
                continue
            if section == "ps" and (m := self._PS_ROW.match(raw)):
                rest = m.group("rest")
                if re.match(r"(?i)not present", rest):
                    psus[m.group("id")] = {"state": "Not Present", "ok": None, "present": False}
                    continue
                tok = rest.split()
                entry = {"pid": tok[0], "present": True}
                if len(tok) >= 3:
                    entry.update({"serial": tok[1], "state": tok[2], "ok": state_ok(tok[2])})
                if len(tok) >= 5:
                    entry.update({"sys_power": tok[3], "poe_power": tok[4]})
                if len(tok) >= 6 and to_int(tok[5]) is not None:
                    entry["watts"] = to_int(tok[5])
                psus[m.group("id")] = entry
                continue
        if not (fans or psus or temps or sensors):
            return {}
        return {"fans": fans, "power_supplies": psus, "temperature": temps, "sensors": sensors}


class ShowPowerInline(BaseParser):
    os = ("iosxe", "ios")
    raise_on_empty = False
    commands = ("show power inline",)

    _MODULE = re.compile(r"^(?P<m>\d+)\s+(?P<a>[\d.]+)\s+(?P<u>[\d.]+)\s+(?P<r>[\d.]+)\s*$")
    _OLD = re.compile(r"Available:\s*(?P<a>[\d.]+)\(w\)\s+Used:\s*(?P<u>[\d.]+)\(w\)\s+"
                      r"Remaining:\s*(?P<r>[\d.]+)\(w\)", re.IGNORECASE)
    _PORT = re.compile(r"^(?P<intf>[A-Za-z][\w/.-]*\d)\s+(?P<admin>auto|static|off|never|"
                       r"consumption)\s+(?P<oper>\S+)\s+(?P<power>[\d.]+)(?:\s+(?P<rest>.*))?$")

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        modules: dict[str, Any] = {}
        ports: dict[str, Any] = {}
        recognized = False
        for raw in output.splitlines():
            line = raw.strip()
            if not line or SEPARATOR.match(line):
                continue
            if line.startswith("Interface") and "Admin" in line and "Oper" in line:
                recognized = True
                continue
            if re.match(r"^%\s*No inline power", line, re.IGNORECASE):
                recognized = True
                continue
            if m := self._OLD.search(line):
                modules["1"] = {"available_w": float(m.group("a")), "used_w": float(m.group("u")),
                                "remaining_w": float(m.group("r"))}
                continue
            if m := self._MODULE.match(line):
                modules[m.group("m")] = {"available_w": float(m.group("a")),
                                         "used_w": float(m.group("u")),
                                         "remaining_w": float(m.group("r"))}
                continue
            if m := self._PORT.match(line):
                rest = (m.group("rest") or "").split()
                entry: dict[str, Any] = {"admin": m.group("admin"), "oper": m.group("oper"),
                                         "power_w": float(m.group("power"))}
                if len(rest) >= 2:
                    entry["max_w"] = to_float(rest[-1])
                    entry["class"] = rest[-2]
                    entry["device"] = " ".join(rest[:-2]) or None
                elif rest:
                    entry["device"] = " ".join(rest)
                ports[m.group("intf")] = entry
        if not modules and not ports and not recognized:
            return {}
        return {"modules": modules, "interfaces": ports}

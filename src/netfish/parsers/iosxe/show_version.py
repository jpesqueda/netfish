"""Cisco IOS / IOS-XE: ``show version``.

Claves compatibles con el subconjunto más usado de Genie (``version.*``):
``version`` es la versión de la línea "Cisco IOS Software" (p.ej. 17.3.4a) y
``xe_version`` la de "Cisco IOS XE Software" (p.ej. 17.03.04a). A diferencia
de Genie, ``os`` vale ``IOS-XE`` cuando aparece la línea de IOS XE.
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ConfigDict

from ...base import BaseParser


class VersionInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    os: str
    version: str
    version_short: str
    xe_version: str | None = None
    platform: str | None = None
    image_id: str | None = None
    hostname: str | None = None
    uptime: str | None = None
    system_image: str | None = None
    last_reload_reason: str | None = None
    chassis: str | None = None
    chassis_sn: str | None = None
    processor_type: str | None = None
    main_mem: str | None = None
    rtr_type: str | None = None
    curr_config_register: str | None = None
    router_operating_mode: str | None = None
    # Catalyst stacks / multi-member systems (0.3.1). Keys follow Genie's
    # ``switch_num`` where they exist; only present when the table is printed.
    switch_num: dict[str, dict[str, Any]] | None = None


class ShowVersionSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: VersionInfo


class ShowVersion(BaseParser):
    os = ("iosxe", "ios")
    commands = ("show version",)
    schema = ShowVersionSchema

    _XE = re.compile(r"^Cisco IOS[ -]XE Software,\s+Version\s+(?P<v>\S+)")
    _IOS = re.compile(
        r"^Cisco IOS Software(?: \[\S+\])?,\s+(?P<platform>.+?)\s+Software\s+"
        r"\((?P<image_id>[^)]+)\),\s+(?:Experimental\s+)?Version\s+(?P<version>[^,\s]+)"
    )
    _UPTIME = re.compile(r"^(?P<host>\S+)\s+uptime is\s+(?P<uptime>.+)$")
    _IMAGE = re.compile(r'^System image file is "(?P<image>[^"]+)"')
    _RELOAD = re.compile(r"^Last reload reason:\s+(?P<reason>.+)$")
    _CHASSIS = re.compile(
        r"^cisco\s+(?P<chassis>\S+)\s+(?:\((?P<proc>[^)]*)\)\s+)?processor.*?with\s+"
        r"(?P<mem>\d+K)(?:/\d+K)? bytes of memory", re.IGNORECASE
    )
    _SN = re.compile(r"^Processor board ID\s+(?P<sn>\S+)")
    _CONFREG = re.compile(r"^Configuration register is\s+(?P<reg>\S+)")
    _MODE = re.compile(r"^Router operating mode:\s+(?P<mode>.+)$")
    _SW_ROW = re.compile(r"^(?P<cur>\*)?\s*(?P<num>\d+)\s+(?P<ports>\d+)\s+(?P<model>\S+)\s+"
                         r"(?P<ver>\S+)\s+(?P<image>\S+)\s+(?P<mode>\S+)\s*$")
    _SW_SECTION = re.compile(r"^Switch\s+0*(?P<num>\d+)\s*$")
    _KV = re.compile(r"^(?P<k>[A-Za-z][A-Za-z ]+?)\s*:\s+(?P<v>\S.*?)\s*$")
    _KV_KEYS = {"system serial number": "system_sn", "model number": "model_num",
                "base ethernet mac address": "mac_address", "switch uptime": "uptime",
                "motherboard serial number": "mb_sn",
                "last reload reason": "last_reload_reason"}

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        v: dict[str, Any] = {}
        members: dict[str, dict[str, Any]] = {}
        top: dict[str, str] = {}             # key: value lines before any "Switch NN"
        section: str | None = None           # member whose "key : value" block follows
        in_table = False
        for raw in output.splitlines():
            line = raw.strip()
            if not line:
                continue
            if line.startswith("Switch") and "Ports" in line and "Model" in line:
                in_table = True
                continue
            if in_table and (m := self._SW_ROW.match(raw)):
                members[m.group("num")] = {
                    "active": bool(m.group("cur")), "ports": int(m.group("ports")),
                    "model": m.group("model"), "sw_ver": m.group("ver"),
                    "sw_image": m.group("image"), "mode": m.group("mode")}
                continue
            if m := self._SW_SECTION.match(line):
                section, in_table = m.group("num"), False
                continue
            if (m := self._KV.match(line)) and m.group("k").lower() in self._KV_KEYS:
                key = self._KV_KEYS[m.group("k").lower()]
                if section is None:
                    top.setdefault(key, m.group("v"))
                else:
                    members.setdefault(section, {})[key] = m.group("v")
                if key != "last_reload_reason" or section is not None:
                    continue
            if m := self._XE.match(line):
                v["os"] = "IOS-XE"
                v["xe_version"] = m.group("v")
            elif m := self._IOS.match(line):
                v.setdefault("os", "IOS")
                v["version"] = m.group("version")
                v["platform"] = m.group("platform")
                v["image_id"] = m.group("image_id")
            elif m := self._UPTIME.match(line):
                v["hostname"] = m.group("host")
                v["uptime"] = m.group("uptime")
            elif m := self._IMAGE.match(line):
                v["system_image"] = m.group("image")
            elif m := self._RELOAD.match(line):
                v["last_reload_reason"] = m.group("reason")
            elif m := self._CHASSIS.match(line):
                v["chassis"] = m.group("chassis")
                if m.group("proc"):
                    v["processor_type"] = m.group("proc")
                v["main_mem"] = m.group("mem").rstrip("K")
            elif m := self._SN.match(line):
                v["chassis_sn"] = m.group("sn")
            elif m := self._CONFREG.match(line):
                v["curr_config_register"] = m.group("reg")
            elif m := self._MODE.match(line):
                v["router_operating_mode"] = m.group("mode")
        if "version" not in v and "xe_version" in v:
            v["version"] = v["xe_version"]
        if "version" not in v:
            return {}
        v["version_short"] = ".".join(v["version"].split(".")[:2])
        if members:
            # The unlabelled block at the top describes the member we are attached to
            # (the one marked "*" in the table); never guess when none is marked.
            current = next((n for n, d in members.items() if d.get("active")), None)
            if current is not None:
                for key, value in top.items():
                    members[current].setdefault(key, value)
            v["switch_num"] = members
        # IOSv L2 reports the same generic "Cisco IOSv () processor" as
        # the router. The software image, not that line, identifies the switch.
        if re.match(r"^vios[_-]?l2(?:-|$)", v.get("image_id", ""), re.IGNORECASE):
            v["chassis"] = "IOSvL2"
        chassis = v.get("chassis", "")
        if chassis:
            v["rtr_type"] = chassis.split("-")[0] if "-" in chassis else chassis
        return {"version": v}

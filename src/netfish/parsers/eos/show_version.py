"""Arista EOS: ``show version`` con regex puro (sin dependencias)."""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ConfigDict

from ...base import BaseParser


class ShowVersionSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str
    hardware_version: str | None = None
    serial_number: str | None = None
    system_mac_address: str | None = None
    software_image_version: str
    architecture: str | None = None
    internal_build_version: str | None = None
    internal_build_id: str | None = None
    uptime: str | None = None
    total_memory_kb: int | None = None
    free_memory_kb: int | None = None


class ShowVersion(BaseParser):
    os = ("eos", "arista")
    commands = ("show version",)
    schema = ShowVersionSchema

    _MODEL = re.compile(r"^Arista\s+(?P<model>\S+)")
    _KV = re.compile(r"^(?P<key>[A-Za-z][A-Za-z ]+?):\s+(?P<value>.+?)\s*$")
    _MEM = re.compile(r"^(?P<num>\d+)\s*kB$", re.IGNORECASE)
    _KEYS = {
        "hardware version": "hardware_version",
        "serial number": "serial_number",
        "system mac address": "system_mac_address",
        "software image version": "software_image_version",
        "architecture": "architecture",
        "internal build version": "internal_build_version",
        "internal build id": "internal_build_id",
        "uptime": "uptime",
        "total memory": "total_memory_kb",
        "free memory": "free_memory_kb",
    }

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for line in output.splitlines():
            line = line.strip()
            if not line:
                continue
            if "model" not in result and (m := self._MODEL.match(line)):
                result["model"] = m.group("model")
                continue
            if m := self._KV.match(line):
                key = self._KEYS.get(m.group("key").strip().lower())
                if not key:
                    continue
                value: Any = m.group("value")
                if key.endswith("_kb") and (mm := self._MEM.match(value)):
                    value = int(mm.group("num"))
                result[key] = value
        return result

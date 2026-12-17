# Derived from genieparser - https://github.com/CiscoTestAutomation/genieparser
#   File:     src/genie/libs/parser/iosxe/show_ntp.py
#   Classes:  ShowNtpAssociations, ShowNtpAssociationsSchema
#   Revision: 909afaccc19c9bcfd02de49d6fafd2e831a9631f (2026-12-04)
# Copyright (c) 2021 Cisco Systems, Inc. and/or its affiliates.
# Licensed under the Apache License, Version 2.0 (see ../LICENSE-genieparser.txt, ../NOTICE).
# Modified for netfish (2026), see `modifications`.
"""``show ntp associations`` (Genie-derived)."""

from __future__ import annotations

import re
from typing import Any, ClassVar

from ...genie_compat.schema import Any as SAny
from ...genie_compat.schema import Optional, Or
from .._base import GenieDerivedParser


class ShowNtpAssociations(GenieDerivedParser):
    os = ("iosxe", "ios")
    commands = ("show ntp associations",)
    genie_file = "src/genie/libs/parser/iosxe/show_ntp.py"
    genie_class = "ShowNtpAssociations"
    schema_id = "ntp.associations.v1"
    modifications = (
        "receives the RAW output as an argument; never calls device.execute()",
        "Genie MetaParser replaced by netfish BaseParser",
        "the legend line (' * sys.peer, # selected, ...') is skipped explicitly",
        "the 'when' column also accepts values such as '1d' and '2h' (Genie: digits or '-')",
        "bare except replaced by ValueError",
    )
    tested_on: ClassVar[tuple[str, ...]] = ("synthetic C9300 stack output",)
    dynamic_fields: ClassVar[tuple[str, ...]] = ("receive_time", "delay", "offset", "jitter")
    MODE_MAP: ClassVar[dict[str | None, str]] = {
        "*": "synchronized", "#": "selected", "x": "falseticker", "+": "candidate",
        "-": "outlyer", None: "unsynchronized", " ": "unsynchronized"}
    genie_schema: ClassVar[Any] = {
        "peer": {SAny(): {"local_mode": {SAny(): {
            "remote": str, "configured": bool, Optional("refid"): str,
            Optional("local_mode"): str, Optional("stratum"): int,
            Optional("receive_time"): Or(str, int), Optional("poll"): int,
            Optional("reach"): int, Optional("delay"): float, Optional("offset"): float,
            Optional("jitter"): float, "mode": str}}}},
        "clock_state": {"system_status": {
            "clock_state": str, Optional("clock_stratum"): int,
            Optional("associations_address"): str, Optional("root_delay"): float,
            Optional("clock_offset"): float, Optional("clock_refid"): str,
            Optional("associations_local_mode"): str}}}

    p1 = re.compile(r"^(?P<mode_code>[x\*\#\+\- ])?(?P<configured>[\~])? *"
                    r"(?P<remote>[\w\.\:]+) +(?P<refid>[\w\.\:]+) +(?P<stratum>\d+) +"
                    r"(?P<receive_time>[\d\-]+[smhd]?) +(?P<poll>\d+) +"
                    r"(?P<reach>\d+) +(?P<delay>[\d\.]+) +"
                    r"(?P<offset>[\d\.\-]+) +(?P<disp>[\d\.\-]+)$")

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        ret: dict[str, Any] = {}
        for raw in output.splitlines():
            line = raw.rstrip()
            if not line.strip() or "sys.peer" in line or line.strip().startswith("address"):
                continue
            m = self.p1.match(line.strip())
            if not m:
                continue
            g = m.groupdict()
            peer = g["remote"]
            mode = self.MODE_MAP.get(g["mode_code"], "unsynchronized")
            try:
                receive_time: Any = int(g["receive_time"])
            except ValueError:
                receive_time = str(g["receive_time"])
            pd = ret.setdefault("peer", {}).setdefault(peer, {}).setdefault(
                "local_mode", {}).setdefault("client", {})
            pd.update({"remote": peer, "configured": g["configured"] == "~",
                       "refid": g["refid"], "local_mode": "client", "mode": mode,
                       "stratum": int(g["stratum"]), "receive_time": receive_time,
                       "poll": int(g["poll"]), "reach": int(g["reach"]),
                       "delay": float(g["delay"]), "offset": float(g["offset"]),
                       "jitter": float(g["disp"].rstrip("."))})
            if g["mode_code"] == "*":
                cd = ret.setdefault("clock_state", {}).setdefault("system_status", {})
                cd.update({"clock_state": mode, "clock_stratum": int(g["stratum"]),
                           "associations_address": peer, "root_delay": float(g["delay"]),
                           "clock_offset": float(g["offset"]), "clock_refid": g["refid"],
                           "associations_local_mode": "client"})
        if ret and not ret.get("clock_state"):
            ret.setdefault("clock_state", {}).setdefault("system_status", {}).setdefault(
                "clock_state", "unsynchronized")
        return ret

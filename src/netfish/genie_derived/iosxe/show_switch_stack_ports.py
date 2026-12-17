# Derived from genieparser - https://github.com/CiscoTestAutomation/genieparser
#   File:     src/genie/libs/parser/iosxe/show_switch.py
#   Classes:  ShowSwitchStackPortsSummary, ShowSwitchStackPortsSummarySchema
#   Revision: 909afaccc19c9bcfd02de49d6fafd2e831a9631f (2026-12-04)
# Copyright (c) 2021 Cisco Systems, Inc. and/or its affiliates.
# Licensed under the Apache License, Version 2.0 (see ../LICENSE-genieparser.txt, ../NOTICE).
# Modified for netfish (2026), see `modifications`.
"""``show switch stack-ports summary`` (Genie-derived)."""

from __future__ import annotations

import re
from typing import Any, ClassVar

from ...genie_compat.schema import Any as SAny
from .._base import GenieDerivedParser


class ShowSwitchStackPortsSummary(GenieDerivedParser):
    os = ("iosxe",)
    commands = ("show switch stack-ports summary",)
    genie_file = "src/genie/libs/parser/iosxe/show_switch.py"
    genie_class = "ShowSwitchStackPortsSummary"
    schema_id = "stack.ports.v1"
    modifications = (
        "receives the RAW output as an argument; never calls device.execute()",
        "Genie MetaParser replaced by netfish BaseParser",
        "neighbor accepts several digits (Genie '[\\d+]' matched one character) and "
        "'None' / '-' for a port without neighbor (stored as 0)",
        "the regex is anchored at the end of the line (no partial matches)",
    )
    tested_on: ClassVar[tuple[str, ...]] = ("synthetic C9300 stack output",)
    limitations: ClassVar[tuple[str, ...]] = (
        "C9350/C9300X variants with 'show switch stack-ports summary' columns in another "
        "order are not covered (Genie keeps platform-specific classes for them)",)
    genie_schema: ClassVar[Any] = {
        "stackports": {SAny(): {
            "stackport_id": str, "port_status": str, "neighbor": int, "cable_length": str,
            "link_ok": str, "link_active": str, "sync_ok": str, "link_changes_count": int,
            "in_loopback": str}}}

    p1 = re.compile(r"^(?P<stackport_id>\d+/\d+)"
                    r" +(?P<port_status>\w+)"
                    r" +(?P<neighbor>\d+|None|-)"
                    r" +(?P<cable_length>\w+)"
                    r" +(?P<link_ok>\w+)"
                    r" +(?P<link_active>\w+)"
                    r" +(?P<sync_ok>\w+)"
                    r" +(?P<link_changes_count>\d+)"
                    r" +(?P<in_loopback>\w+)$")

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        ret: dict[str, Any] = {}
        for line in output.splitlines():
            m = self.p1.match(line.strip())
            if not m:
                continue
            g = m.groupdict()
            nb = g["neighbor"]
            ret.setdefault("stackports", {})[g["stackport_id"]] = {
                "stackport_id": g["stackport_id"], "port_status": g["port_status"],
                "neighbor": int(nb) if nb.isdigit() else 0,
                "cable_length": g["cable_length"], "link_ok": g["link_ok"],
                "link_active": g["link_active"], "sync_ok": g["sync_ok"],
                "link_changes_count": int(g["link_changes_count"]),
                "in_loopback": g["in_loopback"]}
        return ret

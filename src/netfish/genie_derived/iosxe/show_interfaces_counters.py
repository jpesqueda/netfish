# Derived from genieparser - https://github.com/CiscoTestAutomation/genieparser
#   File:     src/genie/libs/parser/iosxe/show_interface_counters.py
#   Classes:  ShowInterfacesCountersPort, ShowInterfacesCountersPortSchema
#   Revision: 909afaccc19c9bcfd02de49d6fafd2e831a9631f (2026-12-04)
# Copyright (c) 2021 Cisco Systems, Inc. and/or its affiliates.
# Licensed under the Apache License, Version 2.0 (see ../LICENSE-genieparser.txt, ../NOTICE).
# Modified for netfish (2026), see `modifications`.
"""``show interfaces counters`` (Genie-derived, In and Out tables)."""

from __future__ import annotations

import re
from typing import Any, ClassVar

from ...genie_compat.schema import Any as SAny
from ...genie_compat.schema import Optional
from ...normalize import interface_name
from .._base import GenieDerivedParser

_FIELDS = ("Octets", "UcastPkts", "McastPkts", "BcastPkts")


class ShowInterfacesCounters(GenieDerivedParser):
    os = ("iosxe", "ios")
    commands = ("show interfaces counters", "show interface counters")
    genie_file = "src/genie/libs/parser/iosxe/show_interface_counters.py"
    genie_class = "ShowInterfacesCountersPort"
    schema_id = "interfaces.counters.v1"
    modifications = (
        "receives the RAW output as an argument; never calls device.execute()",
        "Genie MetaParser replaced by netfish BaseParser",
        "also parses the Out table (Genie read only InOctets..InBcastPkts and silently "
        "mixed the Out rows into the In keys)",
        "column names are taken from the table header; interfaces are normalized to "
        "their full name",
        "top-level key 'interfaces' (Genie: 'Port')",
    )
    tested_on: ClassVar[tuple[str, ...]] = ("synthetic C9300 stack output",)
    dynamic_fields: ClassVar[tuple[str, ...]] = ("*Octets", "*Pkts")
    genie_schema: ClassVar[Any] = {
        "interfaces": {SAny(): {Optional(f"{d}{f}"): int for d in ("In", "Out")
                                for f in _FIELDS}}}

    header = re.compile(r"^Port\s+(?P<cols>(?:(?:In|Out)\w+\s*)+)$")
    row = re.compile(r"^(?P<port>\S+)\s+(?P<vals>\d+(?:\s+\d+)*)$")

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        ret: dict[str, Any] = {}
        cols: list[str] = []
        for line in output.splitlines():
            line = line.strip()
            h = self.header.match(line)
            if h:
                cols = h.group("cols").split()
                continue
            m = self.row.match(line)
            if m and cols:
                vals = m.group("vals").split()
                if len(vals) != len(cols):
                    continue
                port = ret.setdefault("interfaces", {}).setdefault(
                    interface_name(m.group("port")), {})
                port.update({c: int(v) for c, v in zip(cols, vals, strict=False)})
        return ret

# Derived from genieparser - https://github.com/CiscoTestAutomation/genieparser
#   File:     src/genie/libs/parser/iosxe/show_interface.py
#   Classes:  ShowInterfacesLink, ShowInterfacesLinkSchema
#   Revision: 909afaccc19c9bcfd02de49d6fafd2e831a9631f (2026-12-04)
# Copyright (c) 2021 Cisco Systems, Inc. and/or its affiliates.
# Licensed under the Apache License, Version 2.0 (see ../LICENSE-genieparser.txt, ../NOTICE).
# Modified for netfish (2026), see `modifications`.
"""``show interfaces link`` (Genie-derived)."""

from __future__ import annotations

import re
from typing import Any, ClassVar

from ...genie_compat.schema import Any as SAny
from ...genie_compat.schema import Optional
from ...normalize import interface_name
from .._base import GenieDerivedParser


class ShowInterfacesLink(GenieDerivedParser):
    os = ("iosxe", "ios")
    commands = ("show interfaces link", "show interface link",
                "show interfaces {interface} link")
    genie_file = "src/genie/libs/parser/iosxe/show_interface.py"
    genie_class = "ShowInterfacesLink"
    schema_id = "interfaces.link.v1"
    modifications = (
        "receives the RAW output as an argument; never calls device.execute()",
        "Genie MetaParser/Common replaced by netfish BaseParser and normalize.interface_name",
        "'show interface link' registered as a verified IOS keyword abbreviation",
        "header and separator lines are skipped before matching",
    )
    tested_on: ClassVar[tuple[str, ...]] = ("synthetic C9300 stack output",)
    dynamic_fields: ClassVar[tuple[str, ...]] = ("down_time", "up_time")
    genie_schema: ClassVar[Any] = {
        "interfaces": {SAny(): {Optional("name"): str, "down_time": str,
                                Optional("up_time"): str}}}

    _T = r"(?:\d+[dwy]\d+[dhw]|\d{2}:\d{2}:\d{2})"
    p1 = re.compile(r"^(?P<interface>\S+)"
                    rf"(?:(?P<name>.+?(?={_T})))?"
                    rf"(?P<down_time>{_T})"
                    rf"(?:\s+(?P<up_time>{_T}))?$")

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for line in output.splitlines():
            line = line.strip()
            if not line or line.lower().startswith("port ") or set(line) <= set("-= "):
                continue
            m = self.p1.match(line)
            if not m:
                continue
            g = m.groupdict()
            intf = result.setdefault("interfaces", {}).setdefault(
                interface_name(g["interface"]), {})
            name = (g["name"] or "").strip()
            if name:
                intf["name"] = name
            intf["down_time"] = g["down_time"].strip()
            if g["up_time"]:
                intf["up_time"] = g["up_time"].strip()
        return result

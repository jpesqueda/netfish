# Derived from genieparser - https://github.com/CiscoTestAutomation/genieparser
#   File:     src/genie/libs/parser/iosxe/show_license.py
#   Classes:  ShowLicenseSummary, ShowLicenseSummarySchema
#   Revision: 909afaccc19c9bcfd02de49d6fafd2e831a9631f (2026-12-04)
# Copyright (c) 2021 Cisco Systems, Inc. and/or its affiliates.
# Licensed under the Apache License, Version 2.0 (see ../LICENSE-genieparser.txt, ../NOTICE).
# Modified for netfish (2026), see `modifications`.
"""``show license summary`` (Genie-derived, Smart Licensing Using Policy layout)."""

from __future__ import annotations

import re
from typing import Any, ClassVar

from ...genie_compat.schema import Any as SAny
from ...genie_compat.schema import Optional
from .._base import GenieDerivedParser


class ShowLicenseSummary(GenieDerivedParser):
    os = ("iosxe",)
    commands = ("show license summary",)
    genie_file = "src/genie/libs/parser/iosxe/show_license.py"
    genie_class = "ShowLicenseSummary"
    schema_id = "license.summary.v1"
    modifications = (
        "receives the RAW output as an argument; never calls device.execute()",
        "Genie MetaParser replaced by netfish BaseParser",
        "'Virtual Account' before 'Smart Account' no longer raises NameError",
        "license usage keyed by license name + entitlement tag (Genie: tag only, so two "
        "licenses with the same truncated tag overwrote each other)",
    )
    tested_on: ClassVar[tuple[str, ...]] = ("synthetic C9300 17.x output",)
    limitations: ClassVar[tuple[str, ...]] = (
        "only the 17.3+ 'Smart Licensing Using Policy' layout; the 16.x layout "
        "(Smart Licensing Status / Registration) stays RAW",)
    genie_schema: ClassVar[Any] = {
        Optional("account_information"): {Optional("smart_account"): str,
                                          Optional("virtual_account"): str},
        Optional("license_usage"): {SAny(): {"license": str, "entitlement": str,
                                             "count": str, "status": str}}}

    p1 = re.compile(r"^Smart +Account: +(?P<smart_account>.*)$")
    p2 = re.compile(r"^Virtual +Account: +(?P<virtual_account>.*)$")
    p3 = re.compile(r"^(?P<license>.+?)\s+\((?P<entitlement>.+)\)\s+(?P<count>\d+)\s+"
                    r"(?P<status>.+)$")

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        ret: dict[str, Any] = {}
        for line in output.splitlines():
            line = line.strip()
            m = self.p1.match(line)
            if m:
                ret.setdefault("account_information", {})["smart_account"] = \
                    m.group("smart_account")
                continue
            m = self.p2.match(line)
            if m:
                ret.setdefault("account_information", {})["virtual_account"] = \
                    m.group("virtual_account")
                continue
            m = self.p3.match(line)
            if m:
                g = {k: v.strip() for k, v in m.groupdict().items()}
                key = f"{g['license']} ({g['entitlement']})"
                ret.setdefault("license_usage", {})[key] = g
        return ret

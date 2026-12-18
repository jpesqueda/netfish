# Derived from genieparser - https://github.com/CiscoTestAutomation/genieparser
#   File:     src/genie/libs/parser/iosxe/show_device_tracking.py
#   Classes:  ShowDeviceTrackingPolicies, ShowDeviceTrackingPoliciesSchema
#   Revision: 909afaccc19c9bcfd02de49d6fafd2e831a9631f (2026-12-04)
# Copyright (c) 2021 Cisco Systems, Inc. and/or its affiliates.
# Licensed under the Apache License, Version 2.0 (see ../LICENSE-genieparser.txt, ../NOTICE).
# Modified for netfish (2026), see `modifications`.
"""``show device-tracking policies`` (Genie-derived)."""

from __future__ import annotations

import re
from typing import Any, ClassVar

from .._base import GenieDerivedParser


class ShowDeviceTrackingPolicies(GenieDerivedParser):
    os = ("iosxe",)
    commands = ("show device-tracking policies",
                "show device-tracking policies interface {interface}",
                "show device-tracking policies vlan {vlan}")
    genie_file = "src/genie/libs/parser/iosxe/show_device_tracking.py"
    genie_class = "ShowDeviceTrackingPolicies"
    schema_id = "device_tracking.policies.v1"
    modifications = (
        "receives the RAW output as an argument; never calls device.execute()",
        "Genie MetaParser replaced by netfish BaseParser",
        "the header may follow blank lines or a prompt echo (Genie required it on line 1)",
    )
    tested_on: ClassVar[tuple[str, ...]] = ("synthetic C9300 output",)
    genie_schema: ClassVar[Any] = {
        "policies": {int: {"target": str, "policy_type": str, "policy_name": str,
                           "feature": str, "tgt_range": str}}}

    header = re.compile(r"^Target\s+Type\s+Policy\s+Feature\s+Target\s+range$")
    row = re.compile(r"^(?P<target>(\S+)|(vlan\s+\S+))\s+(?P<policy_type>[a-zA-Z]+)\s+"
                     r"(?P<policy_name>\S+)\s+(?P<feature>(\S+\s?)+)\s+"
                     r"(?P<tgt_range>vlan\s+\S+)$")

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        ret: dict[str, Any] = {}
        seen_header = False
        index = 0
        for line in output.splitlines():
            line = line.strip()
            if not seen_header:
                seen_header = bool(self.header.match(line))
                continue
            m = self.row.match(line)
            if m:
                index += 1
                g = m.groupdict()
                ret.setdefault("policies", {})[index] = {
                    "target": g["target"], "policy_type": g["policy_type"],
                    "policy_name": g["policy_name"], "feature": g["feature"].strip(),
                    "tgt_range": g["tgt_range"]}
        return ret

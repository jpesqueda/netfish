# Derived from genieparser - https://github.com/CiscoTestAutomation/genieparser
#   File:     src/genie/libs/parser/iosxe/show_lag.py
#   Classes:  ShowLacpInternal, ShowLacpInternalSchema,
#             ShowLacpNeighbor, ShowLacpNeighborSchema
#   Revision: 909afaccc19c9bcfd02de49d6fafd2e831a9631f (2026-12-04)
# Copyright (c) 2021 Cisco Systems, Inc. and/or its affiliates.
# Licensed under the Apache License, Version 2.0 (see ../LICENSE-genieparser.txt, ../NOTICE).
# Modified for netfish (2026), see `modifications` of each class.
"""``show lacp internal`` / ``show lacp neighbor`` (Genie-derived)."""

from __future__ import annotations

import re
from typing import Any, ClassVar

from ...genie_compat.schema import Any as SAny
from ...genie_compat.schema import Optional
from ...normalize import interface_name
from .._base import GenieDerivedParser

_COMMON_MODS = (
    "receives the RAW output as an argument; never calls device.execute()",
    "Genie MetaParser/Common replaced by netfish BaseParser and normalize.interface_name",
    "the {channel_group} variants are registered as netfish command placeholders",
    "a member line before any 'Channel group' header is ignored instead of raising NameError",
)


class ShowLacpInternal(GenieDerivedParser):
    os = ("iosxe", "ios")
    commands = ("show lacp internal", "show lacp {channel_group} internal")
    genie_file = "src/genie/libs/parser/iosxe/show_lag.py"
    genie_class = "ShowLacpInternal"
    schema_id = "lacp.internal.v1"
    modifications = _COMMON_MODS
    tested_on: ClassVar[tuple[str, ...]] = ("synthetic C9300 stack output",)
    genie_schema: ClassVar[Any] = {
        "interfaces": {SAny(): {
            "name": str, "protocol": str,
            "members": {SAny(): {
                "interface": str, "oper_key": int, "admin_key": int, "port_num": int,
                "lacp_port_priority": int, "flags": str, Optional("activity"): str,
                "state": str, "bundled": bool, "port_state": int,
                Optional("lacp_interval"): str}}}}}

    p1 = re.compile(r"^\s*Channel +group +(?P<channel_group>[\d]+)$")
    p2 = re.compile(r"^\s*(?P<interface>[\w\/]+) +(?P<flags>[\w]+)"
                    r" +(?P<state>[\S]+)( +(?P<lacp_interval>[\w]+))?"
                    r" +(?P<lacp_port_priority>[\d]+) +(?P<admin_key>[\w]+)"
                    r" +(?P<oper_key>[\w]+) +(?P<port_num>[\w]+)"
                    r" +(?P<port_state>[\w]+)$")

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        result: dict[str, Any] = {}
        intf_dict: dict[str, Any] | None = None
        for line in output.splitlines():
            line = line.rstrip()
            if not line:
                continue
            m = self.p1.match(line)
            if m:
                name = "Port-channel" + m.group("channel_group")
                intf_dict = result.setdefault("interfaces", {}).setdefault(name, {})
                intf_dict.update({"name": name, "protocol": "lacp"})
                continue
            m = self.p2.match(line)
            if m and intf_dict is not None:
                g = m.groupdict()
                intf = interface_name(g["interface"])
                member = intf_dict.setdefault("members", {}).setdefault(intf, {})
                member["interface"] = intf
                flags = g["flags"]
                if "a" in flags.lower():
                    member["activity"] = "auto"
                member["flags"] = flags
                member["state"] = g["state"]
                member["bundled"] = "bndl" in g["state"]
                member["lacp_port_priority"] = int(g["lacp_port_priority"])
                member["admin_key"] = int(g["admin_key"], 0)
                member["oper_key"] = int(g["oper_key"], 0)
                member["port_num"] = int(g["port_num"], 0)
                member["port_state"] = int(g["port_state"], 0)
                if g["lacp_interval"]:
                    member["lacp_interval"] = g["lacp_interval"]
        return result


class ShowLacpNeighbor(GenieDerivedParser):
    os = ("iosxe", "ios")
    commands = ("show lacp neighbor", "show lacp {channel_group} neighbor")
    genie_file = "src/genie/libs/parser/iosxe/show_lag.py"
    genie_class = "ShowLacpNeighbor"
    schema_id = "lacp.neighbor.v1"
    modifications = _COMMON_MODS
    tested_on: ClassVar[tuple[str, ...]] = ("synthetic C9300 stack output",)
    #: ``age`` changes on every poll (Genie excludes it too)
    dynamic_fields: ClassVar[tuple[str, ...]] = ("age",)
    genie_schema: ClassVar[Any] = {
        "interfaces": {SAny(): {
            "name": str, "protocol": str,
            "members": {SAny(): {
                "interface": str, "activity": str, "oper_key": int, "admin_key": int,
                "port_num": int, "partner_id": str, "age": int, "flags": str,
                "lacp_port_priority": int, Optional("port_state"): int}}}}}

    p1 = re.compile(r"^\s*Channel +group +(?P<channel_group>[\d]+) +neighbors$")
    p2 = re.compile(r"^\s*(?P<interface>[\w\/]+) +(?P<flags>[\w]+)"
                    r" +(?P<lacp_port_priority>[\d]+) +(?P<partner_id>[\w\.]+)"
                    r" +(?P<age>[\d]+)s +(?P<admin_key>[\w]+)"
                    r" +(?P<oper_key>[\w]+) +(?P<port_num>[\w]+)"
                    r"( +(?P<port_state>[\w]+))?$")

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        result: dict[str, Any] = {}
        intf_dict: dict[str, Any] | None = None
        for line in output.splitlines():
            line = line.rstrip()
            if not line:
                continue
            m = self.p1.match(line)
            if m:
                name = "Port-channel" + m.group("channel_group")
                intf_dict = result.setdefault("interfaces", {}).setdefault(name, {})
                intf_dict.update({"name": name, "protocol": "lacp"})
                continue
            m = self.p2.match(line)
            if m and intf_dict is not None:
                g = m.groupdict()
                intf = interface_name(g["interface"])
                member = intf_dict.setdefault("members", {}).setdefault(intf, {})
                member["interface"] = intf
                member["flags"] = g["flags"]
                member["activity"] = "active" if "a" in g["flags"].lower() else "passive"
                member["lacp_port_priority"] = int(g["lacp_port_priority"])
                member["admin_key"] = int(g["admin_key"], 0)
                member["oper_key"] = int(g["oper_key"], 0)
                member["port_num"] = int(g["port_num"], 0)
                member["partner_id"] = g["partner_id"]
                member["age"] = int(g["age"])
                if g["port_state"]:
                    member["port_state"] = int(g["port_state"], 0)
        return result

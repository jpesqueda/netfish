"""Feature ``interface``: estado y direccionamiento IP por interfaz.

Modelo normalizado::

    {"GigabitEthernet1": {"enabled": True, "oper_status": "up",
                          "line_protocol": "up", "ipv4": "10.0.0.1"}}
"""

from __future__ import annotations

from typing import Any

from .base import Feature, register_feature


@register_feature
class Interface(Feature):
    name = "interface"
    commands = {
        "iosxe": ("show ip interface brief",),
        "ios": ("show ip interface brief",),
        "eos": ("show ip interface brief",),
    }

    def _from_ip_int_brief(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        data = parsed.get("show ip interface brief", {}).get("interface", {})
        out: dict[str, Any] = {}
        for name, i in data.items():
            ip = i.get("ip_address")
            out[name] = {
                "enabled": i.get("status") not in ("administratively down", "deleted"),
                "oper_status": "up" if i.get("status") == "up" else "down",
                "line_protocol": i.get("protocol"),
                "ipv4": None if ip in (None, "unassigned") else ip,
            }
        return out

    build_iosxe = _from_ip_int_brief
    build_ios = _from_ip_int_brief

    def build_eos(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        data = parsed.get("show ip interface brief", {}).get("interface", {})
        out: dict[str, Any] = {}
        for name, i in data.items():
            ip = i.get("ip_address")
            out[name] = {
                "enabled": i.get("status") not in ("admin down", "disabled"),
                "oper_status": "up" if i.get("status") == "up" else "down",
                "line_protocol": i.get("protocol"),
                "ipv4": None if ip in (None, "unassigned") else ip.split("/")[0],
            }
            if i.get("mtu"):
                out[name]["mtu"] = i["mtu"]
        return out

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
        "nxos": ("show interface brief", "show ip interface brief vrf all"),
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

    def build_nxos(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        brief = parsed.get("show interface brief", {}).get("interface", {})
        l3: dict[str, Any] = {}
        for vrf in (parsed.get("show ip interface brief vrf all", {}).get("vrf") or {}).values():
            l3.update(vrf.get("interface") or {})
        out: dict[str, Any] = {}
        for name in sorted(set(brief) | set(l3)):
            b, ip = brief.get(name, {}), l3.get(name, {})
            if b:
                enabled = not b.get("admin_down") and b.get("status") != "disabled"
                oper = "up" if b.get("status") == "up" else "down"
            else:
                enabled = ip.get("admin") == "up"
                oper = "up" if ip.get("link") == "up" else "down"
            protocol = ip.get("protocol") or oper
            out[name] = {
                "enabled": enabled,
                "oper_status": oper,
                "line_protocol": "up" if protocol == "up" else "down",
                "ipv4": ip.get("ip_address") or b.get("ip_address"),
            }
        return out

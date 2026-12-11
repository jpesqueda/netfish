"""Feature ``platform``: modelo, versión de software, serie y uptime."""

from __future__ import annotations

from typing import Any

from .base import Feature, register_feature


@register_feature
class Platform(Feature):
    name = "platform"
    commands = {
        "iosxe": ("show version",),
        "ios": ("show version",),
        "eos": ("show version",),
        "nxos": ("show version",),
    }
    diff_exclude = ("uptime",)

    def _cisco(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        v = parsed["show version"]["version"]
        return _clean({
            "os": v.get("os"),
            "version": v.get("version"),
            "model": v.get("chassis"),
            "serial": v.get("chassis_sn"),
            "hostname": v.get("hostname"),
            "uptime": v.get("uptime"),
            "image": v.get("system_image"),
            "memory_kb": int(v["main_mem"]) if v.get("main_mem") else None,
        })

    build_iosxe = _cisco
    build_ios = _cisco

    def build_nxos(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        v = parsed["show version"]["version"]
        return _clean({
            "os": v.get("os"),
            "version": v.get("version"),
            "model": v.get("chassis"),
            "serial": v.get("serial"),
            "hostname": v.get("hostname"),
            "uptime": v.get("uptime"),
            "image": v.get("image"),
            "memory_kb": v.get("memory_kb"),
        })

    def build_eos(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        v = parsed["show version"]
        return _clean({
            "os": "EOS",
            "version": v.get("software_image_version"),
            "model": v.get("model"),
            "serial": v.get("serial_number"),
            "mac_address": v.get("system_mac_address"),
            "uptime": v.get("uptime"),
            "memory_kb": v.get("total_memory_kb"),
        })


def _clean(d: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in d.items() if v is not None}

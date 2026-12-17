"""Device Identity Engine: hostname, model, version, serial... from identification output.

IOS, IOS-XE, NX-OS and EOS use netfish's native ``show version`` parsers.
Other platforms use small regex extractors over their identification command
(best effort, documented as such in ``docs/discovery.md``). A field the device
did not print stays ``None``; nothing is guessed.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Mapping
from typing import Any

from ..capabilities.hardware import family_rule
from .models import DeviceIdentity
from .platforms import PLATFORMS

log = logging.getLogger(__name__)


def _parse(platform: str, command: str, output: str) -> dict[str, Any]:
    from ..engine import get_engine

    try:
        return get_engine().parse(platform, command, output)
    except Exception as exc:  # parser missing or output not parseable: no identity data
        log.debug("identity: %s %r not parsed: %s", platform, command, exc)
        return {}


def _cisco_ios(out: str) -> dict[str, Any]:
    v = _parse("iosxe", "show version", out).get("version", {})
    model = v.get("chassis") or v.get("rtr_type")
    stack = {str(n): m["system_sn"] for n, m in (v.get("switch_num") or {}).items()
             if m.get("system_sn")}
    return {"hostname": v.get("hostname"), "software_version": v.get("version"),
            "model": model, "serial_number": v.get("chassis_sn"),
            "system_image": v.get("system_image"), "uptime": v.get("uptime"),
            "chassis": model, "stack_serials": stack or None,
            "stack_members": len(v.get("switch_num") or {}) or None}


def _nxos(out: str) -> dict[str, Any]:
    v = _parse("nxos", "show version", out).get("version", {})
    chassis = v.get("chassis")
    model = None
    if chassis:  # "Nexus9000 C93180YC-EX" -> "N9K-C93180YC-EX"
        m = re.match(r"Nexus(\d)000\s+(C\S+)", chassis)
        model = f"N{m.group(1)}K-{m.group(2)}" if m else chassis
    return {"hostname": v.get("hostname"), "software_version": v.get("version"),
            "model": model, "chassis": chassis, "serial_number": v.get("serial"),
            "system_image": v.get("image"), "uptime": v.get("uptime")}


def _eos(out: str) -> dict[str, Any]:
    v = _parse("eos", "show version", out)
    return {"software_version": v.get("software_image_version"), "model": v.get("model"),
            "serial_number": v.get("serial_number"), "uptime": v.get("uptime"),
            "chassis": v.get("model")}


def _rx(out: str, patterns: Mapping[str, str]) -> dict[str, Any]:
    found: dict[str, Any] = {}
    for key, rx in patterns.items():
        m = re.search(rx, out, re.IGNORECASE | re.MULTILINE)
        if m:
            found[key] = m.group(1).strip()
    return found


_EXTRACTORS: dict[str, Callable[[str], dict[str, Any]]] = {
    "iosxe": _cisco_ios,
    "ios": _cisco_ios,
    "nxos": _nxos,
    "eos": _eos,
    "iosxr": lambda out: _rx(out, {
        "software_version": r"Cisco IOS XR Software, Version (\S+)",
        "model": r"^cisco (\S+) .*(?:processor|chassis)",
        "uptime": r"uptime is (.+)$"}),
    "asa": lambda out: _rx(out, {
        "software_version": r"Software Version (\S+)",
        "model": r"^Hardware:\s+([^,\s]+)",
        "serial_number": r"^Serial Number:\s+(\S+)",
        "hostname": r"^(\S+) up \d",
        "uptime": r"^\S+ up (.+)$"}),
    "junos": lambda out: _rx(out, {
        "hostname": r"^Hostname:\s+(\S+)",
        "model": r"^Model:\s+(\S+)",
        "software_version": r"^Junos:\s+(\S+)"}),
    "f5": lambda out: _rx(out, {
        "software_version": r"^\s*Version\s+(\S+)",
        "model": r"^\s*Product\s+(BIG-IP)\s*$"}),
    "fortios": lambda out: _rx(out, {
        "software_version": r"^Version:\s+\S+\s+v?([\d.]+)",
        "model": r"^Version:\s+(\S+)",
        "serial_number": r"^Serial-Number:\s+(\S+)",
        "hostname": r"^Hostname:\s+(\S+)"}),
    "panos": lambda out: _rx(out, {
        "hostname": r"^hostname:\s+(\S+)",
        "model": r"^model:\s+(\S+)",
        "serial_number": r"^serial:\s+(\S+)",
        "software_version": r"^sw-version:\s+(\S+)",
        "uptime": r"^uptime:\s+(.+)$"}),
}


def build_identity(platform: str | None, outputs: Mapping[str, str], *, host: str,
                   port: int | None = None, driver: str | None = None,
                   backend: str | None = None, name: str | None = None) -> DeviceIdentity:
    """Identity of a device from its identification outputs (``command -> text``)."""
    ident = DeviceIdentity(management_ip=host, port=port)
    ident.set("connection_driver", driver, "discovery")
    ident.set("connection_backend", backend, "discovery")
    if platform is None:
        return ident
    info = PLATFORMS.get(platform)
    ident.set("platform", platform, "discovery")
    if info is not None:
        ident.set("vendor", info.vendor, "platform registry")
        ident.set("os_name", info.os_name, "platform registry")
    extractor = _EXTRACTORS.get(platform)
    for command, output in outputs.items():
        if extractor is None or not output:
            continue
        for key, value in extractor(output).items():
            if getattr(ident, key) is None:
                ident.set(key, value, command)
    if ident.hostname is None and name and name != host:
        ident.set("hostname", name, "inventory")
    if ident.hostname and "." in ident.hostname:
        ident.set("fqdn", ident.hostname, ident.provenance.get("hostname", ""))
    rule = family_rule(ident.model) or family_rule(ident.chassis)
    if rule is not None:
        ident.set("family", rule.family, f"model {ident.model or ident.chassis}")
        ident.set("virtual", rule.virtual, f"model {ident.model or ident.chassis}")
    return ident


def stack_members(show_switch: str) -> int | None:
    """Number of members in an IOS-XE ``show switch`` table (None when not a table)."""
    rows = re.findall(r"^\s*\*?\s*(\d+)\s+(?:Active|Standby|Member)\s+[0-9a-f.]+\s",
                      show_switch, re.IGNORECASE | re.MULTILINE)
    return len(rows) or None


__all__ = ["build_identity", "stack_members"]

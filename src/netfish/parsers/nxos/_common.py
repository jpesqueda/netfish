"""Helpers shared by the NX-OS parsers."""

from __future__ import annotations

import re

_SHORT = (
    ("ethernet", "Ethernet"), ("eth", "Ethernet"), ("port-channel", "Port-channel"),
    ("po", "Port-channel"), ("loopback", "loopback"), ("lo", "loopback"),
    ("vlan", "Vlan"), ("tunnel", "Tunnel"), ("tun", "Tunnel"), ("mgmt", "mgmt"),
    ("nve", "nve"),
)
_SPLIT = re.compile(r"^([A-Za-z-]+)(\d.*)$")


def intf_name(name: str) -> str:
    """``Eth1/1`` -> ``Ethernet1/1``, ``Po10`` -> ``Port-channel10``, ``Lo0`` -> ``loopback0``."""
    m = _SPLIT.match(name.strip())
    if not m:
        return name.strip()
    prefix, rest = m.group(1).lower(), m.group(2)
    for short, full in _SHORT:
        if prefix == short:
            return full + rest
    return name.strip()


def to_int(text: str) -> int | str:
    return int(text) if text.isdigit() else text

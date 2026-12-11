"""Feature ``arp``: tabla ARP IPv4.

Modelo normalizado (la MAC siempre en formato ``aabb.ccdd.eeff``)::

    {"10.0.0.2": {"mac": "5254.00ab.cdef", "interface": "GigabitEthernet1",
                  "type": "dynamic"}}

La edad de la entrada no se guarda. Entradas incompletas: ``mac`` es ``None``
y ``type`` es ``incomplete``.
"""

from __future__ import annotations

from typing import Any

from ._normalize import clean, mac
from .base import Feature, register_feature


@register_feature
class Arp(Feature):
    name = "arp"
    commands = {
        "iosxe": ("show ip arp",),
        "ios": ("show ip arp",),
        "eos": ("show ip arp",),
        "nxos": ("show ip arp vrf all",),  # parser de Genie
    }

    def _genie_shape(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        data = next(iter(parsed.values()))
        out: dict[str, Any] = {}
        for intf, i in (data.get("interfaces") or {}).items():
            for ip, n in ((i.get("ipv4") or {}).get("neighbors") or {}).items():
                m = mac(n.get("link_layer_address"))
                out[ip] = clean({
                    "mac": m,
                    "interface": intf,
                    "port": n.get("physical_interface") if n.get(
                        "physical_interface") not in (None, intf) else None,
                    "type": "incomplete" if m is None else n.get("origin"),
                })
        for ip, n in (data.get("global_static_table") or {}).items():
            m = mac(n.get("mac_address"))
            out[ip] = clean({"mac": m, "type": "incomplete" if m is None else "static"})
        return dict(sorted(out.items(), key=lambda kv: _ip_key(kv[0])))

    build_iosxe = _genie_shape
    build_ios = _genie_shape
    build_nxos = _genie_shape

    def build_eos(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        data = next(iter(parsed.values()))
        out: dict[str, Any] = {}
        for ip, n in (data.get("ipv4") or {}).items():
            m = mac(n.get("mac_address"))
            out[ip] = clean({
                "mac": m,
                "interface": n.get("interface"),
                "port": n.get("port"),
                "type": "incomplete" if m is None else (
                    "static" if n.get("age") == "N/A" else "dynamic"),
            })
        return dict(sorted(out.items(), key=lambda kv: _ip_key(kv[0])))


def _ip_key(ip: str) -> tuple[int, ...]:
    try:
        return tuple(int(x) for x in ip.split("."))
    except ValueError:
        return (999,)

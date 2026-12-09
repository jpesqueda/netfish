"""Feature ``routing``: tabla de rutas IPv4 por VRF.

Modelo normalizado::

    {"default": {"routes": {
        "10.20.0.0/24": {"protocol": "ospf", "preference": 110, "metric": 3,
                         "next_hops": [{"address": "10.0.0.2",
                                        "interface": "GigabitEthernet1"}]}}}}

No incluye la antigüedad de la ruta, así el diff muestra sólo cambios reales.
"""

from __future__ import annotations

from typing import Any

from ._normalize import routes_from_genie_shape
from .base import Feature, register_feature


@register_feature
class Routing(Feature):
    name = "routing"
    commands = {
        "iosxe": ("show ip route",),
        "ios": ("show ip route",),
        "eos": ("show ip route",),
        "nxos": ("show ip route vrf all",),  # parser de Genie
    }

    def build(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        data = next(iter(parsed.values()))
        return routes_from_genie_shape(data)

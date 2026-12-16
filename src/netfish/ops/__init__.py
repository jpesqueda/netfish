"""Features aprendibles: ``learn(device, "interface")``.

Features integrados: ``interface``, ``platform``, ``routing``, ``bgp``, ``ospf``,
``vlan``, ``arp``, ``acl`` y ``pool`` (F5). En NX-OS los de enrutamiento usan los
parsers de Genie (``pip install "netfish[genie]"``).
Paquetes externos pueden añadir más con el entry point
``netfish.features`` apuntando a una subclase de :class:`Feature`.
"""

from __future__ import annotations

import logging
from importlib.metadata import entry_points
from typing import TYPE_CHECKING, Any

from ..exceptions import FeatureNotSupportedError
from . import acl, arp, bgp, enterprise, interface, ospf, platform, pool, routing, vlan  # noqa: F401
from .base import _FEATURES, Feature, register_feature

if TYPE_CHECKING:
    from ..device import Device

log = logging.getLogger(__name__)
_loaded_eps = False


def _load_entry_points() -> None:
    global _loaded_eps
    if _loaded_eps:
        return
    _loaded_eps = True
    for ep in entry_points(group="netfish.features"):
        try:
            register_feature(ep.load())
        except Exception:
            log.exception("No se pudo cargar el feature %s", ep.name)


def get_feature(name: str) -> type[Feature]:
    _load_entry_points()
    try:
        return _FEATURES[name.lower()]
    except KeyError as exc:
        raise FeatureNotSupportedError(
            f"Feature desconocido {name!r}. Disponibles: {', '.join(list_features())}"
        ) from exc


def list_features() -> list[str]:
    _load_entry_points()
    return sorted(_FEATURES)


def learn(device: Device, feature: str, **kwargs: Any) -> Feature:
    return get_feature(feature)(device).learn(**kwargs)


__all__ = ["Feature", "get_feature", "learn", "list_features", "register_feature"]

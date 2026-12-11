"""Utilidades compartidas por los features: normalizan valores entre fabricantes."""

from __future__ import annotations

import re
from typing import Any

_HEX = re.compile(r"[^0-9a-f]")


def mac(value: str | None) -> str | None:
    """Cualquier formato de MAC -> ``aabb.ccdd.eeff``. ``Incomplete`` -> ``None``."""
    if not value:
        return None
    digits = _HEX.sub("", value.lower())
    if len(digits) != 12:
        return None
    return f"{digits[0:4]}.{digits[4:8]}.{digits[8:12]}"


def as_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def clean(d: dict[str, Any]) -> dict[str, Any]:
    """Quita las claves con ``None`` para que el snapshot sea estable."""
    return {k: v for k, v in d.items() if v is not None}


#: sinónimos de protocolos de enrutamiento entre plataformas
PROTOCOL_ALIASES = {"direct": "connected", "am": "connected", "hmm": "connected"}


def routes_from_genie_shape(parsed: dict[str, Any]) -> dict[str, Any]:
    """``vrf -> address_family -> ipv4 -> routes`` (Genie y nativos) -> modelo ``routing``."""
    out: dict[str, Any] = {}
    for vrf_name, vrf in (parsed.get("vrf") or {}).items():
        routes_out: dict[str, Any] = {}
        for af in (vrf.get("address_family") or {}).values():
            for prefix, r in (af.get("routes") or {}).items():
                hops = []
                nh = r.get("next_hop") or {}
                for hop in (nh.get("next_hop_list") or {}).values():
                    hops.append(clean({"address": hop.get("next_hop"),
                                       "interface": hop.get("outgoing_interface")}))
                for intf in (nh.get("outgoing_interface") or {}):
                    hops.append({"interface": intf})
                proto = str(r.get("source_protocol", "")).lower()
                proto = PROTOCOL_ALIASES.get(proto, proto)
                attached = proto in ("connected", "local")
                if attached:  # NX-OS pone la IP propia como next hop: sólo cuenta la interfaz
                    hops = [{"interface": h["interface"]} for h in hops if "interface" in h]
                hops.sort(key=lambda h: (h.get("address", ""), h.get("interface", "")))
                routes_out[prefix] = clean({
                    "protocol": proto,
                    "preference": None if attached else r.get("route_preference"),
                    "metric": None if attached else r.get("metric"),
                    "next_hops": hops,
                })
        out[vrf_name] = {"routes": routes_out}
    return out


def ospf_state(text: str) -> tuple[str, str | None]:
    """``FULL/DR`` -> (``full``, ``dr``); ``FULL/  -`` -> (``full``, None)."""
    state, _, role = text.partition("/")
    role = role.strip().lower()
    return state.strip().lower(), (None if role in ("", "-") else role)


def bgp_state(text: str) -> tuple[str, int | None]:
    """Columna ``State/PfxRcd`` -> (estado, prefijos recibidos)."""
    text = str(text).strip()
    if text.isdigit():
        return "established", int(text)
    low = text.lower()
    if low.startswith("estab"):
        return "established", None
    return low, None

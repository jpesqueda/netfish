"""Feature ``acl``: listas de acceso IP y sus entradas.

Modelo normalizado::

    {"MGMT-IN": {"type": "extended", "aces": {
        "10": {"action": "permit", "entry": "permit tcp 10.0.0.0 0.0.0.255 any eq 22",
               "matches": 12}}}}

Los contadores (``matches``) se ignoran por defecto al comparar.
"""

from __future__ import annotations

from typing import Any

from ._normalize import as_int
from .base import Feature, register_feature


@register_feature
class Acl(Feature):
    name = "acl"
    commands = {
        "iosxe": ("show access-lists",),
        "ios": ("show access-lists",),
        "eos": ("show ip access-lists",),
        "nxos": ("show access-lists",),  # parser de Genie
    }
    diff_exclude = ("*.matches",)

    def build(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        data = next(iter(parsed.values()))
        if "acl" in data:  # parsers nativos (IOS-XE, EOS)
            return dict(data["acl"])
        return {name: _from_genie(acl) for name, acl in data.items()}


def _from_genie(acl: dict[str, Any]) -> dict[str, Any]:
    """Esquema ACL de Genie (estilo OpenConfig) -> modelo ``acl``."""
    kind = acl.get("acl_type") or ("ipv6" if "ipv6" in str(acl.get("type")) else "extended")
    aces = {}
    for seq, ace in (acl.get("aces") or {}).items():
        action = (ace.get("actions") or {}).get("forwarding", "")
        entry: dict[str, Any] = {"action": action, "entry": _describe(action, ace)}
        hits = as_int((ace.get("statistics") or {}).get("matched_packets"))
        entry["matches"] = hits or 0
        aces[str(seq)] = entry
    return {"type": kind, "aces": aces}


def _describe(action: str, ace: dict[str, Any]) -> str:
    """Reconstruye un texto legible de la regla a partir de ``matches``."""
    matches = ace.get("matches") or {}
    l3: dict[str, Any] = next(iter((matches.get("l3") or {}).values()), {})
    l4: dict[str, Any] = next(iter((matches.get("l4") or {}).values()), {})
    parts = [action]
    if l3.get("protocol"):
        parts.append(str(l3["protocol"]))
    for side in ("source", "destination"):
        nets = l3.get(f"{side}_network") or {}
        if nets:
            parts.append(" ".join(nets))
        op = ((l4.get(f"{side}_port") or {}).get("operator")) or {}
        if op:
            parts.append(f"{op.get('operator')} {op.get('port')}")
    if l4.get("msg_type"):
        parts.append(str(l4["msg_type"]))
    if "log" in str((ace.get("actions") or {}).get("logging", "")).replace("log-none", ""):
        parts.append("log")
    return " ".join(parts)

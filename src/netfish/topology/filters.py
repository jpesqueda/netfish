"""Device filters and network views (0.3.3), shared by CLI, workspace and editor.

Two shapes, both plain JSON:

* **conditions** ``{field: [values]}`` - a device matches when *every* field matches one
  of its values (AND between fields, OR inside a field). Used by bulk operations and
  persistent policies;
* **views** ``{"include": {...}, "exclude": {...}}`` - ``include`` works like conditions,
  and a device is left out when *any* field of ``exclude`` matches (excluding access
  points and the family Catalyst 2960 excludes both).

A view never changes the topology: it only selects what is drawn or exported. The
editor (``assets/editor_core.js``) implements the same rules; ``tests/test_033_editor.py``
runs both implementations on the same data.
"""

from __future__ import annotations

import fnmatch
import ipaddress
from collections.abc import Iterable, Mapping
from typing import Any

from .classify import ENDPOINTS, category_slug, slug
from .models import DeviceNode, NetworkTopology

#: condition field -> DeviceNode attribute
FIELDS: dict[str, str] = {
    "category": "category", "family": "family", "vendor": "vendor", "model": "model",
    "role": "role", "os": "os", "site": "site", "group": "group", "source": "provenance",
    "access": "access_status", "collection": "collection_status",
    "validation": "validation_status", "identity": "identity_status",
    "discovery": "discovery_status", "depth": "discovery_depth", "type": "device_type",
    "hostname": "hostname", "subnet": "management_ip", "id": "id",
}
Conditions = Mapping[str, Iterable[Any]]
ROUTING_KINDS = ("ospf", "bgp", "eigrp", "hsrp", "vrrp")

#: Built-in views. ``neighbors`` also keeps the devices linked to a match;
#: ``link_kinds`` limits the links.
PRESETS: dict[str, dict[str, Any]] = {
    "complete": {"label": "Complete Network"},
    "infrastructure-only": {"label": "Infrastructure Only", "include": {"category": [
        "switch", "router", "firewall", "wireless-controller", "load-balancer"]}},
    "campus": {"label": "Campus Network", "include": {"role": [
        "core", "distribution", "access", "wireless-controller"]}},
    "data-center": {"label": "Data Center", "include": {"role": [
        "spine", "leaf", "border-leaf", "firewall", "load-balancer"]}},
    "routing-only": {"label": "Routing Only", "include": {"type": ["router", "l3-switch"]},
                     "link_kinds": list(ROUTING_KINDS)},
    "wireless": {"label": "Wireless Network", "include": {"category": [
        "access-point", "wireless-controller"]}, "neighbors": True},
    "endpoints-only": {"label": "Endpoints Only", "include": {"category": list(ENDPOINTS)}},
    "no-endpoints": {"label": "No Endpoints",
                     "exclude": {"category": ["access-point", *ENDPOINTS]}},
}
_VIEW_ALIASES = {"complete-network": "complete", "all": "complete", "campus-network": "campus",
                 "infrastructure": "infrastructure-only", "routing": "routing-only",
                 "wireless-network": "wireless", "endpoints": "endpoints-only"}


def preset_name(name: str) -> str | None:
    s = slug(name)
    s = _VIEW_ALIASES.get(s, s)
    return s if s in PRESETS else None


def check_conditions(cond: Any, where: str = "conditions") -> dict[str, list[Any]]:
    """Validated copy: known fields only, every value a list."""
    if not isinstance(cond, Mapping):
        raise ValueError(f"{where}: expected a mapping of field -> values")
    out: dict[str, list[Any]] = {}
    for k, v in cond.items():
        if k not in FIELDS:
            raise ValueError(f"{where}: unknown field {k!r}; use {', '.join(FIELDS)}")
        values = [v] if isinstance(v, (str, int)) else list(v or [])
        if not all(isinstance(x, (str, int)) for x in values):
            raise ValueError(f"{where}.{k}: values must be text or numbers")
        if k == "subnet":
            for x in values:
                try:
                    ipaddress.ip_network(str(x), strict=False)
                except ValueError as exc:
                    raise ValueError(f"{where}.subnet: {exc}") from exc
        if values:
            out[str(k)] = values
    return out


def check_view(view: Any, name: str = "view") -> dict[str, Any]:
    if not isinstance(view, Mapping):
        raise ValueError(f"view {name!r}: expected a mapping")
    out: dict[str, Any] = {"label": str(view.get("label") or name)}
    for side in ("include", "exclude"):
        if view.get(side):
            out[side] = check_conditions(view[side], f"view {name!r}: {side}")
    if view.get("neighbors"):
        out["neighbors"] = True
    if view.get("link_kinds"):
        out["link_kinds"] = [str(k) for k in view["link_kinds"]]
    return out


def _is_glob(text: str) -> bool:
    return "*" in text or "?" in text


def field_matches(node: DeviceNode, name: str, wanted: Any) -> bool:
    value = getattr(node, FIELDS[name])
    text = str(wanted)
    if name == "id":
        return str(value) == text
    if name == "hostname":
        # plain * and ? only, as in the editor
        pattern = text.lower().replace("[", "[[]")
        return any(fnmatch.fnmatchcase(str(v).lower(), pattern)
                   for v in (node.id, node.hostname, node.display_name) if v)
    if name == "subnet":
        try:
            return bool(value) and ipaddress.ip_address(str(value)) in ipaddress.ip_network(
                text, strict=False)
        except ValueError:
            return False
    if name == "category":
        return category_slug(value) == category_slug(text)
    if name == "depth":
        return value is not None and str(value) == text
    if name in ("family", "model"):
        if value and _is_glob(text):
            return fnmatch.fnmatchcase(str(value).lower(), text.lower().replace("[", "[[]"))
        have, want = slug(value) or "unknown", slug(text)
        # "catalyst-2960" also selects "Catalyst 2960 Plus"; "isr" selects "ISR 4000"
        return have == want or have.startswith(want + "-")
    return (slug(value) or "unknown") == slug(text)


def matches(node: DeviceNode, cond: Conditions) -> bool:
    """AND between fields, OR inside a field. Empty conditions match nothing."""
    return bool(cond) and all(any(field_matches(node, f, v) for v in values)
                              for f, values in cond.items())


def excluded_by(node: DeviceNode, cond: Conditions) -> bool:
    return any(field_matches(node, f, v) for f, values in cond.items() for v in values)


def select(topo: NetworkTopology, cond: Conditions) -> list[str]:
    checked = check_conditions(cond)
    return sorted(n.id for n in topo.nodes.values() if matches(n, checked))


def view_ids(topo: NetworkTopology, view: Mapping[str, Any]) -> set[str]:
    """Devices a view shows."""
    include, exclude = view.get("include") or {}, view.get("exclude") or {}
    keep = {n.id for n in topo.nodes.values() if not include or matches(n, include)}
    if view.get("neighbors"):
        core = set(keep)
        for lk in topo.links:
            a, b = lk.devices
            if a in core or b in core:
                keep |= {a, b}
    if exclude:
        keep = {i for i in keep if not excluded_by(topo.nodes[i], exclude)}
    return keep


def view_link_ok(kind: str, view: Mapping[str, Any]) -> bool:
    kinds = view.get("link_kinds")
    return not kinds or kind in kinds


# --------------------------------------------------------------------------- #
def subset(topo: NetworkTopology, ids: Iterable[str],
           link_ok: Any = None) -> NetworkTopology:
    """A topology with only ``ids`` and the links between them (same objects).

    The assurance result is reduced to the findings about the kept devices, and no
    link is ever created between the neighbors of a device that was left out.
    """
    keep = {i for i in ids if i in topo.nodes}
    dropped = set(topo.nodes) - keep
    out = NetworkTopology(
        nodes={i: n for i, n in topo.nodes.items() if i in keep},
        links=[lk for lk in topo.links if set(lk.devices) <= keep
               and (link_ok is None or link_ok(lk))],
        topology_id=topo.topology_id, collected_at=topo.collected_at, source=dict(topo.source),
        warnings=[w for w in topo.warnings if not any(_mentions(w, d) for d in dropped)],
        layouts={k: {i: p for i, p in v.items() if i in keep} for k, v in topo.layouts.items()},
        layout=topo.layout,
        identity_conflicts=[c for c in topo.identity_conflicts
                            if set(c.get("devices") or []) <= keep])
    links = {lk.id for lk in out.links}
    out.redundancy_groups = {
        k: {**g, "members": [m for m in g.get("members") or [] if m in links or m in keep]}
        for k, g in topo.redundancy_groups.items() if k.split(":")[0] in keep}
    out.source.pop("devices", None)
    if topo.assurance:
        a = dict(topo.assurance)
        for key in ("checks", "findings", "risks"):
            a[key] = [f for f in a.get(key) or [] if set(f.get("devices") or []) <= keep
                      and (not f.get("link") or f["link"] in links)]
        a["port_channels"] = [{**b, "neighbors": [x for x in b.get("neighbors") or []
                                                  if x in keep]}
                              for b in a.get("port_channels") or [] if b.get("device") in keep]
        a["redundancy"] = [
            {**r, "upstream_devices": [x for x in r.get("upstream_devices") or [] if x in keep],
             "uplinks": [u for u in r.get("uplinks") or [] if u.get("neighbor") in keep]}
            for r in a.get("redundancy") or [] if r.get("device") in keep]
        if dropped:
            a["filtered"] = True  # the overall status was computed on the whole network
        out.assurance = a
    return out


def _mentions(text: str, name: str) -> bool:
    i = text.find(name)
    while i >= 0:
        before = text[i - 1] if i else " "
        after = text[i + len(name)] if i + len(name) < len(text) else " "
        if not (before.isalnum() or before in "-_.") and not (after.isalnum() or after in "-_"):
            return True
        i = text.find(name, i + 1)
    return False


__all__ = ["FIELDS", "PRESETS", "ROUTING_KINDS", "Conditions", "check_conditions", "check_view",
           "excluded_by", "field_matches", "matches", "preset_name", "select", "subset",
           "view_ids", "view_link_ok"]

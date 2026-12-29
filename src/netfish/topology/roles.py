"""Device role detection (0.3.2) with user overrides.

Roles come, in this order, from:

1. the user's overrides file (``--roles FILE``)::

       devices:
         CORE-01: {role: core, site: HQ, group: core}
       patterns:                 # fnmatch on the device name or hostname
         "ACC-*": {role: access, site: HQ}

2. the device type seen in the evidence (model, OS, CDP/LLDP capabilities):
   firewall, load balancer, wireless controller, access point, phone, server,
   router (a WAN router when it is at the edge of the switched network);
3. the position of each switch in the observed physical topology:
   switches with access ports and uplinks only are ``access``, the switches they
   connect to are ``distribution``, and the switches above those are ``core``
   (a two-tier network gets ``core`` for its collapsed core); a bipartite fabric
   where every leaf connects to every spine gives ``spine`` / ``leaf`` (``border-leaf``
   when a leaf also connects to routers or firewalls);
4. the hostname (``CORE-02``, ``DIST-01``, ``ACC-SW3``), as weak evidence, only for a
   switch or router that was not collected or that rule 3 could not place; the role
   source is then ``hostname``, never ``detected`` (0.3.3);
5. otherwise ``unknown``.

The hardware model alone never decides a role (a Catalyst 9500 is not always a
core switch). Every decision is recorded in ``role_evidence`` with its source.
"""

from __future__ import annotations

import fnmatch
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .models import ROLES, LinkStatus, NetworkTopology

SWITCHES = ("switch", "l3-switch")
_TYPE_ROLE = {"firewall": "firewall", "load-balancer": "load-balancer",
              "wireless-controller": "wireless-controller", "access-point": "access-point",
              "phone": "phone", "server": "server", "camera": "endpoint",
              "printer": "endpoint", "workstation": "endpoint", "iot-device": "endpoint",
              "storage": "endpoint", "hypervisor": "server"}
_NAME_ROLE = tuple((re.compile(rf"(?:^|[-_.\d]){word}(?=$|[-_.\d]|SW)", re.IGNORECASE), role)
                   for word, role in (
    ("CORE", "core"), ("(?:DIST|DISTRIBUTION|DSW|AGG)", "distribution"),
    ("(?:ACC|ACCESS|ASW|IDF)", "access"), ("SPINE", "spine"),
    ("(?:BORDER-?LEAF|BLEAF|BL)", "border-leaf"), ("LEAF", "leaf")))


def role_from_name(hostname: str | None) -> str | None:
    return next((role for rx, role in _NAME_ROLE if rx.search(hostname or "")), None)


def load_overrides(path: str | Path | None) -> dict[str, Any]:
    if not path:
        return {}
    import yaml

    p = Path(path)
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8-sig")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise ValueError(f"{p}: cannot read the roles file: {exc}") from exc
    if not isinstance(data, Mapping) or set(data) - {"devices", "patterns"}:
        raise ValueError(f"{p}: expected 'devices:' and/or 'patterns:'")
    for section in ("devices", "patterns"):
        for name, v in (data.get(section) or {}).items():
            if not isinstance(v, Mapping) or set(v) - {"role", "site", "group"}:
                raise ValueError(f"{p}: {section}.{name}: only role, site and group are "
                                 "accepted")
            if v.get("role") and v["role"] not in ROLES:
                raise ValueError(f"{p}: {section}.{name}: unknown role {v['role']!r}; use one "
                                 f"of {', '.join(ROLES)}")
    return dict(data)


def _override(overrides: Mapping[str, Any], node_id: str, hostname: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for pat, v in (overrides.get("patterns") or {}).items():
        if fnmatch.fnmatchcase(node_id, pat) or fnmatch.fnmatchcase(hostname, pat):
            out.update({k: x for k, x in v.items() if x})
    for name, v in (overrides.get("devices") or {}).items():
        if name in (node_id, hostname):
            out.update({k: x for k, x in v.items() if x})
    return out


def _neighbors(topo: NetworkTopology) -> dict[str, set[str]]:
    nb: dict[str, set[str]] = {n: set() for n in topo.nodes}
    for lk in topo.physical_links():
        a, b = lk.devices
        if a != b:
            nb[a].add(b)
            nb[b].add(a)
    return nb


def _access_ports(node: Any) -> int:
    return sum(1 for d in node.interfaces.values() if d.get("mode") == "access"
               and d.get("oper_status") == "up")


def apply_roles(topo: NetworkTopology, overrides: Mapping[str, Any]) -> None:
    _detect(topo, overrides)
    for node in topo.nodes.values():  # weak evidence last, and labelled as such
        if node.device_type not in (*SWITCHES, "router") or node.role_source == "user":
            continue
        role = role_from_name(node.hostname)
        if role and role != node.role and (node.role == "unknown" or not node.verified):
            node.role, node.role_source = role, "hostname"
            node.role_evidence = [f"hostname {node.hostname!r} (weak evidence, not verified)"]


def _detect(topo: NetworkTopology, overrides: Mapping[str, Any]) -> None:
    nb = _neighbors(topo)
    fixed: set[str] = set()
    for node in topo.nodes.values():
        ov = _override(overrides, node.id, node.hostname)
        if ov.get("site"):
            node.site = ov["site"]
        if ov.get("group"):
            node.group = ov["group"]
        if ov.get("role"):
            node.role, node.role_source = ov["role"], "user"
            node.role_evidence = ["set by the roles file"]
            fixed.add(node.id)
            continue
        role = _TYPE_ROLE.get(node.device_type)
        if role:
            node.role, node.role_source = role, "detected"
            node.role_evidence = [f"device type {node.device_type} (model/platform/"
                                  "capabilities)"]
            fixed.add(node.id)
    switches = {n.id for n in topo.nodes.values() if n.device_type in SWITCHES}
    sw_nb = {s: nb[s] & switches for s in switches}
    if _spine_leaf(topo, switches, sw_nb, fixed):
        _routers(topo, nb, switches, fixed)
        return
    # access: switches with active access ports and at most a few switch neighbors
    # (0.3.3: a switch that aggregates several switches and has only a few access ports,
    # e.g. for servers or a controller, is not an access switch)
    access = {s for s in switches - fixed
              if (ports := _access_ports(topo.nodes[s])) > 0 and topo.nodes[s].verified
              and (len(sw_nb[s]) < 3 or ports >= 3 * len(sw_nb[s]))}
    # An access switch can have no attached clients yet (e.g. a lab). Its
    # confirmed trunk uplinks to one or two routed switches are still evidence
    # of an edge role. Do not infer from a hostname or management IP alone.
    trunk_uplinks: dict[str, set[str]] = {}
    for link in topo.physical_links():
        if link.status is not LinkStatus.CONFIRMED:
            continue
        for local, remote in ((link.a, link.b), (link.b, link.a)):
            if local.mode == "trunk" and remote.mode == "trunk":
                trunk_uplinks.setdefault(local.device, set()).add(remote.device)
    trunk_edge = {s for s in switches - fixed if topo.nodes[s].verified
                  and topo.nodes[s].device_type == "switch"
                  and 1 <= len(sw_nb[s]) <= 2
                  and sw_nb[s] <= trunk_uplinks.get(s, set())
                  and all(topo.nodes[n].device_type == "l3-switch" and
                          topo.nodes[n].verified for n in sw_nb[s])}
    access |= trunk_edge
    # discovered switches only seen as a leaf of the switched graph
    access |= {s for s in switches - fixed if not topo.nodes[s].verified
               and len(sw_nb[s]) == 1 and not any(topo.nodes[x].role == "access"
                                                  for x in sw_nb[s])
               and _access_ports(topo.nodes[next(iter(sw_nb[s]))]) == 0}
    upper = {x for s in access for x in sw_nb[s]} - access - fixed
    above = {x for s in upper for x in sw_nb[s]} - access - upper - fixed
    for s in sorted(access):
        evidence = ("confirmed trunk uplinks to routed switches"
                    if s in trunk_edge and not _access_ports(topo.nodes[s])
                    else f"{_access_ports(topo.nodes[s])} access port(s) up"
                    if topo.nodes[s].verified else "edge switch of the observed topology")
        _set(topo, s, "access", evidence)
    if above:
        for s in sorted(upper):
            _set(topo, s, "distribution", "connects access switches to the switches above")
        for s in sorted(above):
            _set(topo, s, "core", "above the distribution layer")
    else:
        for s in sorted(upper):
            _set(topo, s, "core", "access switches uplink here and there is no layer above "
                                  "(collapsed core / distribution)")
    _routers(topo, nb, switches, fixed)


def _set(topo: NetworkTopology, node_id: str, role: str, why: str) -> None:
    node = topo.nodes[node_id]
    node.role, node.role_source = role, "detected"
    node.role_evidence = [f"topology: {why}"]


def _routers(topo: NetworkTopology, nb: dict[str, set[str]], switches: set[str],
             fixed: set[str]) -> None:
    for node in topo.nodes.values():
        if node.id in fixed or node.device_type != "router":
            continue
        if nb[node.id] & switches or not nb[node.id]:
            _set(topo, node.id, "wan-router", "router at the edge of the switched network")
        else:
            _set(topo, node.id, "router", "router")


def _spine_leaf(topo: NetworkTopology, switches: set[str], sw_nb: dict[str, set[str]],
                fixed: set[str]) -> bool:
    """A bipartite switch fabric where every leaf connects to every spine."""
    cand = {s for s in switches - fixed if topo.nodes[s].verified or sw_nb[s]}
    if len(cand) < 4:
        return False
    names = {s: (topo.nodes[s].hostname or s).lower() for s in cand}
    spines = {s for s in cand if "spine" in names[s]}
    if not spines:
        # spines: switches whose switch neighbors are never connected to each other
        degree = sorted(cand, key=lambda s: -len(sw_nb[s]))
        top = len(sw_nb[degree[0]])
        spines = {s for s in cand if len(sw_nb[s]) == top}
    leaves = cand - spines
    if len(spines) < 2 or len(leaves) < 2:
        return False
    for s in spines:
        if sw_nb[s] & spines or not leaves <= sw_nb[s]:
            return False
    for leaf in leaves:
        if sw_nb[leaf] & leaves or not spines <= sw_nb[leaf]:
            return False
    for s in sorted(spines):
        _set(topo, s, "spine", "connects to every leaf and to no other spine")
    nb = _neighbors(topo)
    for leaf in sorted(leaves):
        external = {x for x in nb[leaf] if topo.nodes[x].device_type in ("router", "firewall")}
        if external:
            _set(topo, leaf, "border-leaf", "leaf connected to router(s)/firewall(s): "
                 + ", ".join(sorted(external)))
        else:
            _set(topo, leaf, "leaf", "connects to every spine and to no other leaf")
    return True


__all__ = ["apply_roles", "load_overrides"]

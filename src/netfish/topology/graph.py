"""Graph analysis of the observed physical topology (0.3.2), without dependencies.

Parallel links between two devices count as one adjacency here: the questions are
about devices and paths (which device or which device pair, if lost, splits the
observed network), not about cables. Results are *possible* risks inside the
observed topology only: devices that were not collected, the forwarding design
(STP, routing) and application dependencies are not known.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from .models import LinkStatus, NetworkTopology

INFRA_TYPES = ("switch", "l3-switch", "router", "firewall", "load-balancer",
               "wireless-controller")


def adjacency(topo: NetworkTopology, *, infrastructure_only: bool = True,
              operational_only: bool = False,
              statuses: Iterable[LinkStatus] = (LinkStatus.CONFIRMED, LinkStatus.INFERRED,
                                                LinkStatus.UNVERIFIED)
              ) -> dict[str, set[str]]:
    keep = set(statuses)
    nodes = {n.id for n in topo.nodes.values()
             if not infrastructure_only or n.device_type in INFRA_TYPES or n.in_inventory}
    adj: dict[str, set[str]] = {n: set() for n in nodes}
    for lk in topo.physical_links():
        a, b = lk.devices
        if a == b or a not in nodes or b not in nodes or lk.status not in keep:
            continue
        if operational_only and lk.oper_up is False:
            continue
        adj[a].add(b)
        adj[b].add(a)
    return adj


def components(adj: dict[str, set[str]]) -> list[list[str]]:
    seen: set[str] = set()
    out = []
    for start in sorted(adj):
        if start in seen:
            continue
        comp, stack = [], [start]
        seen.add(start)
        while stack:
            n = stack.pop()
            comp.append(n)
            for m in sorted(adj[n]):
                if m not in seen:
                    seen.add(m)
                    stack.append(m)
        out.append(sorted(comp))
    return out


def articulation_points_and_bridges(adj: dict[str, set[str]]
                                    ) -> tuple[set[str], set[tuple[str, str]]]:
    """Tarjan's algorithm, iterative (safe for thousands of devices)."""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    aps: set[str] = set()
    bridges: set[tuple[str, str]] = set()
    counter = 0
    for root in sorted(adj):
        if root in index:
            continue
        index[root] = low[root] = counter
        counter += 1
        children_of_root = 0
        stack: list[tuple[str, str | None, Any]] = [(root, None, iter(sorted(adj[root])))]
        while stack:
            node, parent, it = stack[-1]
            nxt = next(it, None)
            if nxt is None:
                stack.pop()
                if parent is not None:
                    low[parent] = min(low[parent], low[node])
                    if low[node] > index[parent]:
                        bridges.add((min(parent, node), max(parent, node)))
                    if parent != root and low[node] >= index[parent]:
                        aps.add(parent)
                continue
            if nxt == parent:
                continue
            if nxt in index:
                low[node] = min(low[node], index[nxt])
            else:
                index[nxt] = low[nxt] = counter
                counter += 1
                if node == root:
                    children_of_root += 1
                stack.append((nxt, node, iter(sorted(adj[nxt]))))
        if children_of_root > 1:
            aps.add(root)
    return aps, bridges


def degree(adj: dict[str, set[str]]) -> dict[str, int]:
    return {n: len(v) for n, v in adj.items()}


__all__ = ["INFRA_TYPES", "adjacency", "articulation_points_and_bridges", "components",
           "degree"]

"""Deterministic diagram layouts (0.3.2).

The same topology always gives the same coordinates (nodes are ordered by role
tier, site, group and name; the force-directed layout starts from the hierarchical
one and uses no randomness). Saved positions (``--positions FILE``) override the
computed ones for the nodes they name, so a diagram edited once keeps its shape.

Coordinates are abstract pixels (x right, y down); exporters scale them.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from pathlib import Path

from .graph import adjacency
from .models import ROLE_TIER, NetworkTopology

LAYOUTS = ("automatic", "hierarchical", "core-distribution-access", "spine-leaf",
           "force-directed", "radial", "ring", "grid")
DX, DY = 210.0, 170.0
Pos = dict[str, dict[str, float]]


def _key(topo: NetworkTopology, n: str) -> tuple[str, str, str]:
    node = topo.nodes[n]
    return (node.site or "", node.group or "", n.lower())


def _rows(topo: NetworkTopology, rows: dict[int, list[str]], adj: Mapping[str, set[str]]
          ) -> Pos:
    pos: Pos = {}
    width = max((len(v) for v in rows.values()), default=1)
    placed: dict[str, float] = {}
    for tier in sorted(rows):
        names = sorted(rows[tier], key=lambda n: _key(topo, n))
        rank = {n: i for i, n in enumerate(names)}

        # barycenter of already placed neighbors keeps links short (stable tie-break)
        def bary(n: str, rank: dict[str, int] = rank) -> tuple[str, float, int]:
            xs = [placed[m] for m in adj.get(n, ()) if m in placed]
            return (topo.nodes[n].site or "", sum(xs) / len(xs) if xs else math.inf, rank[n])
        names.sort(key=bary)
        off = (width - len(names)) * DX / 2
        for i, n in enumerate(names):
            x = off + i * DX
            pos[n] = {"x": round(x, 1), "y": round(tier * DY, 1)}
            placed[n] = x
    return pos


def hierarchical(topo: NetworkTopology) -> Pos:
    adj = adjacency(topo, infrastructure_only=False)
    tiers = sorted({ROLE_TIER.get(n.role, 3) for n in topo.nodes.values()})
    rank = {t: i for i, t in enumerate(tiers)}
    sites = sorted({n.site or "" for n in topo.nodes.values()})
    pos: Pos = {}
    x0 = 0.0
    for site in sites:  # one block per site, side by side
        rows: dict[int, list[str]] = {}
        for node in topo.nodes.values():
            if (node.site or "") == site:
                rows.setdefault(rank[ROLE_TIER.get(node.role, 3)], []).append(node.id)
        block = _rows(topo, rows, adj)
        if not block:
            continue
        minx = min(p["x"] for p in block.values())
        for n, p in block.items():
            pos[n] = {"x": round(p["x"] - minx + x0, 1), "y": p["y"]}
        x0 = max(p["x"] for p in pos.values()) + DX * 1.5
    return pos


def spine_leaf(topo: NetworkTopology) -> Pos:
    adj = adjacency(topo, infrastructure_only=False)
    rows: dict[int, list[str]] = {}
    for n in topo.nodes.values():
        tier = 0 if n.role == "spine" else 1 if n.role in ("leaf", "border-leaf") else \
            (-1 if n.role in ("wan-router", "router", "firewall") else 2)
        rows.setdefault(tier + 1, []).append(n.id)
    return _rows(topo, rows, adj)


def grid(topo: NetworkTopology) -> Pos:
    names = sorted(topo.nodes, key=lambda n: (ROLE_TIER.get(topo.nodes[n].role, 3),
                                              *_key(topo, n)))
    cols = max(1, math.ceil(math.sqrt(len(names))))
    return {n: {"x": (i % cols) * DX, "y": (i // cols) * DY} for i, n in enumerate(names)}


def ring(topo: NetworkTopology) -> Pos:
    names = sorted(topo.nodes, key=lambda n: (ROLE_TIER.get(topo.nodes[n].role, 3),
                                              *_key(topo, n)))
    r = max(250.0, len(names) * DX / (2 * math.pi))
    out = {}
    for i, n in enumerate(names):
        a = 2 * math.pi * i / max(len(names), 1) - math.pi / 2
        out[n] = {"x": round(r + r * math.cos(a), 1), "y": round(r + r * math.sin(a), 1)}
    return out


def radial(topo: NetworkTopology) -> Pos:
    adj = adjacency(topo, infrastructure_only=False)
    if not adj:
        return grid(topo)
    center = sorted(adj, key=lambda n: (-len(adj[n]), ROLE_TIER.get(topo.nodes[n].role, 3),
                                        n))[0]
    level = {center: 0}
    queue = [center]
    while queue:
        n = queue.pop(0)
        for m in sorted(adj[n]):
            if m not in level:
                level[m] = level[n] + 1
                queue.append(m)
    far = max(level.values(), default=0) + 1
    for n in sorted(topo.nodes):
        level.setdefault(n, far)
    rings: dict[int, list[str]] = {}
    for n, lv in level.items():
        rings.setdefault(lv, []).append(n)
    out: dict[str, dict[str, float]] = {}
    for lv, names in sorted(rings.items()):
        names.sort(key=lambda n: _key(topo, n))
        r = lv * max(DY * 1.3, len(names) * DX / (2 * math.pi))
        for i, n in enumerate(names):
            a = 2 * math.pi * i / max(len(names), 1)
            out[n] = {"x": round(r * math.cos(a), 1), "y": round(r * math.sin(a), 1)}
    return _shift(out)


def force_directed(topo: NetworkTopology, iterations: int | None = None) -> Pos:
    """Fruchterman-Reingold from the hierarchical layout (deterministic)."""
    names = sorted(topo.nodes)
    n = len(names)
    if n > 400:  # O(n^2) per iteration: keep large networks hierarchical
        return hierarchical(topo)
    start = hierarchical(topo)
    adj = adjacency(topo, infrastructure_only=False)
    px = {k: start[k]["x"] for k in names}
    py = {k: start[k]["y"] for k in names}
    k = DX * 0.9
    steps = iterations if iterations is not None else (60 if n <= 100 else 25)
    temp = DX
    for _ in range(steps):
        dx = dict.fromkeys(names, 0.0)
        dy = dict.fromkeys(names, 0.0)
        for i, a in enumerate(names):
            for b in names[i + 1:]:
                ddx, ddy = px[a] - px[b], py[a] - py[b]
                d2 = ddx * ddx + ddy * ddy or 0.01
                f = k * k / d2
                dx[a] += ddx * f
                dy[a] += ddy * f
                dx[b] -= ddx * f
                dy[b] -= ddy * f
        for a in names:
            for b in adj.get(a, ()):
                if a < b:
                    ddx, ddy = px[a] - px[b], py[a] - py[b]
                    d = math.sqrt(ddx * ddx + ddy * ddy) or 0.01
                    f = d / k
                    dx[a] -= ddx * f
                    dy[a] -= ddy * f
                    dx[b] += ddx * f
                    dy[b] += ddy * f
        for a in names:
            d = math.sqrt(dx[a] ** 2 + dy[a] ** 2) or 0.01
            step = min(d, temp)
            px[a] += dx[a] / d * step
            py[a] += dy[a] / d * step
        temp *= 0.92
    return _shift({a: {"x": round(px[a], 1), "y": round(py[a], 1)} for a in names})


def _shift(pos: Pos) -> Pos:
    if not pos:
        return pos
    mx = min(p["x"] for p in pos.values())
    my = min(p["y"] for p in pos.values())
    return {n: {"x": round(p["x"] - mx, 1), "y": round(p["y"] - my, 1)} for n, p in pos.items()}


def choose(topo: NetworkTopology) -> str:
    roles = {n.role for n in topo.nodes.values()}
    if "spine" in roles:
        return "spine-leaf"
    if roles & {"core", "distribution", "access", "wan-router", "firewall"}:
        return "hierarchical"
    return "force-directed" if len(topo.nodes) <= 200 else "grid"


_FUNCS = {"hierarchical": hierarchical, "core-distribution-access": hierarchical,
          "spine-leaf": spine_leaf, "force-directed": force_directed, "radial": radial,
          "ring": ring, "grid": grid}


def compute(topo: NetworkTopology, layout: str = "automatic", *,
            positions: Mapping[str, Mapping[str, float]] | None = None,
            all_layouts: bool = True) -> str:
    """Compute ``layout`` (and, for the HTML viewer, the others); returns its name."""
    if layout not in LAYOUTS:
        raise ValueError(f"unknown layout {layout!r}; use one of {', '.join(LAYOUTS)}")
    chosen = choose(topo) if layout == "automatic" else layout
    names = [chosen] if not all_layouts else [x for x in _FUNCS if x !=
                                              "core-distribution-access"]
    if chosen not in names:
        names.append(chosen)
    if all_layouts and len(topo.nodes) > 400:
        names = [x for x in names if x in (chosen, "hierarchical", "grid")]
    topo.layouts = {}
    for name in names:
        pos = _FUNCS[name](topo)
        for n, p in (positions or {}).items():
            if n in pos and "x" in p and "y" in p:
                pos[n] = {"x": float(p["x"]), "y": float(p["y"])}
        topo.layouts[name] = pos
    topo.layout = chosen
    for n, node in topo.nodes.items():
        node.position = dict(topo.layouts[chosen].get(n) or {"x": 0.0, "y": 0.0})
    return chosen


def load_positions(path: str | Path | None) -> dict[str, dict[str, float]]:
    if not path or not Path(path).is_file():
        return {}
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    return {str(k): {"x": float(v["x"]), "y": float(v["y"])} for k, v in data.items()
            if isinstance(v, Mapping) and "x" in v and "y" in v}


def save_positions(topo: NetworkTopology, path: str | Path) -> Path:
    p = Path(path)
    p.write_text(json.dumps({n: node.position for n, node in sorted(topo.nodes.items())
                             if node.position}, indent=2), encoding="utf-8")
    return p


__all__ = ["LAYOUTS", "choose", "compute", "load_positions", "save_positions"]

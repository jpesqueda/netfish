"""Deterministic diagram layouts (0.3.2).

The same topology always gives the same coordinates (nodes are ordered by role
tier, site, group and name; the force-directed layout starts from the hierarchical
one and uses no randomness). Saved positions (``--positions FILE``) override the
computed ones for the nodes they name, so a diagram edited once keeps its shape.

Coordinates are abstract pixels (x right, y down); exporters scale them.

0.3.3 keeps four things apart: the *discovery depth* (hops from the seed), the *network
role*, the *visual tier* (:func:`visual_tiers`: the role, or the tier of a redundant twin
when the role is unknown - never the depth) and the *position*. Wide tiers are wrapped,
link crossings are reduced with barycenter sweeps, and :func:`relayout` recomputes only
some devices, leaving locked ones where they are and never on top of each other.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Collection, Iterable, Mapping
from pathlib import Path

from .graph import adjacency
from .models import ROLE_TIER, NetworkTopology

LAYOUTS = ("automatic", "hierarchical", "core-distribution-access", "spine-leaf",
           "force-directed", "radial", "ring", "grid", "dual-core", "hub-and-spoke", "mesh",
           "manual")
DX, DY = 210.0, 170.0
#: a tier with more devices than this is wrapped into several rows
WRAP = 24
Pos = dict[str, dict[str, float]]


def _key(topo: NetworkTopology, n: str) -> tuple[str, str, str]:
    node = topo.nodes[n]
    return (node.site or "", node.group or "", n.lower())


_NUM = re.compile(r"\d+")


def twins(topo: NetworkTopology, adj: Mapping[str, set[str]]) -> dict[str, str]:
    """Redundant pairs: device -> its twin, for drawing them side by side.

    Two infrastructure devices are twins when their names differ only in the last number
    and they are linked to each other or share a neighbor, or when they are HSRP/VRRP peers.
    """
    out: dict[str, str] = {}
    for lk in topo.links:
        if lk.kind in ("hsrp", "vrrp"):
            a, b = lk.devices
            out.setdefault(a, b)
            out.setdefault(b, a)
    stems: dict[str, list[str]] = {}
    for node in topo.nodes.values():
        name = node.hostname or node.id
        nums = list(_NUM.finditer(name))
        if nums and node.category not in ("ip-phone", "access-point"):
            m = nums[-1]
            stems.setdefault(name[:m.start()].lower() + "#" + name[m.end():].lower(),
                             []).append(node.id)
    for ids in stems.values():
        ids.sort(key=str.lower)
        for a, b in zip(ids[::2], ids[1::2], strict=False):
            if a not in out and b not in out and (
                    b in adj.get(a, ()) or adj.get(a, set()) & adj.get(b, set())):
                out[a], out[b] = b, a
    return out


def visual_tiers(topo: NetworkTopology, adj: Mapping[str, set[str]] | None = None
                 ) -> dict[str, int]:
    """Drawing tier of every device: its role, else its twin's role. Never the depth."""
    adj = adj if adj is not None else adjacency(topo, infrastructure_only=False)
    pair = twins(topo, adj)
    tier: dict[str, int] = {}
    for n in topo.nodes.values():
        role = n.role
        twin = topo.nodes.get(pair.get(n.id, ""))
        if role == "unknown" and twin is not None and n.category in ("switch", "unknown"):
            role = twin.role
        tier[n.id] = ROLE_TIER.get(role, 3)
        if role == "unknown" and n.category in ("internet", "isp", "wan", "cloud"):
            tier[n.id] = 0
    return tier


def _crossings(order: Mapping[int, list[str]], adj: Mapping[str, set[str]]) -> int:
    """Link crossings between consecutive rows."""
    rows = [order[t] for t in sorted(order)]
    total = 0
    for up, low in zip(rows, rows[1:], strict=False):
        rank = {n: i for i, n in enumerate(low)}
        ends = [r for u in up for r in sorted(rank[m] for m in adj.get(u, ()) if m in rank)]
        size = len(low) + 1
        tree = [0] * (size + 1)  # inversions with a Fenwick tree
        for k, r in enumerate(ends):
            i, below = r + 1, 0
            while i:
                below += tree[i]
                i -= i & -i
            total += k - below
            i = r + 1
            while i <= size:
                tree[i] += 1
                i += i & -i
    return total


def _rows(topo: NetworkTopology, rows: dict[int, list[str]], adj: Mapping[str, set[str]]
          ) -> Pos:
    """Rows of devices, ordered to keep links short and with few crossings."""
    pair = twins(topo, adj)
    order = {t: sorted(v, key=lambda n: _key(topo, n)) for t, v in rows.items() if v}
    tiers = sorted(order)

    def sweep(cur: dict[int, list[str]], seq: list[int]) -> dict[int, list[str]]:
        new = dict(cur)
        at = {n: (i + 0.5) / len(v) for v in new.values() for i, n in enumerate(v)}
        for prev, t in zip(seq, seq[1:], strict=False):
            near = set(new[prev])
            rank = {n: i for i, n in enumerate(new[t])}

            def bary(n: str, near: set[str] = near, rank: dict[str, int] = rank
                     ) -> tuple[str, float, int]:
                xs = [at[m] for m in adj.get(n, ()) if m in near] or \
                    [at[m] for m in adj.get(n, ()) if m in at]
                return (topo.nodes[n].site or "", sum(xs) / len(xs) if xs else at[n], rank[n])
            new[t] = sorted(new[t], key=bary)
            for i, n in enumerate(new[t]):
                at[n] = (i + 0.5) / len(new[t])
        return new

    best, score = order, _crossings(order, adj)
    cur = order
    for k in range(6):
        if not score:
            break
        cur = sweep(cur, tiers if k % 2 == 0 else tiers[::-1])
        c = _crossings(cur, adj)
        if c < score:
            best, score = cur, c
    pos: Pos = {}
    lines: list[list[str]] = []
    gaps: list[float] = []
    for t in tiers:
        names = _pairs_together(best[t], pair)
        if len(names) <= WRAP:
            lines.append(names)
            gaps.append(DY)
            continue
        cols = max(WRAP, math.ceil(math.sqrt(len(names) * 3)))
        for i in range(0, len(names), cols):
            lines.append(names[i:i + cols])
            gaps.append(DY * 0.6 if i + cols < len(names) else DY)
    width = max((len(v) for v in lines), default=1)
    y = 0.0
    for names, gap in zip(lines, gaps, strict=True):
        off = (width - len(names)) * DX / 2
        for i, n in enumerate(names):
            pos[n] = {"x": round(off + i * DX, 1), "y": round(y, 1)}
        y += gap
    return pos


def _pairs_together(names: list[str], pair: Mapping[str, str]) -> list[str]:
    out: list[str] = []
    done: set[str] = set()
    inside = set(names)
    for n in names:
        if n in done:
            continue
        mate = pair.get(n)
        group = [n, mate] if mate in inside and mate not in done and mate != n else [n]
        out += [str(x) for x in group]
        done |= {str(x) for x in group}
    return out


def hierarchical(topo: NetworkTopology) -> Pos:
    adj = adjacency(topo, infrastructure_only=False)
    tier = visual_tiers(topo, adj)
    rank = {t: i for i, t in enumerate(sorted(set(tier.values())))}
    pos: Pos = {}
    x0 = 0.0
    for site in sorted({n.site or "" for n in topo.nodes.values()}):  # one block per site
        rows: dict[int, list[str]] = {}
        for node in topo.nodes.values():
            if (node.site or "") == site:
                rows.setdefault(rank[tier[node.id]], []).append(node.id)
        block = _rows(topo, rows, adj)
        minx = min(p["x"] for p in block.values())
        for n, p in block.items():
            pos[n] = {"x": round(p["x"] - minx + x0, 1), "y": p["y"]}
        x0 = max(p["x"] for p in pos.values()) + DX * 1.5
    return pos


def dual_core(topo: NetworkTopology) -> Pos:
    """Hierarchical, with the two core (or best connected) switches centered on top."""
    adj = adjacency(topo, infrastructure_only=False)
    cores = sorted(n.id for n in topo.nodes.values() if n.role == "core")
    if len(cores) < 2:
        infra = [n.id for n in topo.nodes.values() if n.category in ("switch", "router")]
        cores = sorted(infra, key=lambda n: (-len(adj.get(n, ())), n))[:2]
    tier = visual_tiers(topo, adj)
    rows: dict[int, list[str]] = {}
    for n in topo.nodes:
        t = 1 if n in cores else max(2, tier[n]) if tier[n] else 0
        rows.setdefault(t, []).append(n)
    return _rows(topo, rows, adj)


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


def _circle(names: list[str]) -> Pos:
    r = max(250.0, len(names) * DX / (2 * math.pi)) if len(names) > 1 else 0.0
    out = {}
    for i, n in enumerate(names):
        a = 2 * math.pi * i / max(len(names), 1) - math.pi / 2
        out[n] = {"x": round(r + r * math.cos(a), 1), "y": round(r + r * math.sin(a), 1)}
    return out


def _role_order(topo: NetworkTopology, names: Iterable[str]) -> list[str]:
    return sorted(names, key=lambda n: (ROLE_TIER.get(topo.nodes[n].role, 3), *_key(topo, n)))


def ring(topo: NetworkTopology) -> Pos:
    """A circle that follows the links, so a real ring is drawn without crossings."""
    adj = adjacency(topo, infrastructure_only=False)
    order: list[str] = []
    done: set[str] = set()
    for start in _role_order(topo, topo.nodes):
        cur: str | None = start
        while cur is not None and cur not in done:
            done.add(cur)
            order.append(cur)
            nxt = [m for m in adj.get(cur, ()) if m not in done]
            cur = min(nxt, key=lambda m: (len(adj[m]), m), default=None)
    return _circle(order)


def mesh(topo: NetworkTopology) -> Pos:
    """Infrastructure on a circle (every link visible), end devices on an outer one."""
    adj = adjacency(topo, infrastructure_only=False)
    inner = [n for n in _role_order(topo, topo.nodes) if len(adj.get(n, ())) > 1]
    outer = [n for n in topo.nodes if n not in set(inner)]
    if not inner or not outer:
        return _circle(_role_order(topo, topo.nodes))
    pos = _circle(inner)
    r_in = max(250.0, len(inner) * DX / (2 * math.pi)) if len(inner) > 1 else 0.0
    r_out = max(r_in + 1.6 * DX, len(outer) * DX / (2 * math.pi))
    angle = {n: math.atan2(p["y"] - r_in, p["x"] - r_in) for n, p in pos.items()}
    outer.sort(key=lambda n: (min((angle[m] for m in adj.get(n, ()) if m in angle),
                                  default=9.0), n))
    for i, n in enumerate(outer):
        a = 2 * math.pi * i / len(outer) - math.pi
        pos[n] = {"x": round(r_in + r_out * math.cos(a), 1),
                  "y": round(r_in + r_out * math.sin(a), 1)}
    return _shift(pos)


def hub_and_spoke(topo: NetworkTopology) -> Pos:
    """The best connected device in the center; branches keep their direction."""
    return radial(topo)


def manual(topo: NetworkTopology) -> Pos:
    """The positions the devices already have; the others are placed next to neighbors."""
    pos = {n.id: dict(n.position) for n in topo.nodes.values() if n.position}
    pos.update(place_new(topo, [n for n in topo.nodes if n not in pos], pos))
    return pos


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
    turn: dict[str, float] = {}
    r = 0.0
    for lv, names in sorted(rings.items()):
        # next to the parent's direction, so branches do not cross
        names.sort(key=lambda n: (min((turn[m] for m in adj[n] if level[m] < lv and m in turn),
                                      default=0.0), _key(topo, n)))
        for i, n in enumerate(names):
            turn[n] = i / len(names)
        r = max(r + DY * 1.3, len(names) * DX / (2 * math.pi)) if lv else 0.0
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
          "ring": ring, "grid": grid, "dual-core": dual_core,
          "hub-and-spoke": hub_and_spoke, "mesh": mesh, "manual": manual}
#: names that repeat another layout or need saved positions: only computed when asked for
_ON_DEMAND = ("core-distribution-access", "hub-and-spoke", "manual", "dual-core", "mesh")


def compute(topo: NetworkTopology, layout: str = "automatic", *,
            positions: Mapping[str, Mapping[str, float]] | None = None,
            all_layouts: bool = True) -> str:
    """Compute ``layout`` (and, for the HTML viewer, the others); returns its name."""
    if layout not in LAYOUTS:
        raise ValueError(f"unknown layout {layout!r}; use one of {', '.join(LAYOUTS)}")
    chosen = choose(topo) if layout == "automatic" else layout
    names = [chosen] if not all_layouts else [x for x in _FUNCS if x not in _ON_DEMAND]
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


# --------------------------------------------------------------------------- #
# Incremental layout (0.3.3)
# --------------------------------------------------------------------------- #
class _Occupied:
    """Which grid cells are taken, to place devices without overlaps in O(1)."""

    W, H = 170.0, 90.0  # device box plus a margin

    def __init__(self, pos: Iterable[Mapping[str, float]]) -> None:
        self.cells: dict[tuple[int, int], list[tuple[float, float]]] = {}
        for p in pos:
            self.add(p["x"], p["y"])

    def add(self, x: float, y: float) -> None:
        self.cells.setdefault((int(x // self.W), int(y // self.H)), []).append((x, y))

    def free(self, x: float, y: float) -> bool:
        cx, cy = int(x // self.W), int(y // self.H)
        return not any(abs(px - x) < self.W and abs(py - y) < self.H
                       for i in (cx - 1, cx, cx + 1) for j in (cy - 1, cy, cy + 1)
                       for px, py in self.cells.get((i, j), ()))

    def nearest(self, x: float, y: float) -> tuple[float, float]:
        """The closest free place around (x, y), below and beside before above."""
        if self.free(x, y):
            return x, y
        for ring_ in range(1, 400):
            spots = [(dx, dy) for dx in range(-ring_, ring_ + 1) for dy in
                     range(-ring_, ring_ + 1) if max(abs(dx), abs(dy)) == ring_]
            spots.sort(key=lambda s: (s[0] ** 2 * 1.2 + s[1] ** 2, s[1] < 0, abs(s[0]), s[0]))
            for dx, dy in spots:
                nx, ny = x + dx * (self.W + 10), y + dy * (self.H + 10)
                if self.free(nx, ny):
                    return nx, ny
        return x, y + 400 * self.H  # pragma: no cover - thousands of overlapping devices


def place_new(topo: NetworkTopology, ids: Collection[str],
              positions: Mapping[str, Mapping[str, float]]) -> Pos:
    """Positions for new devices only: near their neighbors, on free space."""
    todo = [n for n in ids if n in topo.nodes]
    known: Pos = {k: dict(v) for k, v in positions.items() if k in topo.nodes and k not in
                  set(todo)}
    if not todo:
        return {}
    if not known:
        fresh = _FUNCS[choose(topo)](topo)
        return {n: fresh[n] for n in todo}
    adj = adjacency(topo, infrastructure_only=False)
    tier = visual_tiers(topo, adj)
    taken = _Occupied(known.values())
    base_y = max(p["y"] for p in known.values()) + DY
    base_x = min(p["x"] for p in known.values())
    out: Pos = {}
    pending = sorted(todo, key=lambda n: (tier[n], _key(topo, n)))
    while pending:
        ready = [n for n in pending if any(m in known for m in adj.get(n, ()))] or pending[:1]
        for n in ready:
            near = [known[m] for m in sorted(adj.get(n, ())) if m in known]
            ups = [m for m in sorted(adj.get(n, ())) if m in known]
            if near:
                x = sum(p["x"] for p in near) / len(near)
                step = min(max(tier[n] - min(tier[m] for m in ups), -1), 1)
                y = (max if step > 0 else min)(p["y"] for p in near) + step * DY
            else:
                x, y = base_x, base_y
            x, y = taken.nearest(round(x, 1), round(y, 1))
            taken.add(x, y)
            known[n] = out[n] = {"x": round(x, 1), "y": round(y, 1)}
        gone = set(ready)
        pending = [n for n in pending if n not in gone]
    return out


def relayout(topo: NetworkTopology, layout: str = "automatic", *,
             only: Collection[str] | None = None, locked: Collection[str] = ()
             ) -> tuple[Pos, str]:
    """New positions for ``only`` (default: all) except ``locked``; returns (moved, layout).

    Locked devices and devices outside ``only`` keep their place, and nothing is put on
    top of them.
    """
    from .filters import subset

    if layout not in LAYOUTS:
        raise ValueError(f"unknown layout {layout!r}; use one of {', '.join(LAYOUTS)}")
    ids = set(topo.nodes) if only is None else {i for i in only if i in topo.nodes}
    move = ids - set(locked)
    part = subset(topo, ids)
    if not move or not part.nodes:
        return {}, layout if layout != "automatic" else topo.layout
    chosen = choose(part) if layout == "automatic" else layout
    fresh = _FUNCS[chosen](part)
    fixed = {n: node.position for n, node in topo.nodes.items()
             if n not in move and node.position}
    anchor = [n for n in ids if n in fixed and n in fresh]
    if anchor:  # keep the drawing around the locked devices
        ox = sum(fixed[n]["x"] - fresh[n]["x"] for n in anchor) / len(anchor)
        oy = sum(fixed[n]["y"] - fresh[n]["y"] for n in anchor) / len(anchor)
    elif len(ids) < len(topo.nodes):  # keep the selection where it was
        old = [p for p in (topo.nodes[n].position for n in move) if p]
        ox = (min(p["x"] for p in old) if old else 0) - min(p["x"] for p in fresh.values())
        oy = (min(p["y"] for p in old) if old else 0) - min(p["y"] for p in fresh.values())
    else:
        ox = oy = 0.0
    taken = _Occupied(p for n, p in fixed.items() if n in ids or len(ids) < len(topo.nodes))
    out: Pos = {}
    for n in sorted(move, key=lambda n: (fresh[n]["y"], fresh[n]["x"], n)):
        x, y = taken.nearest(fresh[n]["x"] + ox, fresh[n]["y"] + oy)
        taken.add(x, y)
        out[n] = {"x": round(x, 1), "y": round(y, 1)}
    return out, chosen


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


__all__ = ["LAYOUTS", "choose", "compute", "load_positions", "place_new", "relayout",
           "save_positions", "twins", "visual_tiers"]

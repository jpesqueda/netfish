"""Static SVG export (0.3.2) of the chosen layout. Text is escaped."""

from __future__ import annotations

from pathlib import Path
from xml.sax.saxutils import escape as _escape
from xml.sax.saxutils import quoteattr

from ..models import NetworkTopology
from .common import (
    DiagramOptions,
    clean_text,
    edges,
    group_of,
    link_color,
    link_dashed,
    link_label,
    node_label,
    node_visual,
    parallel_index,
    visible_nodes,
)

W, H = 150.0, 62.0


def escape(value: object) -> str:
    return _escape(clean_text(value))


def _shape(kind: str, x: float, y: float) -> str:
    """The open tag of the outline (fill and stroke are added by the caller)."""
    if kind in ("ellipse", "cloud"):
        return (f'<ellipse cx="{x + W / 2}" cy="{y + H / 2}" rx="{W / 2}" ry="{H / 2}"'
                + (' data-shape="cloud"' if kind == "cloud" else ""))
    if kind in ("hexagon", "diamond"):
        rel = ((0.12, 0), (0.88, 0), (1, 0.5), (0.88, 1), (0.12, 1), (0, 0.5)) \
            if kind == "hexagon" else ((0.5, 0), (1, 0.5), (0.5, 1), (0, 0.5))
        pts = " ".join(f"{x + W * a:.1f},{y + H * b:.1f}" for a, b in rel)
        return f'<polygon points="{pts}"'
    return (f'<rect x="{x}" y="{y}" width="{W}" height="{H}" '
            f'rx="{0 if kind == "rect" else 8}"')


def render(topo: NetworkTopology, opts: DiagramOptions) -> str:
    links = edges(topo, opts)
    nodes = visible_nodes(topo, links, opts)
    pos = {n.id: (n.position or {"x": 0, "y": 0}) for n in nodes}
    if not pos:
        return ('<svg xmlns="http://www.w3.org/2000/svg" width="200" height="40">'
                '<text x="10" y="25">empty topology</text></svg>\n')
    maxx = max(p["x"] for p in pos.values()) + W + 80
    maxy = max(p["y"] for p in pos.values()) + H + 100
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{maxx:.0f}" height="{maxy:.0f}" '
           f'viewBox="-40 -60 {maxx:.0f} {maxy:.0f}" font-family="Segoe UI, Arial, sans-serif" '
           'font-size="11">',
           f'<title>{escape(opts.title)}</title>',
           f'<text x="0" y="-35" font-size="16" font-weight="bold">{escape(opts.title)}</text>']
    groups: dict[str, list[str]] = {}
    for n in nodes:
        g = group_of(n, opts.group_by)
        if g:
            groups.setdefault(g, []).append(n.id)
    for name, members in sorted(groups.items()):
        x0, y0 = min(pos[m]["x"] for m in members) - 20, min(pos[m]["y"] for m in members) - 34
        x1 = max(pos[m]["x"] for m in members) + W + 20
        y1 = max(pos[m]["y"] for m in members) + H + 20
        out.append(f'<g class="group"><rect x="{x0:.1f}" y="{y0:.1f}" width="{x1 - x0:.1f}" '
                   f'height="{y1 - y0:.1f}" rx="10" fill="#8c959f" fill-opacity="0.07" '
                   'stroke="#8c959f" stroke-dasharray="6 4"/>'
                   f'<text x="{x0 + 10:.1f}" y="{y0 + 16:.1f}" font-weight="bold" '
                   f'fill="#57606a">{escape(name)}</text></g>')
    par = parallel_index(links)
    for lk in links:
        a, b = pos.get(lk.a.device), pos.get(lk.b.device)
        if a is None or b is None:
            continue
        x1, y1 = a["x"] + W / 2, a["y"] + H / 2
        x2, y2 = b["x"] + W / 2, b["y"] + H / 2
        i, cnt = par.get(lk.id, (0, 1))
        off = (i - (cnt - 1) / 2) * 18
        if abs(y2 - y1) < 1 and abs(x2 - x1) > W * 1.6:  # same row: arc over the nodes between
            off += min(70.0, abs(x2 - x1) / 8) * (-1 if x2 > x1 else 1)
        mx, my = (x1 + x2) / 2, (y1 + y2) / 2
        dx, dy = x2 - x1, y2 - y1
        ln = (dx * dx + dy * dy) ** 0.5 or 1
        cx, cy = mx - dy / ln * off * 2, my + dx / ln * off * 2
        dash = ' stroke-dasharray="6 4"' if link_dashed(lk) else ""
        width = 3.5 if lk.kind == "port-channel" else 1.8
        out.append(f'<path d="M{x1:.1f},{y1:.1f} Q{cx:.1f},{cy:.1f} {x2:.1f},{y2:.1f}" '
                   f'fill="none" stroke="{link_color(lk)}" stroke-width="{width}"{dash}>'
                   f'<title>{escape(lk.id)} ({lk.status.value}'
                   f'{", " + lk.validation if lk.validation else ""})</title></path>')
        la, lb, mid = link_label(lk, opts)
        for text, t in ((la, 0.2), (lb, 0.8), (mid, 0.5)):
            if text:
                px = (1 - t) ** 2 * x1 + 2 * (1 - t) * t * cx + t * t * x2
                py = (1 - t) ** 2 * y1 + 2 * (1 - t) * t * cy + t * t * y2
                out.append(f'<text x="{px:.1f}" y="{py:.1f}" text-anchor="middle" '
                           f'font-size="9" fill="#24292f" stroke="#fff" stroke-width="3" '
                           f'paint-order="stroke">{escape(text)}</text>')
    for n in nodes:
        p = pos[n.id]
        fill, line, shape = node_visual(n)
        dash = "" if n.verified else ' stroke-dasharray="4 3"'
        if n.manual:
            dash = ' stroke-dasharray="1.5 3"'
        out.append(f'<g id={quoteattr("node-" + n.id)}>{_shape(shape, p["x"], p["y"])} '
                   f'fill="{fill}" stroke="{line}" stroke-width="1.5"{dash}/>')
        for j, text in enumerate(node_label(n, opts)):
            weight = ' font-weight="bold"' if j == 0 else ""
            out.append(f'<text x="{p["x"] + W / 2}" y="{p["y"] + 18 + j * 14}" '
                       f'text-anchor="middle"{weight}>{escape(text[:28])}</text>')
        out.append(f"<title>{escape(n.id)} - {escape(n.role)}</title></g>")
    out.append("</svg>")
    return "\n".join(out) + "\n"


def export(topo: NetworkTopology, path: Path, opts: DiagramOptions) -> Path:
    path.write_text(render(topo, opts), encoding="utf-8")
    return path

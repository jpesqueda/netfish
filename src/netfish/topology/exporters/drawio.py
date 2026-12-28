"""Editable Draw.io / diagrams.net export (0.3.2).

The file is a plain ``mxfile`` (uncompressed XML) with one page per view
(Overview, Physical, Logical, Core & Distribution, Access, per site, L3
adjacencies, Redundancy). Every device is an individual shape wrapped in an
``<object>`` that carries its data (hostname, model, role, ...; Edit Data in
draw.io), every link is a connector whose ``source``/``target`` are the device
shapes (so it follows them when moved), interface names are separate editable
labels at each end, physical and logical links live on separate layers, and
``--group-by`` adds collapsible containers. Labels use ``html=0`` so device text
is never interpreted as HTML.
"""

from __future__ import annotations

from pathlib import Path
from xml.sax.saxutils import quoteattr

from ..models import DeviceNode, NetworkTopology, TopologyLink
from .common import (
    NODE_H,
    NODE_W,
    DiagramOptions,
    Page,
    clean_text,
    group_of,
    link_color,
    link_dashed,
    link_label,
    link_properties,
    node_label,
    node_properties,
    node_visual,
    page_content,
    page_plan,
    parallel_index,
    safe_attr_name,
)

_SHAPE_STYLE = {"ellipse": "ellipse;", "hexagon": "shape=hexagon;perimeter=hexagonPerimeter2;"
                "size=0.12;", "cloud": "ellipse;shape=cloud;", "rect": "rounded=0;",
                "diamond": "rhombus;",
                "rounded": "rounded=1;arcSize=12;"}
_RESERVED = {"id", "label", "placeholders", "tooltip", "link"}


def q(value: object) -> str:
    return quoteattr(clean_text(value))


def _data_attrs(props: dict[str, object]) -> str:
    out = []
    for key, value in props.items():
        if value in (None, ""):
            continue
        name = safe_attr_name(key)
        if name in _RESERVED:
            name = f"nf_{name}"
        out.append(f"{name}={q(value)}")
    return " ".join(out)


def _node_style(node: DeviceNode) -> str:
    fill, line, kind = node_visual(node)
    shape = _SHAPE_STYLE[kind]
    dashed = "dashed=1;" if not node.verified else ""
    if node.manual:
        dashed = "dashed=1;dashPattern=1 3;"
    return (f"{shape}whiteSpace=wrap;html=0;fillColor={fill};strokeColor={line};"
            f"strokeWidth=1.5;fontSize=11;{dashed}")


def _edge_style(lk: TopologyLink) -> str:
    width = 3 if lk.kind == "port-channel" else 1.5
    dashed = "dashed=1;" if link_dashed(lk) else ""
    return (f"endArrow=none;startArrow=none;html=0;rounded=0;edgeStyle=none;"
            f"strokeColor={link_color(lk)};strokeWidth={width};{dashed}fontSize=9;")


def _page(topo: NetworkTopology, page: Page, opts: DiagramOptions, index: int) -> str:
    nodes, links = page_content(topo, page, opts)
    pos = {n.id: (n.position or {"x": 0.0, "y": 0.0}) for n in nodes}
    out = [f'  <diagram id="page-{index}" name={q(page.name)}>',
           '    <mxGraphModel grid="1" gridSize="10" guides="1" tooltips="1" connect="1" '
           'arrows="0" fold="1" page="0" pageScale="1" math="0" shadow="0">',
           "      <root>",
           '        <mxCell id="0"/>',
           '        <mxCell id="layer-physical" value="Physical" parent="0"/>',
           '        <mxCell id="layer-logical" value="Logical" parent="0"/>']
    # optional group containers (collapsible, children use relative coordinates)
    parent_of: dict[str, tuple[str, float, float]] = {}
    groups: dict[str, list[DeviceNode]] = {}
    for n in nodes:
        g = group_of(n, opts.group_by)
        if g:
            groups.setdefault(g, []).append(n)
    for gi, (name, members) in enumerate(sorted(groups.items())):
        gx = min(pos[m.id]["x"] for m in members) - 20
        gy = min(pos[m.id]["y"] for m in members) - 40
        gw = max(pos[m.id]["x"] for m in members) + NODE_W + 20 - gx
        gh = max(pos[m.id]["y"] for m in members) + NODE_H + 20 - gy
        gid = f"group-{gi}"
        out.append(f'        <object id="{gid}" label={q(f"{opts.group_by}: {name}")} '
                   f'netfish_kind="group" group_by={q(opts.group_by)} group={q(name)}>'
                   f'<mxCell style="swimlane;container=1;collapsible=1;html=0;startSize=24;'
                   f'fillColor=none;dashed=1;strokeColor=#8c959f;fontStyle=1;" vertex="1" '
                   f'parent="layer-physical"><mxGeometry x="{gx:.1f}" y="{gy:.1f}" '
                   f'width="{gw:.1f}" height="{gh:.1f}" as="geometry"/></mxCell></object>')
        for m in members:
            parent_of[m.id] = (gid, gx, gy)
    for n in nodes:
        p = pos[n.id]
        parent, ox, oy = parent_of.get(n.id, ("layer-physical", 0.0, 0.0))
        props = dict(node_properties(n))
        label = "\n".join(node_label(n, opts))
        out.append(f'        <object id={q("n:" + n.id)} label={q(label)} '
                   f'netfish_kind="device" netfish_id={q(n.id)} {_data_attrs(props)}>'
                   f'<mxCell style={q(_node_style(n))} vertex="1" parent={q(parent)}>'
                   f'<mxGeometry x="{p["x"] - ox:.1f}" y="{p["y"] - oy:.1f}" '
                   f'width="{NODE_W:.0f}" height="{NODE_H:.0f}" as="geometry"/></mxCell></object>')
    par = parallel_index(links)
    for lk in links:
        if lk.a.device not in pos or lk.b.device not in pos:
            continue
        eid = "e:" + lk.id
        layer = "layer-physical" if lk.layer == "physical" else "layer-logical"
        la, lb, mid = link_label(lk, opts)
        points = ""
        i, cnt = par.get(lk.id, (0, 1))
        if cnt > 1:
            a, b = pos[lk.a.device], pos[lk.b.device]
            x1, y1 = a["x"] + NODE_W / 2, a["y"] + NODE_H / 2
            x2, y2 = b["x"] + NODE_W / 2, b["y"] + NODE_H / 2
            dx, dy = x2 - x1, y2 - y1
            ln = (dx * dx + dy * dy) ** 0.5 or 1.0
            off = (i - (cnt - 1) / 2) * 24
            px, py = (x1 + x2) / 2 - dy / ln * off, (y1 + y2) / 2 + dx / ln * off
            points = f'<Array as="points"><mxPoint x="{px:.1f}" y="{py:.1f}"/></Array>'
        out.append(f'        <object id={q(eid)} label={q(mid)} netfish_kind="link" '
                   f'{_data_attrs(dict(link_properties(lk)))}>'
                   f'<mxCell style={q(_edge_style(lk))} edge="1" parent="{layer}" '
                   f'source={q("n:" + lk.a.device)} target={q("n:" + lk.b.device)}>'
                   f'<mxGeometry relative="1" as="geometry">{points}</mxGeometry>'
                   "</mxCell></object>")
        for suffix, text, x in (("a", la, -0.7), ("b", lb, 0.7)):
            if text:
                out.append(f'        <mxCell id={q(f"{eid}:{suffix}")} value={q(text)} '
                           'style="edgeLabel;html=0;fontSize=9;labelBackgroundColor=#ffffff;'
                           f'align=center;" vertex="1" connectable="0" parent={q(eid)}>'
                           f'<mxGeometry x="{x}" relative="1" as="geometry">'
                           '<mxPoint as="offset"/></mxGeometry></mxCell>')
    out += ["      </root>", "    </mxGraphModel>", "  </diagram>"]
    return "\n".join(out)


def render(topo: NetworkTopology, opts: DiagramOptions) -> str:
    pages = page_plan(topo, opts)
    body = "\n".join(_page(topo, pg, opts, i) for i, pg in enumerate(pages))
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<mxfile host="netfish" agent="netfish" type="device" '
            f'version="24.0.0" pages="{len(pages)}">\n'
            f"{body}\n</mxfile>\n")


def export(topo: NetworkTopology, path: Path, opts: DiagramOptions) -> Path:
    path.write_text(render(topo, opts), encoding="utf-8")
    return path


__all__ = ["export", "render"]

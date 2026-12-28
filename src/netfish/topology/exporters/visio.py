"""Editable Microsoft Visio (.vsdx) export (0.3.2) - pure standard library.

The package is written by hand (Open Packaging Conventions + the Visio 2013
``VisioDocument`` schema), so no Visio, COM automation or third-party library is
needed and nothing is rendered to an image:

* every device is an individual 2D shape (generic geometry original to netfish:
  rounded rectangle, ellipse for routers, hexagon for firewalls) with editable
  text and **Shape Data** (hostname, management IP, model, OS, serial, role, ...);
* every link is a 1D connector whose ends are **glued** to connection points of
  the two device shapes (``PAR(PNT(Sheet.N!Connections.Xk, ...))`` formulas plus
  ``<Connects>`` records), so the connector follows a device when it is moved;
  parallel links use separate connection points so they do not overlap;
* connector text holds the interface names (editable) and Shape Data the link
  details; dashed lines mean inferred/unverified discovery, colour the state;
* ``--group-by`` adds Visio groups; one page per view (Overview, Physical,
  Logical, Core & Distribution, Access, per site, L3 adjacencies, Redundancy).

:func:`validate_vsdx` checks the package structurally (parts, relationships,
content types, unique shape IDs, every connector glued at both ends to an
existing shape, no embedded images). Opening the file in Microsoft Visio is the
only full visual validation; netfish's own tests cannot do that (see the docs).
"""

from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape, quoteattr

from ..models import DeviceNode, NetworkTopology, TopologyLink, now_iso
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
    safe_attr_name,
)

NS = "http://schemas.microsoft.com/office/visio/2012/main"
NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_PKG = "http://schemas.openxmlformats.org/package/2006/relationships"
NS_CT = "http://schemas.openxmlformats.org/package/2006/content-types"
REL_DOC = "http://schemas.microsoft.com/visio/2010/relationships/document"
REL_PAGES = "http://schemas.microsoft.com/visio/2010/relationships/pages"
REL_PAGE = "http://schemas.microsoft.com/visio/2010/relationships/page"
REL_WINDOWS = "http://schemas.microsoft.com/visio/2010/relationships/windows"
REL_CORE = "http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties"
REL_APP = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties"
CT_DOC = "application/vnd.ms-visio.drawing.main+xml"
CT_PAGES = "application/vnd.ms-visio.pages+xml"
CT_PAGE = "application/vnd.ms-visio.page+xml"
CT_WINDOWS = "application/vnd.ms-visio.windows+xml"

SCALE = 100.0  # layout pixels per inch
MARGIN = 0.75  # inches
W_IN, H_IN = NODE_W / SCALE, NODE_H / SCALE


def _num(v: float) -> str:
    return f"{v:.6g}" if abs(v) >= 1e-9 else "0"


def a(value: object) -> str:
    return quoteattr(clean_text(value, 1000))


def cell(name: str, value: object, formula: str | None = None, unit: str | None = None) -> str:
    v = _num(value) if isinstance(value, float) else str(value)
    out = f'<Cell N="{name}" V={quoteattr(v)}'
    if unit:
        out += f' U="{unit}"'
    if formula:
        out += f" F={quoteattr(formula)}"
    return out + "/>"


def _hex(color: str) -> str:
    return color.upper()


# --------------------------------------------------------------------------- #
@dataclass
class _NodeShape:
    node: DeviceNode
    sid: int
    cx: float  # page coordinates (inches), centre
    cy: float
    parent_x: float = 0.0  # origin of the parent group, page coordinates
    parent_y: float = 0.0
    points: list[tuple[float, float]] = field(default_factory=list)  # local x, y

    def point(self, other_cx: float, other_cy: float, slot: int, slots: int) -> int:
        """Add a connection point on the side facing the other shape; return its row."""
        dx, dy = other_cx - self.cx, other_cy - self.cy
        t = (slot + 1) / (slots + 1)
        if abs(dy) * W_IN >= abs(dx) * H_IN:  # top or bottom side
            x, y = W_IN * t, H_IN if dy > 0 else 0.0
        else:
            x, y = W_IN if dx > 0 else 0.0, H_IN * t
        self.points.append((x, y))
        return len(self.points) - 1

    def page_point(self, row: int) -> tuple[float, float]:
        x, y = self.points[row]
        return self.cx - W_IN / 2 + x, self.cy - H_IN / 2 + y


def _geometry(kind: str) -> str:
    head = ('<Section N="Geometry" IX="0">' + cell("NoFill", 0) + cell("NoLine", 0)
            + cell("NoShow", 0) + cell("NoSnap", 0) + cell("NoQuickDrag", 0))
    if kind in ("ellipse", "cloud"):
        return (head + '<Row T="Ellipse" IX="1">'
                + cell("X", W_IN / 2, "Width*0.5") + cell("Y", H_IN / 2, "Height*0.5")
                + cell("A", W_IN, "Width*1") + cell("B", H_IN / 2, "Height*0.5")
                + cell("C", W_IN / 2, "Width*0.5") + cell("D", H_IN, "Height*1")
                + "</Row></Section>")
    if kind == "diamond":
        pts = [(0.5, 0), (1, 0.5), (0.5, 1), (0, 0.5), (0.5, 0)]
    elif kind == "hexagon":
        pts = [(0.12, 0), (0.88, 0), (1, 0.5), (0.88, 1), (0.12, 1), (0, 0.5), (0.12, 0)]
    else:
        pts = [(0, 0), (1, 0), (1, 1), (0, 1), (0, 0)]
    rows = []
    for i, (x, y) in enumerate(pts):
        t = "RelMoveTo" if i == 0 else "RelLineTo"
        rows.append(f'<Row T="{t}" IX="{i + 1}">' + cell("X", float(x)) + cell("Y", float(y))
                    + "</Row>")
    return head + "".join(rows) + "</Section>"


def _shape_data(props: dict[str, Any]) -> str:
    rows = []
    seen: set[str] = set()
    for i, (label, value) in enumerate(props.items()):
        if value in (None, ""):
            continue
        name = safe_attr_name(label).title().replace("_", "")
        if not re.match(r"^[A-Za-z][A-Za-z0-9]*$", name) or name in seen:
            name = f"Prop{i}"
        seen.add(name)
        rows.append(f'<Row N="{name}">' + f'<Cell N="Value" V={a(value)} U="STR"/>'
                    + f'<Cell N="Label" V={a(label)}/>' + cell("Prompt", "")
                    + cell("Type", 0) + cell("Format", "") + cell("SortKey", f"{i:03d}")
                    + cell("Invisible", 0) + cell("Verify", 0) + cell("DataLinked", 0)
                    + cell("LangID", "en-US") + cell("Calendar", 0) + "</Row>")
    return f'<Section N="Property">{"".join(rows)}</Section>' if rows else ""


def _char(size_pt: float, bold: bool = False, color: str = "#24292F") -> str:
    return ('<Section N="Character"><Row IX="0">' + cell("Color", color)
            + cell("Style", 1 if bold else 0) + cell("Size", size_pt / 72, unit="PT")
            + "</Row></Section>")


def _node_xml(ns: _NodeShape, opts: DiagramOptions) -> str:
    n = ns.node
    fill, line, kind = node_visual(n)
    pattern = 3 if n.manual else 1 if n.verified else 2  # dotted: documented by the user
    px, py = ns.cx - ns.parent_x, ns.cy - ns.parent_y
    conn = ""
    if ns.points:
        rows = []
        for i, (x, y) in enumerate(ns.points):
            rows.append(f'<Row T="Connection" IX="{i}">'
                        + cell("X", x, f"Width*{_num(x / W_IN)}")
                        + cell("Y", y, f"Height*{_num(y / H_IN)}")
                        + cell("DirX", 0) + cell("DirY", 0) + cell("Type", 0)
                        + cell("AutoGen", 0) + "</Row>")
        conn = f'<Section N="Connection">{"".join(rows)}</Section>'
    text = "\n".join(clean_text(x, 80) for x in node_label(n, opts))
    return (f'<Shape ID="{ns.sid}" NameU={a("Device." + n.id)} Name={a(n.hostname or n.id)} '
            'Type="Shape" LineStyle="0" FillStyle="0" TextStyle="0">'
            + cell("PinX", px) + cell("PinY", py) + cell("Width", W_IN) + cell("Height", H_IN)
            + cell("LocPinX", W_IN / 2, "Width*0.5") + cell("LocPinY", H_IN / 2, "Height*0.5")
            + cell("Angle", 0) + cell("FlipX", 0) + cell("FlipY", 0)
            + cell("LineWeight", 1.5 / 72, unit="PT") + cell("LineColor", _hex(line))
            + cell("LinePattern", pattern) + cell("FillForegnd", _hex(fill))
            + cell("FillPattern", 1)
            + cell("Rounding", 0.08 if kind == "rounded" else 0.0)
            + cell("VerticalAlign", 1) + cell("ObjType", 1)
            + _char(8.0) + _shape_data({"Netfish ID": n.id, **node_properties(n)}) + conn
            + _geometry(kind)
            + f"<Text>{escape(text)}</Text></Shape>")


def _connector_xml(sid: int, lk: TopologyLink, opts: DiagramOptions, a_shape: _NodeShape,
                   a_row: int, b_shape: _NodeShape, b_row: int) -> str:
    bx, by = a_shape.page_point(a_row)
    ex, ey = b_shape.page_point(b_row)
    la, lb, mid = link_label(lk, opts)
    text = " - ".join(x for x in (la, mid, lb) if x)
    weight = (3.0 if lk.kind == "port-channel" else 1.5) / 72

    def glue(shape: _NodeShape, row: int) -> str:
        ref = f"Sheet.{shape.sid}!Connections"
        return f"PAR(PNT({ref}.X{row + 1},{ref}.Y{row + 1}))"

    return (f'<Shape ID="{sid}" NameU={a("Link." + lk.id)} Name={a("Link " + lk.id)} '
            'Type="Shape" LineStyle="0" FillStyle="0" TextStyle="0">'
            + cell("PinX", (bx + ex) / 2, "GUARD((BeginX+EndX)/2)")
            + cell("PinY", (by + ey) / 2, "GUARD((BeginY+EndY)/2)")
            + cell("Width", ex - bx, "GUARD(EndX-BeginX)")
            + cell("Height", ey - by, "GUARD(EndY-BeginY)")
            + cell("LocPinX", (ex - bx) / 2, "GUARD(Width*0.5)")
            + cell("LocPinY", (ey - by) / 2, "GUARD(Height*0.5)")
            + cell("BeginX", bx, glue(a_shape, a_row))
            + cell("BeginY", by, glue(a_shape, a_row))
            + cell("EndX", ex, glue(b_shape, b_row))
            + cell("EndY", ey, glue(b_shape, b_row))
            + cell("ObjType", 2) + cell("ShapeRouteStyle", 2) + cell("ConLineRouteExt", 1)
            + cell("LineWeight", weight, unit="PT") + cell("LineColor", _hex(link_color(lk)))
            + cell("LinePattern", 2 if link_dashed(lk) else 1)
            + cell("BeginArrow", 0) + cell("EndArrow", 0) + cell("FillPattern", 0)
            + cell("TxtPinX", (ex - bx) / 2, "Width*0.5")
            + cell("TxtPinY", (ey - by) / 2, "Height*0.5")
            + cell("TxtWidth", 1.6) + cell("TxtHeight", 0.25)
            + cell("TxtLocPinX", 0.8, "TxtWidth*0.5") + cell("TxtLocPinY", 0.125, "TxtHeight*0.5")
            + cell("TxtAngle", 0) + _char(7.0, color="#24292F")
            + _shape_data(dict(link_properties(lk)))
            + '<Section N="Geometry" IX="0">' + cell("NoFill", 1) + cell("NoLine", 0)
            + cell("NoShow", 0) + cell("NoSnap", 0) + cell("NoQuickDrag", 0)
            + '<Row T="MoveTo" IX="1">' + cell("X", 0.0) + cell("Y", 0.0) + "</Row>"
            + '<Row T="LineTo" IX="2">' + cell("X", ex - bx, "Width") + cell("Y", ey - by, "Height")
            + "</Row></Section>"
            + f"<Text>{escape(clean_text(text, 200))}</Text></Shape>")


@dataclass
class _PageOut:
    name: str
    xml: str
    width: float
    height: float
    shapes: int
    connectors: int


def _render_page(topo: NetworkTopology, page: Page, opts: DiagramOptions) -> _PageOut:
    nodes, links = page_content(topo, page, opts)
    pos = {n.id: (n.position or {"x": 0.0, "y": 0.0}) for n in nodes}
    maxy = max((p["y"] for p in pos.values()), default=0.0) + NODE_H
    maxx = max((p["x"] for p in pos.values()), default=0.0) + NODE_W
    width, height = maxx / SCALE + 2 * MARGIN, maxy / SCALE + 2 * MARGIN + 0.4
    sid = 0
    shapes: dict[str, _NodeShape] = {}
    for n in nodes:
        p = pos[n.id]
        sid += 1
        shapes[n.id] = _NodeShape(n, sid, MARGIN + (p["x"] + NODE_W / 2) / SCALE,
                                  MARGIN + (maxy - p["y"] - NODE_H / 2) / SCALE)
    drawn = [lk for lk in links if lk.a.device in shapes and lk.b.device in shapes
             and lk.a.device != lk.b.device]
    # connection points: one per link end, spread over the side facing the peer
    slots: dict[tuple[str, str], list[str]] = {}
    for lk in drawn:
        slots.setdefault((lk.a.device, lk.b.device), []).append(lk.id)
        slots.setdefault((lk.b.device, lk.a.device), []).append(lk.id)
    rows: dict[tuple[str, str], int] = {}
    for (dev, peer), ids in slots.items():
        me, other = shapes[dev], shapes[peer]
        for i, lid in enumerate(ids):
            rows[(lid, dev)] = me.point(other.cx, other.cy, i, len(ids))
    # groups (optional)
    groups: dict[str, list[_NodeShape]] = {}
    for ns in shapes.values():
        g = group_of(ns.node, opts.group_by)
        if g:
            groups.setdefault(g, []).append(ns)
    body: list[str] = []
    grouped: set[str] = set()
    for gname, members in sorted(groups.items()):
        sid += 1
        x0 = min(m.cx for m in members) - W_IN / 2 - 0.2
        y0 = min(m.cy for m in members) - H_IN / 2 - 0.2
        x1 = max(m.cx for m in members) + W_IN / 2 + 0.2
        y1 = max(m.cy for m in members) + H_IN / 2 + 0.45
        gw, gh = x1 - x0, y1 - y0
        for m in members:
            m.parent_x, m.parent_y = x0, y0
            grouped.add(m.node.id)
        children = "".join(_node_xml(m, opts) for m in sorted(members, key=lambda m: m.sid))
        body.append(f'<Shape ID="{sid}" NameU={a("Group." + gname)} Name={a(gname)} '
                    'Type="Group" LineStyle="0" FillStyle="0" TextStyle="0">'
                    + cell("PinX", (x0 + x1) / 2) + cell("PinY", (y0 + y1) / 2)
                    + cell("Width", gw) + cell("Height", gh)
                    + cell("LocPinX", gw / 2, "Width*0.5") + cell("LocPinY", gh / 2, "Height*0.5")
                    + cell("LineColor", "#8C959F") + cell("LinePattern", 2)
                    + cell("LineWeight", 1 / 72, unit="PT") + cell("FillPattern", 0)
                    + cell("VerticalAlign", 0) + cell("SelectMode", 1) + cell("ObjType", 8)
                    + _char(9.0, bold=True)
                    + _shape_data({"Group by": opts.group_by, "Group": gname})
                    + '<Section N="Geometry" IX="0">' + cell("NoFill", 1) + cell("NoLine", 0)
                    + cell("NoShow", 0) + cell("NoSnap", 0) + cell("NoQuickDrag", 0)
                    + "".join(f'<Row T="{"RelMoveTo" if i == 0 else "RelLineTo"}" IX="{i + 1}">'
                              + cell("X", float(x)) + cell("Y", float(y)) + "</Row>"
                              for i, (x, y) in enumerate([(0, 0), (1, 0), (1, 1), (0, 1),
                                                          (0, 0)]))
                    + "</Section>"
                    + f"<Text>{escape(clean_text(f'{opts.group_by}: {gname}', 120))}</Text>"
                    + f"<Shapes>{children}</Shapes></Shape>")
    body += [_node_xml(ns, opts) for ns in shapes.values() if ns.node.id not in grouped]
    connects = []
    for lk in drawn:
        sid += 1
        sa, sb = shapes[lk.a.device], shapes[lk.b.device]
        ra, rb = rows[(lk.id, lk.a.device)], rows[(lk.id, lk.b.device)]
        body.append(_connector_xml(sid, lk, opts, sa, ra, sb, rb))
        connects.append(f'<Connect FromSheet="{sid}" FromCell="BeginX" FromPart="9" '
                        f'ToSheet="{sa.sid}" ToCell="Connections.X{ra + 1}" ToPart="{100 + ra}"/>')
        connects.append(f'<Connect FromSheet="{sid}" FromCell="EndX" FromPart="12" '
                        f'ToSheet="{sb.sid}" ToCell="Connections.X{rb + 1}" ToPart="{100 + rb}"/>')
    title = (f'<Shape ID="{sid + 1}" NameU="Title" Name="Title" Type="Shape" LineStyle="0" '
             'FillStyle="0" TextStyle="0">' + cell("PinX", width / 2) + cell("PinY", height - 0.3)
             + cell("Width", max(width - 1, 1.0)) + cell("Height", 0.4)
             + cell("LocPinX", max(width - 1, 1.0) / 2, "Width*0.5")
             + cell("LocPinY", 0.2, "Height*0.5") + cell("LinePattern", 0)
             + cell("FillPattern", 0) + _char(14.0, bold=True)
             + f"<Text>{escape(clean_text(f'{opts.title} - {page.name}', 200))}</Text></Shape>")
    xml = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
           f'<PageContents xmlns="{NS}" xmlns:r="{NS_R}" xml:space="preserve">'
           f'<Shapes>{"".join(body)}{title}</Shapes>'
           + (f'<Connects>{"".join(connects)}</Connects>' if connects else "")
           + "</PageContents>")
    return _PageOut(page.name, xml, width, height, len(shapes), len(drawn))


_STYLE0 = "".join([
    cell("EnableLineProps", 1), cell("EnableFillProps", 1), cell("EnableTextProps", 1),
    cell("HideForApply", 0), cell("LineWeight", 0.01041666666666667, unit="PT"),
    cell("LineColor", 0), cell("LinePattern", 1), cell("Rounding", 0.0),
    cell("EndArrowSize", 2), cell("BeginArrow", 0), cell("EndArrow", 0), cell("LineCap", 0),
    cell("BeginArrowSize", 2), cell("LineColorTrans", 0), cell("CompoundType", 0),
    cell("FillForegnd", 1), cell("FillBkgnd", 0), cell("FillPattern", 1),
    cell("ShdwForegnd", 0), cell("ShdwPattern", 0), cell("FillForegndTrans", 0),
    cell("FillBkgndTrans", 0), cell("ShdwForegndTrans", 0), cell("ShapeShdwType", 0),
    cell("ShapeShdwOffsetX", 0), cell("ShapeShdwOffsetY", 0), cell("ShapeShdwObliqueAngle", 0),
    cell("ShapeShdwScaleFactor", 1), cell("ShapeShdwBlur", 0), cell("ShapeShdwShow", 0),
    cell("LeftMargin", 0.05555555555555555, unit="PT"),
    cell("RightMargin", 0.05555555555555555, unit="PT"),
    cell("TopMargin", 0.05555555555555555, unit="PT"),
    cell("BottomMargin", 0.05555555555555555, unit="PT"),
    cell("VerticalAlign", 1), cell("TextBkgnd", 0), cell("DefaultTabStop", 0.5),
    cell("TextDirection", 0), cell("TextBkgndTrans", 0),
    cell("NoObjHandles", 0), cell("NonPrinting", 0), cell("NoCtlHandles", 0),
    cell("NoAlignBox", 0), cell("UpdateAlignBox", 0), cell("HideText", 0),
    cell("DynFeedback", 0), cell("GlueType", 0), cell("WalkPreference", 0),
    cell("BegTrigger", 0), cell("EndTrigger", 0), cell("ObjType", 0),
    cell("Comment", ""), cell("IsDropSource", 0), cell("NoLiveDynamics", 0),
    cell("LocalizeMerge", 0), cell("NoProofing", 0), cell("Calendar", 0), cell("LangID", "en-US"),
    cell("ShapeKeywords", ""), cell("DropOnPageScale", 1),
    '<Section N="Character"><Row IX="0">', cell("Font", "Calibri"), cell("Color", 0),
    cell("Style", 0), cell("Case", 0), cell("Pos", 0), cell("FontScale", 1),
    cell("Size", 0.1666666666666667, unit="PT"), cell("DblUnderline", 0),
    cell("Overline", 0), cell("Strikethru", 0), cell("DoubleStrikethrough", 0),
    cell("Letterspace", 0), cell("ColorTrans", 0), cell("AsianFont", 0),
    cell("ComplexScriptFont", 0), cell("ComplexScriptSize", -1), cell("LangID", "en-US"),
    "</Row></Section>",
    '<Section N="Paragraph"><Row IX="0">', cell("IndFirst", 0), cell("IndLeft", 0),
    cell("IndRight", 0), cell("SpLine", -1.2), cell("SpBefore", 0), cell("SpAfter", 0),
    cell("HorzAlign", 1), cell("Bullet", 0), cell("BulletStr", ""), cell("BulletFont", 0),
    cell("TextPosAfterBullet", 0), cell("BulletFontSize", -1), cell("Flags", 0),
    "</Row></Section>",
])


def _document_xml() -> str:
    return (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            f'<VisioDocument xmlns="{NS}" xmlns:r="{NS_R}" xml:space="preserve">'
            '<DocumentSettings TopPage="0" DefaultTextStyle="0" DefaultLineStyle="0" '
            'DefaultFillStyle="0" DefaultGuideStyle="0"><GlueSettings>9</GlueSettings>'
            "<SnapSettings>65847</SnapSettings><SnapExtensions>34</SnapExtensions>"
            "<DynamicGridEnabled>0</DynamicGridEnabled><ProtectStyles>0</ProtectStyles>"
            "<ProtectShapes>0</ProtectShapes><ProtectMasters>0</ProtectMasters>"
            "<ProtectBkgnds>0</ProtectBkgnds></DocumentSettings>"
            '<Colors><ColorEntry IX="0" RGB="#000000"/><ColorEntry IX="1" RGB="#FFFFFF"/>'
            "</Colors>"
            '<FaceNames><FaceName NameU="Calibri" UnicodeRanges="-536859905 -1073732485 9 0" '
            'CharSets="536871423 0" Panos="2 15 5 2 2 2 4 3 2 4" Flags="325"/></FaceNames>'
            '<StyleSheets><StyleSheet ID="0" NameU="No Style" Name="No Style">'
            f"{_STYLE0}</StyleSheet></StyleSheets></VisioDocument>")


def _pages_xml(pages: list[_PageOut]) -> str:
    items = []
    for i, p in enumerate(pages):
        items.append(f'<Page ID="{i}" NameU={a(p.name)} Name={a(p.name)} ViewScale="-1" '
                     f'ViewCenterX="{_num(p.width / 2)}" ViewCenterY="{_num(p.height / 2)}">'
                     '<PageSheet LineStyle="0" FillStyle="0" TextStyle="0">'
                     + cell("PageWidth", p.width) + cell("PageHeight", p.height)
                     + cell("ShdwOffsetX", 0.125) + cell("ShdwOffsetY", -0.125)
                     + cell("PageScale", 1, unit="IN_F") + cell("DrawingScale", 1, unit="IN_F")
                     + cell("DrawingSizeType", 3) + cell("DrawingScaleType", 0)
                     + cell("InhibitSnap", 0) + cell("PageLockReplace", 0, unit="BOOL")
                     + cell("PageLockDuplicate", 0, unit="BOOL") + cell("UIVisibility", 0)
                     + cell("ShdwType", 0) + cell("ShdwObliqueAngle", 0)
                     + cell("ShdwScaleFactor", 1) + cell("DrawingResizeType", 1)
                     + cell("PageShapeSplit", 1) + cell("PrintPageOrientation", 2)
                     + f'</PageSheet><Rel r:id="rId{i + 1}"/></Page>')
    return (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            f'<Pages xmlns="{NS}" xmlns:r="{NS_R}" xml:space="preserve">{"".join(items)}</Pages>')


def _rels(rels: list[tuple[str, str, str]]) -> str:
    body = "".join(f'<Relationship Id="{i}" Type="{t}" Target="{tg}"/>' for i, t, tg in rels)
    return (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            f'<Relationships xmlns="{NS_PKG}">{body}</Relationships>')


def render_bytes(topo: NetworkTopology, opts: DiagramOptions) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in _parts([_render_page(topo, pg, opts) for pg in page_plan(topo, opts)],
                                 opts.title).items():
            z.writestr(name, text)
    return buf.getvalue()


def template_parts() -> list[tuple[str, str]]:
    """The package with one page and ``@@NAME@@`` marks, filled in by the browser editor."""
    page = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            f'<PageContents xmlns="{NS}" xmlns:r="{NS_R}" xml:space="preserve">'
            "<Shapes>@@SHAPES@@</Shapes>@@CONNECTS@@</PageContents>")
    width, height = 7001.0, 8003.0  # numbers that appear nowhere else
    parts = _parts([_PageOut("@@TITLE@@", page, width, height, 0, 0)], "@@TITLE@@",
                   date="@@DATE@@")
    marks = {_num(width / 2): "@@CX@@", _num(height / 2): "@@CY@@", _num(width): "@@WIDTH@@",
             _num(height): "@@HEIGHT@@"}
    out = []
    for name, text in parts.items():
        for value, mark in marks.items():
            text = text.replace(f'"{value}"', f'"{mark}"')
        out.append((name, text))
    return out


def _parts(pages: list[_PageOut], title: str, date: str | None = None) -> dict[str, str]:
    """Every part of the package: name -> XML."""
    first = pages[0]
    overrides = [("/visio/document.xml", CT_DOC), ("/visio/pages/pages.xml", CT_PAGES),
                 ("/visio/windows.xml", CT_WINDOWS),
                 ("/docProps/core.xml",
                  "application/vnd.openxmlformats-package.core-properties+xml"),
                 ("/docProps/app.xml",
                  "application/vnd.openxmlformats-officedocument.extended-properties+xml")]
    overrides += [(f"/visio/pages/page{i + 1}.xml", CT_PAGE) for i in range(len(pages))]
    ctypes = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Types xmlns="{NS_CT}">'
              '<Default Extension="rels" '
              'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
              '<Default Extension="xml" ContentType="application/xml"/>'
              + "".join(f'<Override PartName="{p}" ContentType="{c}"/>' for p, c in overrides)
              + "</Types>")
    windows = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
               f'<Windows xmlns="{NS}" xmlns:r="{NS_R}" ClientWidth="1600" ClientHeight="900">'
               '<Window ID="0" WindowType="Drawing" WindowState="1073741824" WindowLeft="-8" '
               'WindowTop="-31" WindowWidth="1616" WindowHeight="939" ContainerType="Page" '
               f'Page="0" ViewScale="-1" ViewCenterX="{_num(first.width / 2)}" '
               f'ViewCenterY="{_num(first.height / 2)}"><ShowRulers>1</ShowRulers>'
               "<ShowGrid>1</ShowGrid><ShowPageBreaks>0</ShowPageBreaks><ShowGuides>1</ShowGuides>"
               "<ShowConnectionPoints>1</ShowConnectionPoints><GlueSettings>9</GlueSettings>"
               "<SnapSettings>65847</SnapSettings><SnapExtensions>34</SnapExtensions>"
               "<SnapAngles/><DynamicGridEnabled>0</DynamicGridEnabled>"
               "<TabSplitterPos>0.5</TabSplitterPos></Window></Windows>")
    core = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/'
            'metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/" '
            'xmlns:dcterms="http://purl.org/dc/terms/" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            f"<dc:title>{escape(clean_text(title, 200))}</dc:title>"
            "<dc:creator>netfish</dc:creator>"
            f'<dcterms:created xsi:type="dcterms:W3CDTF">{date or now_iso().replace("+00:00", "Z")}'
            "</dcterms:created></cp:coreProperties>")
    app = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
           '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/'
           'extended-properties"><Application>netfish</Application>'
           "<Template></Template></Properties>")
    parts = {
        "[Content_Types].xml": ctypes,
        "_rels/.rels": _rels([("rId1", REL_DOC, "visio/document.xml"),
                              ("rId2", REL_CORE, "docProps/core.xml"),
                              ("rId3", REL_APP, "docProps/app.xml")]),
        "docProps/core.xml": core, "docProps/app.xml": app,
        "visio/document.xml": _document_xml(),
        "visio/_rels/document.xml.rels": _rels([("rId1", REL_PAGES, "pages/pages.xml"),
                                                ("rId2", REL_WINDOWS, "windows.xml")]),
        "visio/windows.xml": windows, "visio/pages/pages.xml": _pages_xml(pages),
        "visio/pages/_rels/pages.xml.rels": _rels([(f"rId{i + 1}", REL_PAGE, f"page{i + 1}.xml")
                                                   for i in range(len(pages))])}
    parts |= {f"visio/pages/page{i + 1}.xml": p.xml for i, p in enumerate(pages)}
    return parts


def export(topo: NetworkTopology, path: Path, opts: DiagramOptions) -> Path:
    path.write_bytes(render_bytes(topo, opts))
    return path


# --------------------------------------------------------------------------- #
_SHEET_REF = re.compile(r"Sheet\.(\d+)!")


def validate_vsdx(path: str | Path) -> dict[str, Any]:
    """Structural check of a .vsdx written by netfish (or any simple VSDX).

    Returns ``{"ok", "errors", "warnings", "pages": {name: counts}}``. This
    proves the package is well-formed and that every connector is glued at
    both ends to an existing shape; it does not prove Visio renders it.
    """
    errors: list[str] = []
    warnings: list[str] = []
    pages_out: dict[str, dict[str, int]] = {}
    try:
        z = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile) as exc:
        return {"ok": False, "errors": [f"not a zip package: {exc}"], "warnings": [],
                "pages": {}}
    with z:
        names = set(z.namelist())
        for req in ("[Content_Types].xml", "_rels/.rels", "visio/document.xml",
                    "visio/pages/pages.xml", "visio/_rels/document.xml.rels",
                    "visio/pages/_rels/pages.xml.rels"):
            if req not in names:
                errors.append(f"missing part {req}")
        if errors:
            return {"ok": False, "errors": errors, "warnings": warnings, "pages": {}}
        if any(n.startswith("visio/media/") or n.lower().endswith((".png", ".jpg", ".jpeg",
                                                                   ".emf", ".wmf"))
               for n in names):
            errors.append("the package embeds images (diagrams must be native shapes)")
        xml: dict[str, ET.Element] = {}
        for n in sorted(names):
            if n.endswith((".xml", ".rels")):
                try:
                    xml[n] = ET.fromstring(z.read(n))
                except ET.ParseError as exc:
                    errors.append(f"{n}: invalid XML: {exc}")
        if errors:
            return {"ok": False, "errors": errors, "warnings": warnings, "pages": {}}
        ct = xml["[Content_Types].xml"]
        overrides = {o.get("PartName", "").lstrip("/"): o.get("ContentType")
                     for o in ct.findall(f"{{{NS_CT}}}Override")}
        if overrides.get("visio/document.xml") != CT_DOC:
            errors.append("content type of visio/document.xml is not the Visio drawing type")
        for rels_name, base in (("_rels/.rels", ""), ("visio/_rels/document.xml.rels", "visio/"),
                                ("visio/pages/_rels/pages.xml.rels", "visio/pages/")):
            for r in xml[rels_name].findall(f"{{{NS_PKG}}}Relationship"):
                target = base + (r.get("Target") or "")
                if target not in names:
                    errors.append(f"{rels_name}: relationship {r.get('Id')} -> missing {target}")
        rel_target = {r.get("Id"): "visio/pages/" + (r.get("Target") or "")
                      for r in xml["visio/pages/_rels/pages.xml.rels"]
                      .findall(f"{{{NS_PKG}}}Relationship")}
        for page in xml["visio/pages/pages.xml"].findall(f"{{{NS}}}Page"):
            pname = page.get("NameU") or page.get("Name") or "?"
            rel = page.find(f"{{{NS}}}Rel")
            part = rel_target.get(rel.get(f"{{{NS_R}}}id") if rel is not None else None)
            if not part or part not in xml:
                errors.append(f"page {pname!r}: no page part")
                continue
            if overrides.get(part) != CT_PAGE:
                errors.append(f"{part}: missing page content type")
            root = xml[part]
            shapes = root.iter(f"{{{NS}}}Shape")
            by_id: dict[str, ET.Element] = {}
            for s in shapes:
                sid = s.get("ID") or ""
                if sid in by_id:
                    errors.append(f"page {pname!r}: duplicate shape ID {sid}")
                by_id[sid] = s
            one_d = {sid for sid, s in by_id.items()
                     if s.find(f"{{{NS}}}Cell[@N='BeginX']") is not None}
            glued: dict[str, set[str]] = {sid: set() for sid in one_d}
            for c in root.iter(f"{{{NS}}}Connect"):
                fs, ts = c.get("FromSheet") or "", c.get("ToSheet") or ""
                if fs not in by_id or ts not in by_id:
                    errors.append(f"page {pname!r}: connect {fs}->{ts} names a missing shape")
                    continue
                if fs in glued:
                    glued[fs].add(c.get("FromCell") or "")
                to_cell = c.get("ToCell") or ""
                m = re.match(r"Connections\.X(\d+)$", to_cell)
                if m:
                    conn = by_id[ts].find(f"{{{NS}}}Section[@N='Connection']")
                    count = len(conn.findall(f"{{{NS}}}Row")) if conn is not None else 0
                    if int(m.group(1)) > count:
                        errors.append(f"page {pname!r}: connect to missing connection point "
                                      f"{to_cell} of shape {ts}")
            for sid, cells in glued.items():
                if cells != {"BeginX", "EndX"}:
                    errors.append(f"page {pname!r}: connector {sid} is not glued at both ends")
                for cname in ("BeginX", "EndX"):
                    el = by_id[sid].find(f"{{{NS}}}Cell[@N='{cname}']")
                    refs = _SHEET_REF.findall(el.get("F", "") if el is not None else "")
                    if not refs or any(r not in by_id for r in refs):
                        errors.append(f"page {pname!r}: connector {sid} {cname} formula does "
                                      "not reference an existing shape")
            pages_out[pname] = {
                "shapes": len(by_id) - len(one_d),
                "devices": sum(1 for s in by_id.values()
                               if (s.get("NameU") or "").startswith("Device.")),
                "connectors": len(one_d),
                "connects": len(list(root.iter(f"{{{NS}}}Connect"))),
                "shape_data_rows": sum(len(sec.findall(f"{{{NS}}}Row"))
                                       for sec in root.iter(f"{{{NS}}}Section")
                                       if sec.get("N") == "Property"),
                "groups": sum(1 for s in by_id.values() if s.get("Type") == "Group"),
            }
        if not pages_out:
            errors.append("no pages")
    return {"ok": not errors, "errors": errors, "warnings": warnings, "pages": pages_out}


__all__ = ["export", "render_bytes", "validate_vsdx"]

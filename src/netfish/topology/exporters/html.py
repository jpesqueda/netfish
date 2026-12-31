# ruff: noqa: E501
"""Offline interactive topology viewer + topology/assurance report (0.3.2).

One self-contained HTML file: no CDN, no external fonts, scripts or images. The
viewer is vanilla JavaScript drawing SVG (zoom, pan, fit, search, drag, group
expand/collapse, physical/logical view, layout selection, role / discovery /
validation / confidence / redundancy filters, light/dark theme, device and link
details with interface tables, saving positions to ``positions.json``).

Security: device data is embedded as JSON inside ``<script
type="application/json">`` with ``<``, ``>`` and ``&`` escaped, the script only
uses ``textContent`` / ``setAttribute`` (never ``innerHTML``), the report tables
are escaped on the server side, and a Content-Security-Policy with the hash of
the inline script and style blocks anything else (no remote loads, no injected
scripts).
"""

from __future__ import annotations

import base64
import hashlib
import json
from html import escape
from pathlib import Path
from typing import Any

from ..classify import category_label
from ..models import NetworkTopology, TopologyLink
from .common import (
    DiagramOptions,
    clean_text,
    link_color,
    link_dashed,
    link_label,
    node_properties,
    node_visual,
    short_interface,
)
from .html_assets import CSS, JS

_END_FIELDS = (("Interface", "interface"), ("Oper status", "oper_status"),
               ("Admin status", "admin_status"), ("Speed (Mb/s)", "speed_mbps"),
               ("Duplex", "duplex"), ("MTU", "mtu"), ("Mode", "mode"),
               ("Access VLAN", "access_vlan"), ("Native VLAN", "native_vlan"),
               ("Allowed VLANs", "allowed_vlans"), ("Port-channel", "port_channel"),
               ("Bundle state", "bundle_state"), ("STP state", "stp_state"),
               ("IPv4", "ipv4"), ("VRF", "vrf"), ("Description", "description"),
               ("Errors", "errors"))


def _s(v: Any, limit: int = 300) -> str:
    return clean_text(v, limit) if v not in (None, "") else ""


def _redundancy_links(topo: NetworkTopology) -> set[str]:
    out = {lk.id for lk in topo.links if lk.kind == "port-channel" or lk.a.port_channel
           or lk.b.port_channel}
    for r in (topo.assurance or {}).get("redundancy") or []:
        out |= {u.get("link") for u in r.get("uplinks") or [] if u.get("link")}
    return out


def _data(topo: NetworkTopology, opts: DiagramOptions) -> dict[str, Any]:
    findings: dict[str, list[list[str]]] = {}
    for f in (topo.assurance or {}).get("checks") or []:
        if f.get("link"):
            findings.setdefault(f["link"], []).append([f["status"], _s(f["message"], 400)])
    red = _redundancy_links(topo)
    nodes = []
    for n in sorted(topo.nodes.values(), key=lambda n: n.id):
        fill, line, shape = node_visual(n)
        model = n.model or ""
        if n.stack_members and len(n.stack_members) > 1:
            model = f"{model} (stack x{len(n.stack_members)})"
        ifs = [[short_interface(name), _s(d.get("oper_status")), _s(d.get("speed_mbps")),
                _s(d.get("mode")), _s(d.get("access_vlan") or d.get("native_vlan")),
                _s(d.get("port_channel")), _s(d.get("errors")), _s(d.get("description"), 80)]
               for name, d in sorted(n.interfaces.items())]
        props = [[k, _s(v)] for k, v in node_properties(n).items() if v not in (None, "")]
        search = " ".join(str(x) for x in (n.id, n.hostname, n.management_ip, n.model,
                                           n.serial, n.role, n.site, *n.aliases,
                                           *n.addresses) if x).lower()
        nodes.append({"id": n.id, "h": _s(n.hostname or n.id, 80), "ip": _s(n.management_ip),
                      "model": _s(model, 60), "type": n.device_type, "role": n.role,
                      "category": n.category or "unknown",
                      "site": _s(n.site), "group": _s(n.group), "vendor": _s(n.vendor),
                      "family": _s(n.family), "verified": n.verified, "reach": n.reachability,
                      "conf": n.confidence, "inv": n.in_inventory or n.manual or opts.all_devices,
                      "fill": fill, "line": line,
                      "shape": shape, "props": props,
                      "evidence": [_s(e) for e in n.role_evidence], "ifs": ifs,
                      "search": _s(search, 1000)})
    links = []
    for lk in topo.links:
        la, lb, mid = link_label(lk, DiagramOptions())
        links.append({"id": lk.id, "a": lk.a.device, "b": lk.b.device, "layer": lk.layer,
                      "kind": lk.kind, "status": lk.status.value, "val": lk.validation,
                      "color": link_color(lk), "dashed": link_dashed(lk),
                      "protocols": ", ".join(lk.protocols), "al": _s(la), "bl": _s(lb),
                      "ml": _s(mid), "red": lk.id in red,
                      "ends": [[label, _s(getattr(lk.a, f)), _s(getattr(lk.b, f))]
                               for label, f in _END_FIELDS],
                      "findings": findings.get(lk.id, []),
                      "notes": [_s(x) for x in lk.notes],
                      "evidence": [_s(x) for x in lk.evidence]})
    return {"title": _s(opts.title), "layout": topo.layout, "view": opts.view,
            "layouts": topo.layouts or {topo.layout: {n.id: n.position or {"x": 0, "y": 0}
                                                      for n in topo.nodes.values()}},
            "roles": sorted({n.role for n in topo.nodes.values()}),
            "categories": sorted({n.category or "unknown" for n in topo.nodes.values()}),
            "nodes": nodes, "links": links}


def _json_for_script(data: Any, sort: bool = True) -> str:
    text = json.dumps(data, ensure_ascii=False, sort_keys=sort, default=str)
    return (text.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def _sha(text: str) -> str:
    return "sha256-" + base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode()


def _st(status: Any) -> str:
    s = escape(str(status or "-"))
    return f'<span class="st st-{s}">{s}</span>' if status else "-"


def _table(title: str, headers: list[str], rows: list[list[str]], note: str = "",
           anchor: str = "", *, devices: list[tuple[str, ...]] | None = None,
           excel: bool = False) -> str:
    head = "".join(f"<th>{escape(h)}</th>" for h in headers)
    body_rows = []
    for i, r in enumerate(rows):
        attrs = ""
        if devices is not None:
            encoded = escape(json.dumps(devices[i], ensure_ascii=False), quote=True)
            attrs = f' data-devices="{encoded}"'
        body_rows.append(f"<tr{attrs}>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>")
    body = "".join(body_rows) or (
        f'<tr data-empty="true"><td colspan="{len(headers)}" class="muted">none</td></tr>')
    note_html = f'<p class="muted">{escape(note)}</p>' if note else ""
    button = (f'<button class="table-export" type="button" data-excel="{escape(anchor)}" '
              f'title="Export visible rows to Excel">Export Excel (.xlsx)</button>'
              if excel else "")
    return (f'<section class="tables" id="{escape(anchor)}"><h2>{escape(title)} '
            f'<span class="muted" data-table-count>({len(rows)})</span>{button}</h2>{note_html}'
            f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></section>")


def _e(v: Any, limit: int = 300) -> str:
    return escape(_s(v, limit)) or "-"


def _link_row(lk: TopologyLink) -> list[str]:
    speed = lk.a.speed_mbps or lk.b.speed_mbps
    return [_e(lk.a.device), _e(lk.a.interface), _e(lk.b.device), _e(lk.b.interface),
            escape(lk.kind), _st(lk.status.value), _st(lk.validation), _e(speed),
            _e(f"{lk.a.oper_status or '?'} / {lk.b.oper_status or '?'}"),
            _e(lk.a.port_channel or lk.b.port_channel), _e(", ".join(lk.protocols)),
            _e("; ".join(lk.notes), 500)]


def report_tables(topo: NetworkTopology) -> str:
    """Server-side escaped tables of the topology and assurance report."""
    a = topo.assurance or {}
    parts = []
    nodes = sorted(topo.nodes.values(), key=lambda n: n.id)
    physical, logical = topo.physical_links(), topo.logical_links()
    parts.append(_table("Device inventory", ["Device", "Hostname", "Mgmt IP", "Vendor", "Model",
                                             "OS version", "Serial", "Category", "Role", "Role source",
                                             "Site", "Discovery", "Confidence"],
                        [[_e(n.id), _e(n.hostname), _e(n.management_ip), _e(n.vendor),
                          _e(n.model), _e(n.os_version), _e(n.serial),
                          _e(category_label(n.category)), _e(n.role),
                          _e(n.role_source), _e(n.site), _e(n.reachability), _e(n.confidence)]
                         for n in nodes], anchor="devices",
                        devices=[(n.id,) for n in nodes], excel=True))
    hdr = ["Device A", "Interface A", "Device B", "Interface B", "Kind", "Discovery",
           "Validation", "Speed", "Oper A / B", "Port-channel", "Protocols", "Notes"]
    parts.append(_table("Physical links", hdr, [_link_row(lk) for lk in physical],
                        "Discovery (CONFIRMED / INFERRED / UNVERIFIED / CONFLICT) says how sure "
                        "the link is; Validation says whether both ends agree.",
                        anchor="physical", devices=[lk.devices for lk in physical], excel=True))
    parts.append(_table("Logical links", hdr, [_link_row(lk) for lk in logical],
                        anchor="logical", devices=[lk.devices for lk in logical], excel=True))
    parts.append(_table("Port-channels", ["Device", "Port-channel", "Members", "Active",
                                          "Failed", "Neighbors", "Redundancy",
                                          "Device redundancy", "Status"],
                        [[_e(b.get("device")), _e(b.get("port_channel") or b.get("group")),
                          _e(", ".join(short_interface(m) for m in b.get("member_interfaces")
                                       or [])),
                          _e(b.get("active_members")), _e(b.get("failed_members")),
                          _e(", ".join(b.get("neighbors") or [])), _e(b.get("redundancy")),
                          _e(b.get("device_redundancy")), _st(b.get("status"))]
                         for b in a.get("port_channels") or []], anchor="port-channels",
                        devices=[(b["device"],) for b in a.get("port_channels") or []]))
    parts.append(_table("Redundancy", ["Device", "Role", "Upstream devices", "Uplinks",
                                       "Connectivity", "Physical", "Device", "Status",
                                       "Message"],
                        [[_e(r["device"]), _e(r["role"]), _e(", ".join(r["upstream_devices"])),
                          _e(", ".join(f"{short_interface(u.get('interface'))}->"
                                       f"{u.get('neighbor')} {u.get('status')}"
                                       for u in r["uplinks"]), 800),
                          _e(r["connectivity"]), _e(r["physical_redundancy"]),
                          _e(r["device_redundancy"]), _st(r["status"]), _e(r["message"], 500)]
                         for r in a.get("redundancy") or []],
                        "Four links to the same upstream device are link redundancy, not "
                        "device redundancy.", anchor="redundancy",
                        devices=[(r["device"],) for r in a.get("redundancy") or []]))
    parts.append(_table("Unverified devices", ["Device", "Discovery", "Seen by"],
                        [[_e(n), _e(topo.nodes[n].reachability),
                          _e(", ".join(sorted({d for lk in topo.links if n in lk.devices
                                               for d in lk.devices if d != n})))]
                         for n in topo.unverified_devices()], anchor="unverified",
                        devices=[(n,) for n in topo.unverified_devices()]))
    parts.append(_table("Warnings", ["Warning"], [[_e(w, 800)] for w in topo.warnings],
                        anchor="warnings"))
    return "\n".join(parts)


def render(topo: NetworkTopology, opts: DiagramOptions) -> str:
    # Reuse the editor's offline native Visio/XLSX writer, not an image or CSV.
    from .editor import asset, meta

    data = _data(topo, opts)
    doc = topo.to_dict()
    exports = {"meta": meta(), "nodes": doc["nodes"], "links": doc["links"]}
    js, css = "\n".join((asset("editor_core.js"), asset("editor_export.js"), JS)), CSS
    csp = (f"default-src 'none'; script-src '{_sha(js)}'; style-src '{_sha(css)}'; "
           "img-src data: blob:; base-uri 'none'; form-action 'none'")
    summary = topo.summary()
    a = topo.assurance or {}
    chips = [f'<span class="chip">{summary["devices"]} devices '
             f'({summary["collected_devices"]} collected)</span>',
             f'<span class="chip">{summary["physical_links"]} physical links</span>',
             f'<span class="chip">{summary["logical_links"]} logical links</span>']
    chips += [f'<span class="chip">{escape(k)}: {v}</span>'
              for k, v in summary["links_by_status"].items()]
    if a:
        chips.append(f"Assurance: {_st(a.get('status'))}")
    layouts = sorted(data["layouts"])
    layout_opts = "".join(f'<option value="{escape(x)}"{" selected" if x == topo.layout else ""}>'
                          f"{escape(x)}</option>" for x in layouts)

    def checks(kind: str, values: list[str]) -> str:
        return "".join(f'<label><input type="checkbox" data-f="{kind}" value="{escape(v)}" '
                       f"checked> {escape(v)}</label>" for v in values)

    category_checks = "".join(
        f'<label><input type="checkbox" data-f="categories" value="{escape(cat)}" checked>'
        f' {escape(category_label(cat, plural=True))} ({sum(n["category"] == cat for n in data["nodes"])})</label>'
        for cat in data["categories"])
    source = topo.source or {}
    src = " ".join(f"{k}: {source[k]}" for k in ("kind", "path", "label", "change_id")
                   if source.get(k) not in (None, ""))
    legend = ('<p class="legend">'
              '<span><i class="sw sw-pass"></i>validated / up</span>'
              "<span><i class=\"sw sw-fail\"></i>failed / down / conflict</span>"
              "<span><i class=\"sw sw-warn\"></i>warning</span>"
              "<span><i class=\"sw sw-unv d\"></i>unverified (dashed = inferred or "
              "unverified discovery)</span>"
              "<span>thick line = port-channel; dotted = routing / FHRP adjacency</span></p>")
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="{escape(csp)}">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(_s(opts.title, 200))}</title>
<style>{css}</style></head>
<body>
<header><h1>{escape(_s(opts.title, 200))}</h1>{''.join(chips)}
<span class="muted">generated {escape(_s(topo.collected_at or ''))} {escape(_s(src, 300))}</span>
</header>
<div id="toolbar">
<input id="nf-search" type="search" placeholder="Search device, IP, serial, model...">
<label>View <select id="nf-view"><option value="physical">Physical</option>
<option value="logical">Logical</option><option value="both">Physical + logical</option>
</select></label>
<label>Layout <select id="nf-layout">{layout_opts}</select></label>
<label>Group by <select id="nf-group"><option value="">none</option><option value="site">site
</option><option value="role">role</option><option value="vendor">vendor</option>
<option value="family">family</option><option value="group">group</option></select></label>
<button id="nf-collapse" type="button">Collapse groups</button>
<button id="nf-expand" type="button">Expand groups</button>
<details class="filters"><summary>Device categories <span id="nf-category-count"></span></summary>
<div><button id="nf-category-all" type="button">Show all</button>
<button id="nf-category-none" type="button">Hide all</button>
{category_checks}</div></details>
<details class="filters"><summary>Roles</summary><div>{checks("roles", data["roles"])}</div>
</details>
<details class="filters"><summary>Discovery</summary><div>{checks("disc", ["CONFIRMED",
    "INFERRED", "UNVERIFIED", "CONFLICT"])}</div></details>
<details class="filters"><summary>Validation</summary><div>{checks("val", ["PASS", "EXPECTED",
    "CHANGE", "WARNING", "FAIL", "UNVERIFIED", "NONE"])}</div></details>
<details class="filters"><summary>Confidence</summary><div>{checks("conf", ["HIGH", "MEDIUM",
    "LOW"])}</div></details>
<label><input id="nf-red" type="checkbox"> redundancy links only</label>
<label><input id="nf-ifs" type="checkbox" checked> interfaces</label>
<label><input id="nf-ip" type="checkbox" checked> mgmt IP</label>
<button id="nf-zin" type="button" title="Zoom in">+</button>
<button id="nf-zout" type="button" title="Zoom out">-</button>
<button id="nf-fit" type="button">Fit</button>
<button id="nf-reset" type="button">Reset layout</button>
<button id="nf-save" type="button">Save positions</button>
<button id="nf-visio" type="button" title="Export current devices, links and positions (groups expanded)">Export Visio (.vsdx)</button>
<span id="nf-export-status" role="status" class="muted"></span>
<button id="nf-theme" type="button">Dark / light</button>
<span id="nf-count" class="muted"></span>
</div>
{legend}
<div id="main"><svg id="canvas" xmlns="http://www.w3.org/2000/svg" role="img"
aria-label="network diagram"></svg>
<aside id="side"><h2>Details</h2><p class="muted">Click a device or a link. Drag devices to
rearrange; "Save positions" downloads positions.json for <code>--positions</code>.</p></aside>
</div>
{report_tables(topo)}
<script type="application/json" id="nf-data">{_json_for_script(data)}</script>
<script type="application/json" id="nf-export">{_json_for_script(exports)}</script>
<script>{js}</script>
</body></html>
"""


def export(topo: NetworkTopology, path: Path, opts: DiagramOptions) -> Path:
    path.write_text(render(topo, opts), encoding="utf-8")
    return path


__all__ = ["export", "render", "report_tables"]

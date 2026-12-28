"""GraphML export (0.3.2): nodes and links with their main attributes."""

from __future__ import annotations

from pathlib import Path
from xml.sax.saxutils import escape as _escape
from xml.sax.saxutils import quoteattr

from ..models import NetworkTopology
from .common import DiagramOptions, clean_text, edges, visible_nodes


def escape(value: object) -> str:
    return _escape(clean_text(value))

NODE_KEYS = ("hostname", "management_ip", "vendor", "model", "os", "os_version", "serial",
             "role", "device_type", "site", "group", "confidence", "reachability", "category",
             "family", "access_status", "collection_status", "validation_status",
             "discovery_status", "provenance", "display_name", "notes", "x", "y")
EDGE_KEYS = ("layer", "kind", "status", "validation", "protocols", "a_interface",
             "b_interface", "speed_mbps", "port_channel", "provenance", "link_type", "label",
             "comment")


def render(topo: NetworkTopology, opts: DiagramOptions) -> str:
    links = edges(topo, opts)
    nodes = visible_nodes(topo, links, opts)
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<graphml xmlns="http://graphml.graphdrawing.org/xmlns" '
           'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
           'xsi:schemaLocation="http://graphml.graphdrawing.org/xmlns '
           'http://graphml.graphdrawing.org/xmlns/1.0/graphml.xsd">']
    for k in NODE_KEYS:
        t = "double" if k in ("x", "y") else "string"
        out.append(f'  <key id="n_{k}" for="node" attr.name="{k}" attr.type="{t}"/>')
    for k in EDGE_KEYS:
        out.append(f'  <key id="e_{k}" for="edge" attr.name="{k}" attr.type="string"/>')
    out.append(f'  <graph id={quoteattr(topo.fingerprint())} edgedefault="undirected">')
    for n in nodes:
        out.append(f"    <node id={quoteattr(clean_text(n.id))}>")
        vals = {k: getattr(n, k, None) for k in NODE_KEYS if k not in ("x", "y")}
        vals.update(n.position or {})
        for k in NODE_KEYS:
            v = vals.get(k)
            if v not in (None, ""):
                out.append(f'      <data key="n_{k}">{escape(str(v))}</data>')
        out.append("    </node>")
    for lk in links:
        out.append(f"    <edge id={quoteattr(clean_text(lk.id))} "
                   f"source={quoteattr(clean_text(lk.a.device))} "
                   f"target={quoteattr(clean_text(lk.b.device))}>")
        vals = {"layer": lk.layer, "kind": lk.kind, "status": lk.status.value,
                "validation": lk.validation, "protocols": ",".join(lk.protocols),
                "a_interface": lk.a.interface, "b_interface": lk.b.interface,
                "speed_mbps": lk.a.speed_mbps or lk.b.speed_mbps,
                "port_channel": lk.a.port_channel or lk.b.port_channel,
                "provenance": lk.provenance, "link_type": lk.link_type, "label": lk.label,
                "comment": lk.comment}
        for k in EDGE_KEYS:
            v = vals.get(k)
            if v not in (None, ""):
                out.append(f'      <data key="e_{k}">{escape(str(v))}</data>')
        out.append("    </edge>")
    out += ["  </graph>", "</graphml>"]
    return "\n".join(out) + "\n"


def export(topo: NetworkTopology, path: Path, opts: DiagramOptions) -> Path:
    path.write_text(render(topo, opts), encoding="utf-8")
    return path

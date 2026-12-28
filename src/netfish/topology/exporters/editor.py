"""Interactive topology editor (0.3.3): one self-contained, offline HTML file.

The page is assembled from ``assets/``: ``editor_core.js`` (the workspace model, also run by
the tests in Node next to its Python counterpart), ``editor_export.js`` (Draw.io, SVG, Excel
and Visio written in the browser), ``editor_ui.js`` and ``editor.css``. The original
topology, the workspace and the shared constants are embedded as escaped JSON.

Security: no CDN, no requests (the Content-Security-Policy starts with
``default-src 'none'`` and lists the hashes of the inline script and style), device text is
only written with ``textContent`` / ``setAttribute``, and imported files are validated.
"""

from __future__ import annotations

from dataclasses import asdict
from html import escape
from importlib.resources import files
from pathlib import Path
from typing import Any

from ... import __version__
from ..build import _ROUTER_CAPS, _TYPE_OF
from ..classify import _ALIASES, CATEGORIES
from ..filters import FIELDS, PRESETS
from ..models import ROLE_TIER, ROLES, SCHEMA, DeviceNode, LinkEnd, TopologyLink
from ..workspace import (
    DEVICE_FIELDS,
    EXPORT_FORMATS,
    ICONS,
    LINK_FIELDS,
    LINK_TYPES,
    SCHEMA_VERSION,
    Workspace,
)
from ..workspace import SCHEMA as WORKSPACE_SCHEMA
from .common import (
    _SHORT,
    MANUAL_COLOR,
    STATUS_COLOR,
    TYPE_LABEL,
    TYPE_SHAPE,
    TYPE_STYLE,
    clean_text,
)
from .html import _json_for_script, _sha
from .visio import template_parts

_SCRIPTS = ("editor_core.js", "editor_export.js", "editor_ui.js")


def meta() -> dict[str, Any]:
    """The constants both implementations share."""
    node = asdict(DeviceNode(id="", hostname=""))
    link = asdict(TopologyLink("", LinkEnd(""), LinkEnd("")))
    link["status"] = "UNVERIFIED"
    return {
        "version": __version__, "topology_schema": SCHEMA,
        "workspace_schema": WORKSPACE_SCHEMA, "workspace_version": SCHEMA_VERSION,
        "fields": FIELDS, "presets": PRESETS,
        "categories": {k: list(v) for k, v in CATEGORIES.items()}, "category_aliases": _ALIASES,
        "device_fields": DEVICE_FIELDS, "link_fields": LINK_FIELDS, "icons": ICONS,
        "link_types": {k: list(v) for k, v in LINK_TYPES.items()}, "formats": EXPORT_FORMATS,
        "roles": ROLES, "role_tier": ROLE_TIER, "type_of": _TYPE_OF,
        "router_caps": sorted(_ROUTER_CAPS), "empty_node": node, "empty_end": asdict(LinkEnd("")),
        "empty_link": link, "type_style": {k: list(v) for k, v in TYPE_STYLE.items()},
        "type_shape": TYPE_SHAPE, "type_label": TYPE_LABEL, "manual_color": MANUAL_COLOR,
        "status_color": {k or "default": v for k, v in STATUS_COLOR.items()},
        "short_interfaces": list(_SHORT.items()), "vsdx_parts": template_parts()}


def asset(name: str) -> str:
    return (files(__package__) / "assets" / name).read_text(encoding="utf-8")


def render(ws: Workspace) -> str:
    js, css = "\n".join(asset(n) for n in _SCRIPTS), asset("editor.css")
    csp = (f"default-src 'none'; script-src '{_sha(js)}'; style-src '{_sha(css)}'; "
           "img-src data: blob:; base-uri 'none'; form-action 'none'")
    title = clean_text(ws.data["title"], 200)
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="{escape(csp)}">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)} - netfish topology editor</title>
<style>{css}</style></head>
<body>
<noscript>The topology editor needs JavaScript (it runs offline, inside this file).</noscript>
<div id="app"></div>
<script type="application/json" id="nf-meta">{_json_for_script(meta(), sort=False)}</script>
<script type="application/json" id="nf-original">{_json_for_script(ws.original.to_dict())}</script>
<script type="application/json" id="nf-workspace">{_json_for_script(ws.document())}</script>
<script>{js}</script>
</body></html>
"""


def export(ws: Workspace, path: Path) -> Path:
    path.write_text(render(ws), encoding="utf-8")
    return path


__all__ = ["asset", "export", "meta", "render"]

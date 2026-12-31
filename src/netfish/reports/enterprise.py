# ruff: noqa: E501
"""Offline enterprise report. The browser renders only the current page or command."""
from __future__ import annotations

import base64
import hashlib
import html
import json
from collections.abc import Mapping
from typing import Any

from .enterprise_assets import CSS, JS, XLSX_JS


def enterprise_data(report: Mapping[str, Any]) -> dict[str, Any]:
    """Compact payload: don't duplicate raw evidence or eagerly render every diff."""
    cc = report.get("command_comparison") or {}
    results = list(cc.get("results") or [])
    seen = {(r["device"], r["command"]) for r in results}
    for dev in report.get("tree") or []:
        for cmd in dev.get("commands") or []:
            if (dev["device"], cmd["name"]) not in seen:
                results.append({"device": dev["device"], "command": cmd["name"],
                                "status": "UNVERIFIED", "method": "NONE",
                                "reasons": ["No command assurance result; review snapshot evidence."]})
    data = {k: report.get(k) for k in ("title", "status", "exit_code", "change_id",
            "generated_at", "netfish_version", "snapshots", "devices", "assurance",
            "comparison", "validation", "collection", "parser_coverage", "redaction")}
    data["results"] = results
    return data


def render_enterprise_html(report: Mapping[str, Any]) -> str:
    data = html.escape(json.dumps(enterprise_data(report), ensure_ascii=True, default=str))
    script = XLSX_JS + "\n" + JS
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    title = html.escape(str(report.get("title") or "Netfish"))
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'sha256-{digest}'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>{title}</title><style>{CSS}</style></head>
<body><header><div><span class="brand">NETFISH / NETWORK ASSURANCE</span><h1>Enterprise PRE / POST Assurance</h1><div id="meta"></div></div>
<button id="excel">Export Excel (.xlsx)</button></header>
<nav id="nav" aria-label="Report sections"></nav>
<section class="toolbar"><input id="search" type="search" placeholder="Search device or command" aria-label="Search">
<select id="status" aria-label="Status"><option value="">All statuses</option></select>
<label><input id="only" type="checkbox"> Findings only</label><span id="result-count"></span></section>
<main id="view"></main><footer id="paging"></footer>
<div id="payload" hidden>{data}</div><noscript>Enable JavaScript to open the offline report.</noscript>
<script>{script}</script></body></html>"""

"""Self-contained HTML report (version 2).

One file that works offline: CSS and a small script are inline, nothing is loaded
from the network, every value coming from devices or snapshots is HTML-escaped,
and the Content-Security-Policy only allows the one inline script by its SHA-256
hash (no inline event handlers, no remote resources, no ``eval``).

The page renders the shared report model (:func:`~netfish.reports.model.build_report`),
so its statuses always match the JSON, Excel and JUnit outputs. Expand/collapse uses
native ``<details>`` elements and works without JavaScript; the script only adds
search, filters, expand/collapse all, the diff view selector and the dark mode toggle.
"""

from __future__ import annotations

import base64
import hashlib
from collections.abc import Iterable, Mapping, Sequence
from html import escape
from typing import Any

_STATUS_CLASS = {
    "PASS": "ok", "SUCCESS": "ok", "SKIP": "muted", "COLLECTED": "muted",
    "NOT_APPLICABLE": "muted", "NOT_ASSESSED": "muted", "EXPECTED": "exp",
    "WARNING": "warn", "CHANGE": "warn", "PARTIAL": "warn", "UNSUPPORTED": "warn",
    "UNKNOWN": "warn", "FAIL": "bad", "ERROR": "bad",
}
_PROBLEM = ("FAIL", "ERROR", "PARTIAL", "UNSUPPORTED", "UNKNOWN")

_CSS = """
:root{--bg:#fff;--fg:#1f2328;--muted:#59636e;--line:#d0d7de;--head:#f6f8fa;--card:#fff;
--ok-bg:#dafbe1;--ok:#116329;--warn-bg:#fff8c5;--warn:#7d4e00;--bad-bg:#ffebe9;--bad:#a40e26;
--exp-bg:#ddf4ff;--exp:#0a5d8f;--mu-bg:#eaeef2;--ins:#e6ffec;--del:#ffebe9;--rep:#fff8c5}
html[data-theme=dark]{--bg:#0d1117;--fg:#e6edf3;--muted:#9198a1;--line:#30363d;--head:#161b22;
--card:#161b22;--ok-bg:#12361f;--ok:#7ee787;--warn-bg:#3b2e00;--warn:#e3b341;--bad-bg:#4a1219;
--bad:#ff7b72;--exp-bg:#0c2d48;--exp:#79c0ff;--mu-bg:#21262d;--ins:#12361f;--del:#4a1219;
--rep:#3b2e00}
@media (prefers-color-scheme:dark){html:not([data-theme=light]){--bg:#0d1117;--fg:#e6edf3;
--muted:#9198a1;--line:#30363d;--head:#161b22;--card:#161b22;--ok-bg:#12361f;--ok:#7ee787;
--warn-bg:#3b2e00;--warn:#e3b341;--bad-bg:#4a1219;--bad:#ff7b72;--exp-bg:#0c2d48;--exp:#79c0ff;
--mu-bg:#21262d;--ins:#12361f;--del:#4a1219;--rep:#3b2e00}}
body{font-family:Segoe UI,Helvetica,Arial,sans-serif;margin:24px;color:var(--fg);
background:var(--bg)}
h1{font-size:22px;margin:0 0 4px}h2{font-size:17px;margin:28px 0 8px;
border-bottom:1px solid var(--line);padding-bottom:4px}.meta{color:var(--muted);font-size:13px}
table{border-collapse:collapse;width:100%;font-size:13px;margin-top:6px}
th,td{border:1px solid var(--line);padding:4px 8px;text-align:left;vertical-align:top}
th{background:var(--head)}td.mono,pre{font-family:Consolas,Menlo,monospace;
white-space:pre-wrap;word-break:break-all}pre{margin:4px 0;padding:6px;border:1px solid
var(--line);background:var(--head);font-size:12px;max-height:480px;overflow:auto}
.badge{display:inline-block;padding:1px 8px;border-radius:10px;font-weight:600;font-size:12px}
.ok{background:var(--ok-bg);color:var(--ok)}.warn{background:var(--warn-bg);color:var(--warn)}
.bad{background:var(--bad-bg);color:var(--bad)}.muted{background:var(--mu-bg);color:var(--muted)}
.exp{background:var(--exp-bg);color:var(--exp)}.big{font-size:16px;padding:3px 14px}
.cards{display:flex;gap:12px;flex-wrap:wrap;margin-top:8px}.group{margin-top:10px}
.group>span{font-size:12px;color:var(--muted);text-transform:uppercase}
.card{border:1px solid var(--line);border-radius:6px;padding:6px 12px;min-width:90px;
background:var(--card)}.card b{display:block;font-size:20px}
.toolbar{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:10px 0;position:sticky;
top:0;background:var(--bg);padding:6px 0;z-index:2}
.toolbar input,.toolbar select,.toolbar button{font-size:13px;padding:3px 6px;
color:var(--fg);background:var(--card);border:1px solid var(--line);border-radius:4px}
details{margin:3px 0 3px 14px}details>summary{cursor:pointer;padding:2px 0}
details.dev{margin-left:0;border:1px solid var(--line);border-radius:6px;padding:4px 10px}
summary .sub{color:var(--muted);font-size:12px;margin-left:6px}
tr.added td,.sbs td.insert{background:var(--ins)}tr.removed td,.sbs td.delete{background:var(--del)}
tr.modified td,.sbs td.replace{background:var(--rep)}tr.expected td{background:var(--exp-bg)}
.sbs{table-layout:fixed}.sbs td{font-family:Consolas,Menlo,monospace;white-space:pre-wrap;
word-break:break-all;font-size:12px;padding:1px 6px}
.u-add{background:var(--ins);display:block}.u-del{background:var(--del);display:block}
.u-hdr{color:var(--muted);display:block}
body[data-view=sbs] .v-uni,body[data-view=sbs] .v-raw{display:none}
body[data-view=uni] .v-sbs,body[data-view=uni] .v-raw{display:none}
body[data-view=raw] .v-sbs,body[data-view=raw] .v-uni{display:none}
.noscript-note{display:none}
@media print{body{margin:0}.toolbar{display:none}details{display:block}}
"""

_JS = """(function(){
var d=document;function q(s,r){return Array.prototype.slice.call((r||d).querySelectorAll(s));}
var PROB=['FAIL','ERROR','PARTIAL','UNSUPPORTED','UNKNOWN'];
function want(s,f){if(!f)return true;if(f==='fail')return PROB.indexOf(s)>=0;
if(f==='change')return s==='CHANGE'||s==='WARNING';return s===f.toUpperCase();}
function val(id){var e=d.getElementById(id);return e?e.value:'';}
function apply(){var t=val('nf-search').toLowerCase(),f=val('nf-status'),o=val('nf-os'),
m=val('nf-model');q('details.dev').forEach(function(dev){
var ok=(!o||dev.getAttribute('data-os')===o)&&(!m||dev.getAttribute('data-model')===m);
var text=!t||dev.getAttribute('data-search').indexOf(t)>=0;var hit=want(dev.getAttribute(
'data-status'),f);q('.node',dev).forEach(function(n){var w=want(n.getAttribute('data-status'),f)
||q('.node',n).some(function(c){return want(c.getAttribute('data-status'),f);});
n.hidden=!!f&&!w;if(f&&w){n.open=true;hit=true;}});dev.hidden=!(ok&&text&&hit);
if(f&&hit&&!dev.hidden)dev.open=true;});}
['nf-search','nf-status','nf-os','nf-model'].forEach(function(id){var e=d.getElementById(id);
if(e){e.addEventListener('input',apply);e.addEventListener('change',apply);}});
function all(open){q('details').forEach(function(x){x.open=open;});}
var ex=d.getElementById('nf-expand'),co=d.getElementById('nf-collapse');
if(ex)ex.addEventListener('click',function(){all(true);});
if(co)co.addEventListener('click',function(){all(false);});
var v=d.getElementById('nf-view');if(v){v.addEventListener('change',function(){
d.body.setAttribute('data-view',v.value);});}
var th=d.getElementById('nf-theme');if(th){th.addEventListener('click',function(){
var h=d.documentElement,dark=h.getAttribute('data-theme')==='dark'||(!h.getAttribute(
'data-theme')&&window.matchMedia&&window.matchMedia('(prefers-color-scheme: dark)').matches);
h.setAttribute('data-theme',dark?'light':'dark');});}
q('.js-only').forEach(function(e){e.hidden=false;});})();"""

SCRIPT_HASH = "sha256-" + base64.b64encode(hashlib.sha256(_JS.encode("utf-8")).digest()).decode()
CSP = (f"default-src 'none'; style-src 'unsafe-inline'; img-src data:; "
       f"script-src '{SCRIPT_HASH}'; base-uri 'none'; form-action 'none'")


def _e(value: Any) -> str:
    return escape("" if value is None else str(value), quote=True)


def badge(status: Any, big: bool = False) -> str:
    cls = _STATUS_CLASS.get(str(status), "muted")
    return f'<span class="badge {cls}{" big" if big else ""}">{_e(status)}</span>'


def _table(headers: Sequence[str], rows: Iterable[Sequence[Any]],
           status_cols: Sequence[int] = (), mono_cols: Sequence[int] = (),
           row_class: Any = None) -> str:
    out = ["<table><thead><tr>", *(f"<th>{_e(h)}</th>" for h in headers), "</tr></thead><tbody>"]
    n = 0
    for row in rows:
        n += 1
        cells = []
        for i, value in enumerate(row):
            if i in status_cols:
                cells.append(f"<td>{badge(value)}</td>")
            elif i in mono_cols:
                cells.append(f'<td class="mono">{_e(value)}</td>')
            else:
                cells.append(f"<td>{_e(value)}</td>")
        cls = f' class="{_e(row_class(row))}"' if row_class else ""
        out.append(f"<tr{cls}>" + "".join(cells) + "</tr>")
    if not n:
        out.append(f'<tr><td colspan="{len(headers)}" class="meta">none</td></tr>')
    out.append("</tbody></table>")
    return "".join(out)


def _cards(title: str, items: Iterable[tuple[str, Any]]) -> str:
    cards = "".join(f'<div class="card"><b>{_e(v)}</b>{_e(k)}</div>' for k, v in items)
    return f'<div class="group"><span>{_e(title)}</span><div class="cards">{cards}</div></div>'


# --------------------------------------------------------------------------- #
# Diff views
# --------------------------------------------------------------------------- #
def _change_rows(changes: Sequence[Mapping[str, Any]]) -> str:
    def cls(row: Sequence[Any]) -> str:
        return str(row[-1])

    rows = [(c.get("path"), c.get("kind"), c.get("before"), c.get("after"),
             "expected" if c.get("expected") else c.get("kind")) for c in changes]
    html = _table(["Path", "Kind", "PRE", "POST", ""], rows, mono_cols=(0, 2, 3),
                  row_class=cls)
    return html.replace("<th></th>", "<th>Class</th>")


def _sbs(rows: Sequence[Sequence[str]]) -> str:
    out = ['<table class="sbs v-sbs"><thead><tr><th>PRE SNAPSHOT</th><th>POST SNAPSHOT</th>'
           "</tr></thead><tbody>"]
    for tag, left, right in rows:
        out.append(f'<tr><td class="{_e(tag)}">{_e(left)}</td>'
                   f'<td class="{_e(tag)}">{_e(right)}</td></tr>')
    out.append("</tbody></table>")
    return "".join(out)


def _unified(text: str | None) -> str:
    if not text:
        return '<pre class="v-uni">(no differences)</pre>'
    lines = []
    for line in text.splitlines():
        if line.startswith(("+++", "---", "@@")):
            lines.append(f'<span class="u-hdr">{_e(line)}</span>')
        elif line.startswith("+"):
            lines.append(f'<span class="u-add">{_e(line)}</span>')
        elif line.startswith("-"):
            lines.append(f'<span class="u-del">{_e(line)}</span>')
        else:
            lines.append(f"<span>{_e(line)}</span>")
    return '<pre class="v-uni">' + "\n".join(lines) + "</pre>"


def _raw(label: str, text: str | None) -> str:
    if text is None:
        return f'<div class="v-raw meta">{_e(label)}: not in the snapshot</div>'
    return f'<div class="v-raw"><b>{_e(label)}</b><pre>{_e(text)}</pre></div>'


# --------------------------------------------------------------------------- #
# Tree
# --------------------------------------------------------------------------- #
def _node(status: str, label: str, body: str, sub: str = "", search: str = "") -> str:
    return (f'<details class="node" data-status="{_e(status)}" data-search="{_e(search.lower())}">'
            f"<summary>{_e(label)} {badge(status)}"
            f'{f"<span class=sub>{_e(sub)}</span>" if sub else ""}</summary>{body}</details>')


def _device(dev: Mapping[str, Any]) -> str:
    ident = dev.get("identity") or {}
    disc = dev.get("discovery") or {}
    info_rows = [(k, ident.get(k)) for k in ("hostname", "vendor", "platform", "model", "family",
                                             "software_version", "serial_number",
                                             "management_ip") if ident.get(k)]
    info_rows += [(f"discovery {k}", disc.get(k)) for k in ("status", "method", "driver",
                                                            "score") if disc.get(k) is not None]
    if dev.get("capabilities"):
        info_rows.append(("enabled capabilities", ", ".join(dev["capabilities"])))
    if dev.get("collection_error"):
        info_rows.append(("collection error", dev["collection_error"]))
    if dev.get("skipped"):
        info_rows.append(("skipped", "; ".join(dev["skipped"])))
    parts = [_node("COLLECTED", "Device Information",
                   _table(["Field", "Value"], info_rows, mono_cols=(1,)))
             .replace('class="node"', 'class="info"', 1)]
    search = [dev.get("device"), dev.get("address"), dev.get("os"), dev.get("model")]
    for f in dev.get("features") or []:
        search.append(f["name"])
        body = []
        cap = f.get("capture") or {}
        body.append(f'<div class="meta">capture PRE {_e(cap.get("pre") or "-")} · POST '
                    f'{_e(cap.get("post") or "-")}</div>')
        for obj in f.get("objects") or []:
            body.append(_node(obj["status"], obj["name"], _change_rows(obj["changes"]),
                              f"{len(obj['changes'])} change(s)", f"{f['name']} {obj['name']}"))
        if f.get("results"):
            body.append(_table(
                ["Result", "Check", "Path", "PRE", "POST", "Detail"],
                ([r.get("status"), r.get("check"), r.get("path"), r.get("pre"), r.get("post"),
                  r.get("message")] for r in f["results"]), status_cols=(0,),
                mono_cols=(2, 3, 4)))
        parts.append(_node(f["status"], f["name"], "".join(body),
                           f"{len(f.get('changes') or [])} change(s)", f["name"]))
    cmds = dev.get("commands") or []
    if cmds:
        body = []
        for c in cmds:
            search.append(c["name"])
            views = []
            if "side_by_side" in c:
                views.append(_sbs(c["side_by_side"]))
                views.append(_unified(c.get("unified")))
            views.append(_raw("PRE", c.get("pre")))
            views.append(_raw("POST", c.get("post")))
            sub = "evidence only" if c.get("evidence_only") else (
                "changed" if c.get("changed") else "")
            body.append(_node(c["status"], c["name"], "".join(views), sub, c["name"]))
        parts.append(_node(_worst_status(c["status"] for c in cmds), "RAW Commands",
                           "".join(body), f"{len(cmds)} command(s)", "raw commands"))
    cfg = dev.get("config")
    if cfg:
        cfg_body = _change_rows(cfg.get("changes") or []) + _unified(cfg.get("unified"))
        parts.append(_node(cfg["status"], "Configuration", cfg_body,
                           f"{len(cfg.get('changes') or [])} line change(s)", "configuration"))
    sub = " · ".join(str(x) for x in (dev.get("os"), dev.get("model"), dev.get("address")) if x)
    text = " ".join(str(s) for s in search if s).lower()
    return (f'<details class="dev" data-status="{_e(dev["status"])}" '
            f'data-os="{_e(dev.get("os") or "")}" data-model="{_e(dev.get("model") or "")}" '
            f'data-search="{_e(text)}"><summary><b>{_e(dev["device"])}</b> '
            f'{badge(dev["status"])}<span class="sub">{_e(sub)}</span></summary>'
            + "".join(parts) + "</details>")


def _worst_status(statuses: Iterable[str]) -> str:
    order = ["COLLECTED", "PASS", "SKIP", "EXPECTED", "UNSUPPORTED", "CHANGE", "WARNING",
             "PARTIAL", "FAIL", "ERROR"]
    vals = [s for s in statuses if s in order]
    return max(vals, key=order.index) if vals else "COLLECTED"


def _toolbar(tree: Sequence[Mapping[str, Any]]) -> str:
    oses = sorted({str(d.get("os")) for d in tree if d.get("os")})
    models = sorted({str(d.get("model")) for d in tree if d.get("model")})

    def select(id_: str, label: str, values: Sequence[tuple[str, str]]) -> str:
        opts = "".join(f'<option value="{_e(v)}">{_e(t)}</option>' for v, t in values)
        return f'<select id="{id_}" aria-label="{_e(label)}">{opts}</select>'

    return ('<div class="toolbar js-only" hidden>'
            '<input id="nf-search" type="search" placeholder="Search hostname, IP, feature, '
            'command" aria-label="Search">'
            + select("nf-status", "Status", [("", "All results"), ("fail", "Only failures"),
                                             ("change", "Only changes"),
                                             ("expected", "Expected changes")])
            + select("nf-os", "Platform", [("", "All platforms"), *((o, o) for o in oses)])
            + select("nf-model", "Model", [("", "All models"), *((m, m) for m in models)])
            + select("nf-view", "Diff view", [("all", "All views"), ("sbs", "Side-by-side"),
                                              ("uni", "Unified diff"), ("raw", "Raw")])
            + '<button id="nf-expand" type="button">Expand all</button>'
            '<button id="nf-collapse" type="button">Collapse all</button>'
            '<button id="nf-theme" type="button">Light/Dark</button></div>')


# --------------------------------------------------------------------------- #
# Page
# --------------------------------------------------------------------------- #
def _snap_line(label: str, info: Mapping[str, Any] | None) -> str:
    if not info:
        return f"<tr><th>{_e(label)}</th><td colspan=\"3\">-</td></tr>"
    return (f"<tr><th>{_e(label)}</th><td>{badge(info.get('status'))}</td>"
            f"<td>{_e(info.get('taken_at'))}</td><td class=\"mono\">{_e(info.get('path'))}"
            f"<br>{_e(info.get('snapshot_id'))}</td></tr>")


def render_html(report: Mapping[str, Any]) -> str:
    snaps = report.get("snapshots") or {}
    comp = report.get("comparison")
    val = report.get("validation")
    tree = report.get("tree") or []
    summary = report.get("summary") or {}
    cov = (val or {}).get("coverage") or {}
    parts = [
        "<!DOCTYPE html>",
        '<html lang="en"><head><meta charset="utf-8">',
        f'<meta http-equiv="Content-Security-Policy" content="{CSP}">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{_e(report.get('title'))}</title><style>{_CSS}</style></head>"
        '<body data-view="all">',
        f"<h1>{_e(report.get('title'))} {badge(report.get('status'), big=True)}</h1>",
        f'<div class="meta">Generated {_e(report.get("generated_at"))} by netfish '
        f'{_e(report.get("netfish_version"))} · exit code {_e(report.get("exit_code"))} · '
        f'redaction {_e(report.get("redaction"))}</div>',
        "<h2>Executive summary</h2><table>",
    ]
    pre_i, post_i = snaps.get("pre") or {}, snaps.get("post") or {}
    rows_html = (("Activity", _e(report.get("change_id") or "-")),
                 ("PRE snapshot", badge(pre_i.get("status")) if pre_i else "-"),
                 ("POST snapshot", badge(post_i.get("status"))),
                 ("Validation coverage", f"{_e(cov.get('required_coverage'))}%" if cov
                  else "no validation"),
                 ("Overall activity status", badge(report.get("status"), big=True)))
    for k, cell in rows_html:  # cells are built from escaped values above
        parts.append(f"<tr><th>{_e(k)}</th><td>{cell}</td></tr>")
    parts.append("</table>")
    devs = summary.get("devices") or {}
    parts.append(_cards("Devices", [("Total", devs.get("total", len(tree))),
                                    *sorted((devs.get("by_status") or {}).items())]))
    vals = summary.get("validations") or {}
    if val is not None:
        parts.append(_cards("Validation results", [("Total", vals.get("total", 0)),
                                                   *sorted((vals.get("by_status") or {}).items())]))
    chs = summary.get("changes") or {}
    if comp is not None:
        parts.append(_cards("Changes (PRE to POST)", [
            ("Total", chs.get("total", 0)), ("Expected", chs.get("expected", 0)),
            *sorted((chs.get("by_scope") or {}).items())]))
    parts.append(_cards("Collection", [("Errors", summary.get("collection_errors", 0))]))

    parts.append("<h2>Activity tree</h2>")
    parts.append(_toolbar(tree))
    parts.append("".join(_device(d) for d in tree) or '<p class="meta">no devices</p>')

    parts.append("<h2>Snapshots</h2><table>")
    parts.append(_snap_line("PRE", snaps.get("pre")) + _snap_line("POST", snaps.get("post")))
    parts.append("</table>")
    integ = report.get("integrity") or {}
    if any(integ.values()):
        parts.append("<h2>Snapshot integrity</h2>")
        parts.append(_table(["Snapshot", "OK", "Signed", "Errors", "Warnings"], (
            (side, i.get("ok"), i.get("signed"), "; ".join(i.get("errors") or []),
             "; ".join(i.get("warnings") or [])) for side, i in integ.items() if i)))

    parts.append("<h2>Devices</h2>")
    parts.append(_table(
        ["Device", "OS", "PRE", "PRE items", "POST", "POST items", "Error"],
        ([d.get("device"), d.get("os"), d.get("pre_status"), d.get("pre_items"),
          d.get("post_status"), d.get("post_items"), d.get("post_error") or d.get("pre_error")]
         for d in report.get("devices") or []), status_cols=(2, 4)))

    health = report.get("health") or {}
    if health.get("devices"):
        parts.append(f"<h2>Network health (POST) {badge(health.get('status'))}</h2>")
        parts.append('<div class="meta">Informational: computed from the data in the POST '
                     "snapshot; it does not change the activity status. Missing data is "
                     "UNKNOWN; NOT_ASSESSED checks have no data source.</div>")
        parts.append(_table(["Device", "Health", "Score", "Coverage", "Critical failures"], (
            (d.get("device"), d.get("status"), d.get("score"),
             "-" if d.get("coverage") is None else f"{d.get('coverage')}%",
             ", ".join(d.get("critical_failed") or []) or "-")
            for d in health["devices"]), status_cols=(1,)))

    if val is not None:
        results = sorted(val.get("results") or [], key=lambda r: (
            r.get("status") in ("PASS", "SKIP", "EXPECTED"), r.get("device", ""),
            r.get("feature", "")))
        parts.append(f"<h2>Validation {badge(val.get('status'))}</h2>")
        if cov:
            parts.append(_table(
                ["Total rules", "Required", "Executed", "Passed", "Failed", "Skipped",
                 "Unmatched", "Missing data", "Required coverage"],
                [[cov.get("total_rules"), cov.get("required_rules"), cov.get("executed"),
                  cov.get("passed"), cov.get("failed"), cov.get("skipped"),
                  cov.get("unmatched"), cov.get("missing_data"),
                  f"{cov.get('required_coverage')}%"]]))
        parts.append(_table(
            ["Result", "Device", "Feature", "Check", "Path", "PRE", "POST", "Detail"],
            ([r.get("status"), r.get("device"), r.get("feature"), r.get("check"),
              r.get("path"), r.get("pre"), r.get("post"), r.get("message")] for r in results),
            status_cols=(0,), mono_cols=(4, 5, 6)))

    if comp is not None:
        parts.append(f"<h2>Changes {badge(comp.get('status'))}</h2>")
        parts.append(_table(
            ["Device", "Scope", "Name", "Kind", "Path", "Before", "After"],
            ([c.get("device"), c.get("scope"), c.get("name"), c.get("kind"), c.get("path"),
              c.get("before"), c.get("after")] for c in comp.get("changes") or []),
            mono_cols=(4, 5, 6)))
        parts.append("<h2>Not compared</h2>")
        parts.append(_table(
            ["Status", "Device", "Item", "Side", "Detail"],
            ([i.get("status"), i.get("device"), i.get("name"), i.get("side"), i.get("message")]
             for i in comp.get("issues") or []), status_cols=(0,)))
        if comp.get("warnings"):
            parts.append("<h2>Warnings</h2><ul>" + "".join(
                f"<li>{_e(w)}</li>" for w in comp["warnings"]) + "</ul>")
    parts.append(f"<script>{_JS}</script>")
    parts.append("</body></html>")
    return "\n".join(parts)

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

from .model import _side_by_side

_STATUS_CLASS = {
    "PASS": "ok", "SUCCESS": "ok", "SKIP": "muted", "COLLECTED": "muted",
    "NOT_APPLICABLE": "muted", "NOT_ASSESSED": "muted", "EXPECTED": "exp",
    "WARNING": "orng", "CHANGE": "warn", "PARTIAL": "warn", "UNSUPPORTED": "warn",
    "UNVERIFIED": "muted", "VERIFIED": "ok", "PARTIALLY_VERIFIED": "warn", "MISMATCH": "bad",
    "INFO": "muted", "CRITICAL": "bad",
    "UNKNOWN": "warn", "FAIL": "bad", "ERROR": "bad",
    "PARSED": "ok", "VALID_EMPTY": "ok", "PARTIALLY_PARSED": "warn", "NO_PARSER": "muted",
    "PARSE_ERROR": "bad", "RAW_ONLY": "muted", "NOT_EVALUATED": "muted", "TIMEOUT": "bad",
    "COMMAND_ERROR": "bad", "AUTH_ERROR": "bad", "CONNECTION_ERROR": "bad",
}
_PROBLEM = ("FAIL", "ERROR", "PARTIAL", "UNSUPPORTED", "UNKNOWN")

_CSS = """
:root{--bg:#fff;--fg:#1f2328;--muted:#59636e;--line:#d0d7de;--head:#f6f8fa;--card:#fff;
--ok-bg:#dafbe1;--ok:#116329;--warn-bg:#fff8c5;--warn:#7d4e00;--bad-bg:#ffebe9;--bad:#a40e26;
--exp-bg:#ddf4ff;--exp:#0a5d8f;--mu-bg:#eaeef2;--or-bg:#ffe2c2;--or:#953800;--ins:#e6ffec;--del:#ffebe9;--rep:#fff8c5}
html[data-theme=dark]{--bg:#0d1117;--fg:#e6edf3;--muted:#9198a1;--line:#30363d;--head:#161b22;
--card:#161b22;--ok-bg:#12361f;--ok:#7ee787;--warn-bg:#3b2e00;--warn:#e3b341;--bad-bg:#4a1219;
--bad:#ff7b72;--exp-bg:#0c2d48;--exp:#79c0ff;--mu-bg:#21262d;--ins:#12361f;--del:#4a1219;
--rep:#3b2e00;--or-bg:#4a2a0a;--or:#ffa657}
@media (prefers-color-scheme:dark){html:not([data-theme=light]){--bg:#0d1117;--fg:#e6edf3;
--muted:#9198a1;--line:#30363d;--head:#161b22;--card:#161b22;--ok-bg:#12361f;--ok:#7ee787;
--warn-bg:#3b2e00;--warn:#e3b341;--bad-bg:#4a1219;--bad:#ff7b72;--exp-bg:#0c2d48;--exp:#79c0ff;
--mu-bg:#21262d;--ins:#12361f;--del:#4a1219;--rep:#3b2e00;--or-bg:#4a2a0a;--or:#ffa657}}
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
.bad{background:var(--bad-bg);color:var(--bad)}.orng{background:var(--or-bg);color:var(--or)}
details.sec{margin-left:0;border:1px solid var(--line);border-radius:6px;padding:4px 10px}
.muted{background:var(--mu-bg);color:var(--muted)}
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
function afl(){var dv=val('af-device'),sc=val('af-section'),rs=val('af-result'),
sv=val('af-severity'),ch=d.getElementById('af-changed');ch=ch&&ch.checked;
q('tr.af').forEach(function(r){var ok=(!dv||r.getAttribute('data-device')===dv)&&
(!sc||r.getAttribute('data-section')===sc)&&(!rs||r.getAttribute('data-status')===rs)&&
(!sv||r.getAttribute('data-severity')===sv)&&(!ch||r.getAttribute('data-changed')==='1');
r.hidden=!ok;});q('details.sec').forEach(function(x){var rows=q('tr.af',x);
if(!rows.length)return;var vis=rows.some(function(r){return !r.hidden;});
x.hidden=!vis&&!!(dv||sc||rs||sv||ch);if(vis&&(dv||sc||rs||sv||ch))x.open=true;});}
['af-device','af-section','af-result','af-severity','af-changed'].forEach(function(id){
var e=d.getElementById(id);if(e){e.addEventListener('input',afl);
e.addEventListener('change',afl);}});
function ccf(){var dv=val('cc-device'),cm=val('cc-command').toLowerCase(),be=val('cc-backend'),
ps=val('cc-pstatus'),cs=val('cc-cstatus'),qk=val('cc-quick'),ch=d.getElementById('cc-changed');
ch=ch&&ch.checked;
q('details.cmd').forEach(function(x){var ok=(!dv||x.getAttribute('data-device')===dv)&&
(!cm||x.getAttribute('data-command').indexOf(cm)>=0)&&(!be||(' '+x.getAttribute(
'data-backends')+' ').indexOf(' '+be+' ')>=0)&&(!ps||(' '+x.getAttribute('data-pstatus')+' ')
.indexOf(' '+ps+' ')>=0)&&(!cs||x.getAttribute('data-cstatus')===cs)&&(!ch||x.getAttribute(
'data-changed')==='1')&&(!qk||(' '+x.getAttribute('data-quick')+' ').indexOf(' '+qk+' ')>=0);
x.hidden=!ok;});q('details.ccdev').forEach(function(x){
var vis=q('details.cmd',x).some(function(c){return !c.hidden;});x.hidden=!vis;});}
['cc-device','cc-command','cc-backend','cc-pstatus','cc-cstatus','cc-changed','cc-quick'].forEach(
function(id){var e=d.getElementById(id);if(e){e.addEventListener('input',ccf);
e.addEventListener('change',ccf);}});
function ccall(o){q('details.ccdev, details.ccdev details').forEach(function(x){x.open=o;});}
var ce=d.getElementById('cc-expand'),cc=d.getElementById('cc-collapse');
if(ce)ce.addEventListener('click',function(){ccall(true);});
if(cc)cc.addEventListener('click',function(){ccall(false);});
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
    order = ["COLLECTED", "NOT_APPLICABLE", "INFO", "PASS", "SKIP", "EXPECTED", "UNSUPPORTED",
             "CHANGE", "WARNING", "UNVERIFIED", "PARTIAL", "FAIL", "ERROR"]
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
# Network assurance (semantic comparison, enterprise sections)
# --------------------------------------------------------------------------- #
_CHANGED = ("CHANGE", "WARNING", "FAIL")


def _af_rows(headers: Sequence[str], rows: Iterable[tuple[Mapping[str, str], Sequence[Any]]],
             status_cols: Sequence[int] = (0,), mono_cols: Sequence[int] = ()) -> str:
    """A table whose rows the assurance filters can hide (data-* attributes)."""
    out = ["<table><thead><tr>", *(f"<th>{_e(h)}</th>" for h in headers), "</tr></thead><tbody>"]
    n = 0
    for attrs, row in rows:
        n += 1
        data = " ".join(f'data-{_e(k)}="{_e(v)}"' for k, v in attrs.items())
        cells = []
        for i, value in enumerate(row):
            if i in status_cols:
                cells.append(f"<td>{badge(value)}</td>")
            elif i in mono_cols:
                cells.append(f'<td class="mono">{_e(value)}</td>')
            else:
                cells.append(f"<td>{_e(value)}</td>")
        out.append(f'<tr class="af" {data}>' + "".join(cells) + "</tr>")
    if not n:
        out.append(f'<tr><td colspan="{len(headers)}" class="meta">none</td></tr>')
    out.append("</tbody></table>")
    return "".join(out)


def _sec(sec_id: str, title: str, status: str, body: str, sub: str = "") -> str:
    return (f'<details class="sec" data-section="{_e(sec_id)}"><summary><b>{_e(title)}</b> '
            f'{badge(status)}{f"<span class=sub>{_e(sub)}</span>" if sub else ""}</summary>'
            f"{body}</details>")


def _assurance_toolbar(a: Mapping[str, Any]) -> str:
    devices = sorted({str(d["device"]) for d in a.get("devices") or []})

    def select(id_: str, label: str, values: Sequence[tuple[str, str]]) -> str:
        opts = "".join(f'<option value="{_e(v)}">{_e(t)}</option>' for v, t in values)
        return f'<select id="{id_}" aria-label="{_e(label)}">{opts}</select>'

    return ('<div class="toolbar js-only" hidden>'
            + select("af-device", "Device", [("", "All devices"), *((d, d) for d in devices)])
            + select("af-section", "Feature", [("", "All features"), *(
                (s["id"], s["title"]) for s in a.get("sections") or [])])
            + select("af-result", "Result", [("", "All results"), *((r, r) for r in (
                "FAIL", "UNVERIFIED", "WARNING", "CHANGE", "PASS", "NOT_APPLICABLE"))])
            + select("af-severity", "Severity", [("", "All severities"), *((v, v) for v in (
                "critical", "major", "minor", "info"))])
            + '<label><input id="af-changed" type="checkbox"> Changed objects only</label>'
            "</div>")


def _assurance(report: Mapping[str, Any]) -> list[str]:
    a = report.get("assurance")
    if not a:
        return []
    parts = [f"<h2>Network assurance {badge(a.get('status'))}</h2>",
             '<div class="meta">Semantic PRE/POST comparison: identity verification, '
             "operational rules and counter deltas. UNVERIFIED means the evidence was not "
             "enough to decide; it is never shown as PASS.</div>",
             _cards("Results", sorted((k, v) for k, v in (a.get("counts") or {}).items() if v)),
             _assurance_toolbar(a)]
    findings = a.get("findings") or []
    features = a.get("features") or []

    def frows(sec: str) -> list[tuple[dict[str, str], list[Any]]]:
        return [({"device": f["device"], "section": sec, "status": f["status"],
                  "severity": f["severity"], "changed": "1" if f["status"] in _CHANGED
                  else "0"},
                 [f["status"], f["severity"], f["device"], f["feature"], f.get("object"),
                  f.get("message"), f.get("pre"), f.get("post")])
                for f in findings if f["section"] == sec]

    # device identity
    id_rows = []
    for d in a.get("devices") or []:
        ident = d.get("identity") or {}
        st = str(ident.get("status") or "UNVERIFIED")
        id_rows.append(({"device": d["device"], "section": "identity", "status": st,
                         "severity": "critical" if st == "MISMATCH" else "info",
                         "changed": "1" if ident.get("findings") else "0"},
                        [st, d["device"], "; ".join(
                            str(f.get("code") if isinstance(f, Mapping) else f)
                            for f in ident.get("findings") or []) or "-",
                         "yes" if ident.get("accepted_by_policy") else "no",
                         "yes" if d.get("reloaded") else "no" if d.get("reloaded") is False
                         else "unknown", d.get("elapsed")]))
    parts.append(_sec("identity", "Device identity", _worst_status(
        "FAIL" if r[0]["status"] == "MISMATCH" else "PASS" for r in id_rows) if id_rows
        else "COLLECTED",
        _af_rows(["Identity", "Device", "Findings", "Accepted by policy", "Reload detected",
                  "Seconds PRE to POST"], id_rows)
        + _af_rows(["Result", "Severity", "Device", "Feature", "Object", "Finding", "PRE",
                    "POST"], frows("identity"), mono_cols=(6, 7))))

    # collection summary
    coll = report.get("collection") or {}
    crow = []
    for side, c in coll.items():
        for st, n in sorted((c.get("command_statuses") or {}).items()):
            crow.append((side.upper(), st, n))
        for dev, counts in sorted((c.get("plans") or {}).items()):
            crow.append((side.upper(), f"plan {dev}", ", ".join(
                f"{k} {v}" for k, v in sorted(counts.items()))))
    parts.append(_sec("collection", "Collection summary", "COLLECTED",
                      _table(["Snapshot", "Command status / plan", "Count"], crow)))

    val = report.get("validation")
    vbody = ('<div class="meta">See the Validation section below.</div>' if val else
             '<div class="meta">no validation rules were run</div>')
    parts.append(_sec("validation", "Validation summary",
                      str((val or {}).get("status") or "COLLECTED"), vbody))

    for sec_id, title in (("interfaces", "Interfaces"), ("stp", "STP"),
                          ("etherchannel", "EtherChannel"), ("vlan", "VLAN"),
                          ("routing", "Routing"), ("bgp", "BGP"), ("ospf", "OSPF"),
                          ("cdp", "CDP"), ("lldp", "LLDP"), ("hardware", "Hardware"),
                          ("environment", "Environment"), ("security", "Security"),
                          ("system", "System"), ("other", "Other")):
        feats = [f for f in features if f["section"] == sec_id]
        if not feats and sec_id in ("system", "other"):
            continue
        status = _worst_status([f["status"] for f in feats]) if feats else "NOT_APPLICABLE"
        body = _af_rows(["Result", "Device", "Feature", "Method", "Findings", "Note"],
                        [({"device": f["device"], "section": sec_id, "status": f["status"],
                           "severity": "info", "changed": "1" if f["findings"] else "0"},
                          [f["status"], f["device"], f["feature"], f.get("method"),
                           f["findings"], f.get("note")]) for f in feats])
        body += _af_rows(["Result", "Severity", "Device", "Feature", "Object", "Finding", "PRE",
                          "POST"], frows(sec_id), mono_cols=(6, 7))
        parts.append(_sec(sec_id, title, status, body, f"{len(feats)} model(s)"))

    counters = a.get("counters") or []
    parts.append(_sec("counters", "Counter deltas", _worst_status(
        [str(c.get("result")) for c in counters]) if counters else "PASS",
        '<div class="meta">Only counters that changed state are listed; a counter that '
        "decreased is a reset/reboot/rollover, never an improvement.</div>"
        + _af_rows(["Result", "Device", "Interface", "Counter", "PRE", "POST", "Delta",
                    "Rate/s", "Threshold", "Condition", "Note"],
                   [({"device": c.get("device"), "section": "counters",
                      "status": str(c.get("result")), "severity": c.get("severity", "info"),
                      "changed": "1"},
                     [c.get("result"), c.get("device"), c.get("interface"), c.get("counter"),
                      c.get("pre"), c.get("post"), c.get("delta"), c.get("rate"),
                      c.get("threshold"), c.get("condition"), c.get("note")])
                    for c in counters])
        + _af_rows(["Result", "Severity", "Device", "Feature", "Object", "Finding", "PRE",
                    "POST"], frows("counters"), mono_cols=(6, 7)),
        f"{len(counters)} counter(s) flagged"))

    health = report.get("health") or {}
    hrows = []
    for d in health.get("devices") or []:
        for c in d.get("checks") or []:
            st = str(c.get("status"))
            hrows.append(({"device": d.get("device"), "section": "health", "status": st,
                           "severity": "critical" if c.get("severity") == "critical" and
                           st == "FAIL" else "major" if st in ("FAIL", "WARNING") else "info",
                           "changed": "0"},
                          [st, d.get("device"), c.get("check"), c.get("category"),
                           c.get("message")]))
    parts.append(_sec("health", "Health checks", str(health.get("status") or "COLLECTED"),
                      _af_rows(["Result", "Device", "Check", "Category", "Detail"], hrows)))

    comp = report.get("comparison") or {}
    cfg = [c for c in comp.get("changes") or [] if c.get("scope") == "config"]
    parts.append(_sec("config", "Configuration changes", "CHANGE" if cfg else "PASS",
                      _table(["Device", "Kind", "Path", "Before", "After"],
                             ([c.get("device"), c.get("kind"), c.get("path"), c.get("before"),
                               c.get("after")] for c in cfg), mono_cols=(2, 3, 4)),
                      f"{len(cfg)} line change(s)"))
    parts.append(_sec("raw", "RAW evidence", "COLLECTED",
                      '<div class="meta">RAW outputs are in the activity tree (RAW Commands of '
                      "each device), shown as escaped text. The running configuration is kept "
                      "only as the backup, with secrets masked.</div>"))

    pc = report.get("parser_coverage") or {}
    prow = []
    for dev, info in sorted((pc.get("devices") or {}).items()):
        if isinstance(info, Mapping):
            cnt = info.get("counts") or {}
            prow.append([dev, info.get("platform")] + [cnt.get(k, 0) for k in (
                "executed", "unsupported", "failed", "parse_parsed", "parse_partially_parsed",
                "parse_no_parser", "parse_parse_error", "parse_raw_only", "parse_valid_empty")]
                + [f"{info.get('parse_coverage')}%" if info.get("parse_coverage") is not None
                   else "-"])
    parts.append(_sec("coverage", "Parser coverage", "COLLECTED",
                      '<div class="meta">Unsupported commands (rejected by the device) are '
                      "counted apart from parse errors.</div>"
                      + _table(["Device", "Platform", "Executed", "Unsupported", "Failed",
                                "Parsed", "Partial", "No parser", "Parse error", "RAW only",
                                "Valid empty", "Parse coverage"], prow)))
    unsup = [u for c in coll.values() for u in c.get("unsupported") or []]
    parts.append(_sec("unsupported", "Unsupported commands",
                      "UNSUPPORTED" if unsup else "PASS",
                      _table(["Device", "Command", "Status"],
                             ([u.get("device"), u.get("command"), u.get("status")]
                              for u in unsup), status_cols=(2,)),
                      f"{len(unsup)} command(s)"))
    unv = a.get("unverified") or []
    parts.append(_sec("unverified", "Unverified results", "UNVERIFIED" if unv else "PASS",
                      _af_rows(["Result", "Device", "Feature", "Note"],
                               [({"device": f["device"], "section": f["section"],
                                  "status": f["status"], "severity": "major", "changed": "0"},
                                 [f["status"], f["device"], f["feature"], f.get("note")])
                                for f in unv]),
                      f"{len(unv)} model(s)"))
    return parts


# --------------------------------------------------------------------------- #
# Page
# --------------------------------------------------------------------------- #
def _command_section(report: Mapping[str, Any]) -> list[str]:
    """0.3.2: results per device and command with collapsible evidence."""
    cc = report.get("command_comparison") or {}
    results = cc.get("results") or []
    if not results:
        return []
    out = [f"<h2>Command comparison {badge(cc.get('status'))}</h2>",
           '<div class="meta">Structured comparison first (objects matched by their '
           "operational key), RAW comparison as fallback. RAW-only results are never "
           "semantically validated (UNVERIFIED validation). Device output is HTML-escaped "
           "and secrets are masked.</div>"]
    counts = cc.get("counts") or {}
    out.append(_cards("Commands", [("Total", len(results)), *sorted(counts.items())]))
    out.append(_cards("Method", sorted((cc.get("methods") or {}).items())))

    def opts(values: Iterable[str]) -> str:
        return "".join(f'<option value="{_e(v)}">{_e(v)}</option>' for v in sorted(set(values)))

    devices = [r.get("device") or "" for r in results]
    backends = [b for r in results for b in r.get("backends") or []]
    pstat = [str(((r.get("parser") or {}).get(sd) or {}).get("status") or "NONE")
             for r in results for sd in ("pre", "post")]
    cstat = [r.get("status") or "" for r in results]
    out.append(
        '<div class="toolbar js-only" hidden>'
        f'<select id="cc-device"><option value="">all devices</option>{opts(devices)}</select>'
        '<input id="cc-command" placeholder="filter command">'
        f'<select id="cc-backend"><option value="">any backend</option>{opts(backends)}'
        "</select>"
        f'<select id="cc-pstatus"><option value="">any parser status</option>{opts(pstat)}'
        "</select>"
        f'<select id="cc-cstatus"><option value="">any comparison status</option>'
        f"{opts(cstat)}</select>"
        '<label><input type="checkbox" id="cc-changed"> changed objects only</label>'
        '<select id="cc-quick" aria-label="Quick filter"><option value="">no quick filter'
        '</option><option value="changed">changed only</option><option value="failed">'
        'failed only</option><option value="missing">missing evidence only</option>'
        '<option value="parser">parser failures only</option></select>'
        '<button type="button" id="cc-expand">expand all</button>'
        '<button type="button" id="cc-collapse">collapse all</button></div>')
    by_dev: dict[str, list[Mapping[str, Any]]] = {}
    for r in results:
        by_dev.setdefault(str(r.get("device")), []).append(r)
    for dev, rs in by_dev.items():
        statuses = [str(r.get("status")) for r in rs]
        worst_s = max(statuses, key=lambda x: _CC_RANK.get(x, 0))
        body = []
        for r in rs:
            ex = r.get("execution") or {}
            par = r.get("parser") or {}
            pre_p, post_p = par.get("pre") or {}, par.get("post") or {}
            c = r.get("counts") or {}
            sub = (f"{r.get('method')} · +{c.get('added', 0)} -{c.get('removed', 0)} "
                   f"~{c.get('modified', 0)} ={c.get('unchanged', 0)}"
                   if r.get("method") == "STRUCTURED" else str(r.get("method")))
            changed = "1" if any((o.get("status") not in ("PASS",)) for o in
                                 r.get("objects") or []) or r.get("raw_diff") else "0"
            parts = [_node(str(ex.get("post") or "-"), "Command execution", _table(
                ["Side", "Execution status"], [("PRE", ex.get("pre")), ("POST", ex.get("post"))],
                status_cols=(1,)))]
            parts.append(_node(str(post_p.get("status") or "NO_PARSER"), "Parser information",
                               _table(["Side", "Status", "Parser", "Version", "Schema"], [
                                   ("PRE", pre_p.get("status"), pre_p.get("parser"),
                                    pre_p.get("parser_version"), pre_p.get("schema")),
                                   ("POST", post_p.get("status"), post_p.get("parser"),
                                    post_p.get("parser_version"), post_p.get("schema"))],
                                   status_cols=(1,), mono_cols=(2, 4))))
            rows = []
            for o in r.get("objects") or []:
                flds = o.get("fields") or [{}]
                for f in flds:
                    rows.append((o.get("status"), o.get("change"), o.get("key"),
                                 f.get("field", ""), _jsonish(f.get("before")),
                                 _jsonish(f.get("after")), f.get("significance", ""),
                                 f.get("note") or o.get("note") or ""))
            diff_html = _table(["Status", "Change", "Object", "Field", "PRE", "POST",
                                "Significance", "Note"], rows, status_cols=(0,),
                               mono_cols=(2, 4, 5)) if r.get("method") == "STRUCTURED" else ""
            if r.get("raw_diff"):
                diff_html += _unified("\n".join(r["raw_diff"]))
            parts.append(_node(str(r.get("status")), "Structured differences"
                               if r.get("method") == "STRUCTURED" else "Differences",
                               diff_html or '<div class="meta">no differences</div>'))
            parts.append(_node(str(r.get("validation_status")), "Validation results", _table(
                ["Validation", "Reasons", "Warnings"], [(r.get("validation_status"),
                                                         "; ".join(r.get("reasons") or []),
                                                         "; ".join(r.get("warnings") or []))],
                status_cols=(0,))))
            for label, key in (("PRE RAW", "pre_raw"), ("POST RAW", "post_raw"),
                               ("PRE Parsed", "pre_parsed"), ("POST Parsed", "post_parsed")):
                text = r.get(key)
                note = r.get(f"{key}_note")
                inner = f"<pre>{_e(text)}</pre>" if text is not None else \
                    f'<div class="meta">{_e(note or "not available")}</div>'
                parts.append(f"<details><summary>{_e(label)}</summary>{inner}</details>")
            if r.get("pre_raw") is not None or r.get("post_raw") is not None:
                parts.append("<details><summary>PRE / POST RAW side by side</summary>"
                             + _sbs(_side_by_side(str(r.get("pre_raw") or ""),
                                                  str(r.get("post_raw") or "")))
                             + "</details>")
            quick = _quick_tags(r, changed == "1")
            pst = " ".join(sorted({str(pre_p.get("status") or "NONE"),
                                   str(post_p.get("status") or "NONE")}))
            body.append(
                f'<details class="cmd" data-device="{_e(dev)}" '
                f'data-command="{_e(str(r.get("command")).lower())}" '
                f'data-backends="{_e(" ".join(r.get("backends") or []))}" '
                f'data-pstatus="{_e(pst)}" data-cstatus="{_e(r.get("status"))}" '
                f'data-changed="{changed}" data-quick="{_e(quick)}">'
                f'<summary>{_e(r.get("command"))} '
                f'{badge(r.get("status"))}<span class=sub>{_e(sub)}</span></summary>'
                + "".join(parts) + "</details>")
        out.append(f'<details class="dev ccdev" open><summary><b>{_e(dev)}</b> '
                   f"{badge(worst_s)}<span class=sub>{len(rs)} command(s)</span></summary>"
                   + "".join(body) + "</details>")
    return out


_PARSER_FAILURES = frozenset({"PARSE_ERROR", "PARTIALLY_PARSED", "NO_PARSER"})
_EXEC_OK = frozenset({"SUCCESS", "COLLECTED", "OK", "PASS", "REUSED"})


def _quick_tags(r: Mapping[str, Any], changed: bool) -> str:
    """Space-separated tags for the quick filter: changed, failed, missing, parser."""
    tags = ["changed"] if changed else []
    if r.get("status") == "FAIL" or r.get("validation_status") == "FAIL":
        tags.append("failed")
    ex = r.get("execution") or {}
    if any(str(ex.get(sd) or "MISSING").upper() not in _EXEC_OK for sd in ("pre", "post")) \
            or r.get("pre_raw") is None or r.get("post_raw") is None:
        tags.append("missing")
    par = r.get("parser") or {}
    if any(str((par.get(sd) or {}).get("status") or "") in _PARSER_FAILURES
           for sd in ("pre", "post")):
        tags.append("parser")
    return " ".join(tags)


_CC_RANK = {"NOT_APPLICABLE": 0, "PASS": 1, "CHANGE": 2, "WARNING": 3, "UNVERIFIED": 4,
            "FAIL": 5}


def _jsonish(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    import json

    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _parser_coverage_section(report: Mapping[str, Any]) -> list[str]:
    pc = report.get("parser_coverage") or {}
    sm = pc.get("summary")
    if not sm:
        return []
    out = ["<h2>Parser coverage</h2>",
           f'<div class="meta">{_e(sm.get("formula"))}</div>',
           _cards("Collections", [("Requested", sm.get("total_requested")),
                                  ("Collected", sm.get("successful_collections")),
                                  ("Failed", sm.get("failed_collections")),
                                  ("Unsupported", sm.get("unsupported"))]),
           _cards("Parsing", [("Parsed", sm.get("parsed")), ("Valid empty", sm.get("valid_empty")),
                              ("Partial", sm.get("partially_parsed")),
                              ("RAW only", sm.get("raw_only")), ("No parser", sm.get("no_parser")),
                              ("Parse errors", sm.get("parse_errors")),
                              ("Coverage %", sm.get("parser_coverage"))])]
    if pc.get("by_command"):
        out.append(_table(["Command", "Parsed", "Valid empty", "Partial", "No parser",
                           "Parse error", "RAW only", "Unsupported", "Coverage %"],
                          ((c, v.get("PARSED", 0), v.get("VALID_EMPTY", 0),
                            v.get("PARTIALLY_PARSED", 0), v.get("NO_PARSER", 0),
                            v.get("PARSE_ERROR", 0), v.get("RAW_ONLY", 0),
                            v.get("unsupported", 0) + v.get("UNSUPPORTED", 0),
                            "-" if v.get("coverage") is None else v.get("coverage"))
                           for c, v in pc["by_command"].items())))
    if pc.get("by_backend"):
        out.append(_table(["Backend", "Parsed outputs"], sorted(pc["by_backend"].items())))
    if pc.get("by_model"):
        out.append(_table(["Hardware model", "Coverage %"],
                          ((m, v.get("coverage")) for m, v in pc["by_model"].items())))
    return out


def _snap_line(label: str, info: Mapping[str, Any] | None) -> str:
    if not info:
        return f"<tr><th>{_e(label)}</th><td colspan=\"3\">-</td></tr>"
    return (f"<tr><th>{_e(label)}</th><td>{badge(info.get('status'))}</td>"
            f"<td>{_e(info.get('taken_at'))}</td><td class=\"mono\">{_e(info.get('path'))}"
            f"<br>{_e(info.get('snapshot_id'))}</td></tr>")


def render_legacy_html(report: Mapping[str, Any]) -> str:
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
                 ("Network assurance (semantic)", badge(report.get("assurance_status"))
                  if report.get("assurance_status") else "no PRE/POST comparison"),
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

    parts.extend(_assurance(report))
    parts.extend(_command_section(report))
    parts.extend(_parser_coverage_section(report))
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

def render_html(report: Mapping[str, Any]) -> str:
    """Use the paginated enterprise workspace for snapshot comparisons."""
    if (report.get("snapshots") or {}).get("pre") and report.get("comparison") is not None:
        from .enterprise import render_enterprise_html
        return render_enterprise_html(report)
    return render_legacy_html(report)

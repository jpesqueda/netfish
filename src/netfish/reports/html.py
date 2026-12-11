"""Self-contained HTML report.

One file, no JavaScript, no external resources (CSS inline), every value
escaped, and a Content-Security-Policy that forbids scripts and remote loads, so
a report can be mailed or attached to a change ticket safely.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from html import escape
from typing import Any

_STATUS_CLASS = {
    "PASS": "ok", "SUCCESS": "ok", "EXPECTED": "ok", "SKIP": "muted",
    "WARNING": "warn", "CHANGE": "warn", "PARTIAL": "warn", "UNSUPPORTED": "warn",
    "FAIL": "bad", "ERROR": "bad",
}

_CSS = """
body{font-family:Segoe UI,Helvetica,Arial,sans-serif;margin:24px;color:#1f2328;background:#fff}
h1{font-size:22px;margin:0 0 4px}
h2{font-size:17px;margin:28px 0 8px;border-bottom:1px solid #d0d7de;
padding-bottom:4px}.meta{color:#59636e;font-size:13px}
table{border-collapse:collapse;width:100%;font-size:13px;margin-top:6px}
th,td{border:1px solid #d0d7de;padding:4px 8px;text-align:left;vertical-align:top}
th{background:#f6f8fa}td.mono{font-family:Consolas,Menlo,monospace;white-space:pre-wrap;
word-break:break-all}.badge{display:inline-block;padding:1px 8px;border-radius:10px;font-weight:600;
font-size:12px}.ok{background:#dafbe1;color:#116329}.warn{background:#fff8c5;color:#7d4e00}
.bad{background:#ffebe9;color:#a40e26}.muted{background:#eaeef2;color:#59636e}
.big{font-size:16px;padding:3px 14px}.cards{display:flex;gap:12px;flex-wrap:wrap;margin-top:12px}
.card{border:1px solid #d0d7de;border-radius:6px;padding:8px 14px;min-width:120px}
.card b{display:block;font-size:20px}
@media print{body{margin:0}h2{page-break-after:avoid}}
"""


def _e(value: Any) -> str:
    return escape("" if value is None else str(value), quote=True)


def badge(status: Any, big: bool = False) -> str:
    cls = _STATUS_CLASS.get(str(status), "muted")
    return f'<span class="badge {cls}{" big" if big else ""}">{_e(status)}</span>'


def _table(headers: Sequence[str], rows: Iterable[Sequence[Any]],
           status_cols: Sequence[int] = (), mono_cols: Sequence[int] = ()) -> str:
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
        out.append("<tr>" + "".join(cells) + "</tr>")
    if not n:
        out.append(f'<tr><td colspan="{len(headers)}" class="meta">none</td></tr>')
    out.append("</tbody></table>")
    return "".join(out)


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
    parts = [
        "<!DOCTYPE html>",
        '<html lang="en"><head><meta charset="utf-8">',
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
        "style-src 'unsafe-inline'; img-src data:\">",
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{_e(report.get('title'))}</title><style>{_CSS}</style></head><body>",
        f"<h1>{_e(report.get('title'))} {badge(report.get('status'), big=True)}</h1>",
        f'<div class="meta">Generated {_e(report.get("generated_at"))} by netfish '
        f'{_e(report.get("netfish_version"))} · exit code {_e(report.get("exit_code"))}</div>',
    ]
    cards: list[tuple[str, Any]] = [("Devices", len(report.get("devices") or []))]
    if comp is not None:
        cards += [("Changes", len(comp.get("changes") or [])),
                  ("Not compared", len(comp.get("issues") or []))]
    if val is not None:
        counts = val.get("counts") or {}
        cards += [(k.title(), v) for k, v in counts.items() if v]
    parts.append('<div class="cards">' + "".join(
        f'<div class="card"><b>{_e(v)}</b>{_e(k)}</div>' for k, v in cards) + "</div>")

    parts.append("<h2>Snapshots</h2><table>")
    parts.append(_snap_line("PRE", snaps.get("pre")) + _snap_line("POST", snaps.get("post")))
    parts.append("</table>")

    parts.append("<h2>Devices</h2>")
    parts.append(_table(
        ["Device", "OS", "PRE", "PRE items", "POST", "POST items", "Error"],
        ([d.get("device"), d.get("os"), d.get("pre_status"), d.get("pre_items"),
          d.get("post_status"), d.get("post_items"), d.get("post_error") or d.get("pre_error")]
         for d in report.get("devices") or []), status_cols=(2, 4)))

    if val is not None:
        results = sorted(val.get("results") or [], key=lambda r: (
            r.get("status") in ("PASS", "SKIP", "EXPECTED"), r.get("device", ""),
            r.get("feature", "")))
        parts.append(f"<h2>Validation {badge(val.get('status'))}</h2>")
        cov = val.get("coverage")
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
    parts.append("</body></html>")
    return "\n".join(parts)

"""Excel workbook (needs the optional ``openpyxl``: ``pip install netfish[excel]``).

Cells that a spreadsheet would read as a formula (``=``, ``+``, ``-``, ``@``,
tab, CR) are written as text with a leading apostrophe, so a device output
like ``=HYPERLINK(...)`` can never run in the analyst's Excel.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ..exceptions import NetfishError

_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")
_MAX_CELL = 32_000  # Excel's limit is 32,767 characters


def require_openpyxl() -> Any:
    try:
        import openpyxl
    except ImportError as exc:
        raise NetfishError("Excel reports need openpyxl: pip install \"netfish[excel]\"") from exc
    return openpyxl


def safe_cell(value: Any) -> Any:
    """A value that is safe to put in a cell."""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

    text = ILLEGAL_CHARACTERS_RE.sub("?", str(value))
    if text.startswith(_FORMULA_START):
        text = "'" + text
    return text[:_MAX_CELL]


def _sheet(wb: Any, title: str, headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> None:
    from openpyxl.styles import Font, PatternFill

    ws = wb.create_sheet(title)
    ws.append([safe_cell(h) for h in headers])
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.fill = PatternFill("solid", fgColor="F6F8FA")
    for row in rows:
        ws.append([safe_cell(v) for v in row])
    ws.freeze_panes = "A2"
    if rows:
        ws.auto_filter.ref = ws.dimensions
    for i, h in enumerate(headers, start=1):
        width = max([len(str(h))] + [len(str(r[i - 1] or "")) for r in rows[:500]])
        ws.column_dimensions[ws.cell(1, i).column_letter].width = min(max(width + 2, 8), 60)


def write_xlsx(report: Mapping[str, Any], path: Path) -> None:
    openpyxl = require_openpyxl()
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    snaps = report.get("snapshots") or {}
    summary: list[Sequence[Any]] = [
        ("Title", report.get("title")), ("Status", report.get("status")),
        ("Assurance status", report.get("assurance_status")),
        ("Exit code", report.get("exit_code")), ("Change ID", report.get("change_id")),
        ("Generated", report.get("generated_at")),
        ("Netfish version", report.get("netfish_version"))]
    for side in ("pre", "post"):
        info = snaps.get(side) or {}
        summary += [(f"{side.upper()} snapshot", info.get("path")),
                    (f"{side.upper()} status", info.get("status")),
                    (f"{side.upper()} taken at", info.get("taken_at"))]
    _sheet(wb, "Summary", ("Field", "Value"), summary)
    _sheet(wb, "Devices", ("Device", "OS", "PRE", "PRE items", "POST", "POST items", "Error"),
           [(d.get("device"), d.get("os"), d.get("pre_status"), d.get("pre_items"),
             d.get("post_status"), d.get("post_items"),
             d.get("post_error") or d.get("pre_error")) for d in report.get("devices") or []])
    val = report.get("validation")
    if val is not None:
        _sheet(wb, "Validation",
               ("Result", "Device", "Feature", "Check", "Path", "PRE", "POST", "Detail"),
               [(r.get("status"), r.get("device"), r.get("feature"), r.get("check"),
                 r.get("path"), _flat(r.get("pre")), _flat(r.get("post")), r.get("message"))
                for r in val.get("results") or []])
        cov = val.get("coverage")
        if cov:
            _sheet(wb, "Coverage", ("Metric", "Value"),
                   [(k.replace("_", " ").capitalize(), v) for k, v in cov.items()
                    if not isinstance(v, (dict, list))]
                   + [(f"Reason {k}", v) for k, v in (cov.get("reasons") or {}).items()])
            _sheet(wb, "Rule coverage", ("Rule", "Feature", "Required", "Bucket", "Devices",
                                         "Reasons"),
                   [(r.get("name"), r.get("feature"), r.get("required"), r.get("bucket"),
                     r.get("devices"), ", ".join(r.get("reasons") or []))
                    for r in cov.get("rules") or []])
    comp = report.get("comparison")
    if comp is not None:
        _sheet(wb, "Changes", ("Device", "Scope", "Name", "Kind", "Path", "Before", "After"),
               [(c.get("device"), c.get("scope"), c.get("name"), c.get("kind"), c.get("path"),
                 c.get("before"), c.get("after")) for c in comp.get("changes") or []])
        _sheet(wb, "Not compared", ("Status", "Device", "Item", "Side", "Detail"),
               [(i.get("status"), i.get("device"), i.get("name"), i.get("side"),
                 i.get("message")) for i in comp.get("issues") or []])
    a = report.get("assurance")
    if a:
        _sheet(wb, "Assurance", ("Result", "Severity", "Device", "Section", "Feature", "Object",
                                 "Finding", "PRE", "POST", "Rule"),
               [(f.get("status"), f.get("severity"), f.get("device"), f.get("section"),
                 f.get("feature"), f.get("object"), f.get("message"), f.get("pre"),
                 f.get("post"), f.get("rule")) for f in a.get("findings") or []])
        _sheet(wb, "Assurance models", ("Result", "Device", "Section", "Feature", "Method",
                                        "Findings", "Note"),
               [(f.get("status"), f.get("device"), f.get("section"), f.get("feature"),
                 f.get("method"), f.get("findings"), f.get("note"))
                for f in a.get("features") or []])
        _sheet(wb, "Counter deltas", ("Result", "Device", "Interface", "Counter", "PRE", "POST",
                                      "Delta", "Rate/s", "Threshold", "Condition", "Note"),
               [(c.get("result"), c.get("device"), c.get("interface"), c.get("counter"),
                 c.get("pre"), c.get("post"), c.get("delta"), c.get("rate"),
                 c.get("threshold"), c.get("condition"), c.get("note"))
                for c in a.get("counters") or []])
    cc = report.get("command_comparison") or {}
    if cc.get("results"):
        _sheet(wb, "Command comparison", (
            "Device", "Command", "Status", "Method", "PRE execution", "POST execution",
            "PRE parser status", "POST parser status", "PRE parser", "POST parser", "Schema",
            "Validation", "Added", "Removed", "Modified", "Unchanged", "Reasons"),
            [(r.get("device"), r.get("command"), r.get("status"), r.get("method"),
              (r.get("execution") or {}).get("pre"), (r.get("execution") or {}).get("post"),
              ((r.get("parser") or {}).get("pre") or {}).get("status"),
              ((r.get("parser") or {}).get("post") or {}).get("status"),
              ((r.get("parser") or {}).get("pre") or {}).get("parser"),
              ((r.get("parser") or {}).get("post") or {}).get("parser"), r.get("schema"),
              r.get("validation_status"), (r.get("counts") or {}).get("added", 0),
              (r.get("counts") or {}).get("removed", 0),
              (r.get("counts") or {}).get("modified", 0),
              (r.get("counts") or {}).get("unchanged", 0), "; ".join(r.get("reasons") or []))
             for r in cc["results"]])
        _sheet(wb, "Object changes", ("Device", "Command", "Object", "Change", "Status",
                                      "Field", "PRE", "POST", "Significance", "Note"),
               [(r.get("device"), r.get("command"), o.get("key"), o.get("change"),
                 o.get("status"), f.get("field"), _flat(f.get("before")),
                 _flat(f.get("after")), f.get("significance"), f.get("note") or o.get("note"))
                for r in cc["results"] for o in r.get("objects") or []
                for f in (o.get("fields") or [{}])])
        _sheet(wb, "Configuration", ("Device", "Section", "Kind", "Change", "Status",
                                      "PRE", "POST", "Expected", "Note"),
               [(r.get("device"), x.get("key"), x.get("kind"), x.get("change"),
                 x.get("status"), "\n".join(x.get("removed") or []),
                 "\n".join(x.get("added") or []), x.get("expected"), x.get("note"))
                for r in cc["results"] for x in r.get("config") or []])
        _sheet(wb, "RAW differences", ("Device", "Command", "Line"),
               [(r.get("device"), r.get("command"), ln) for r in cc["results"]
                for ln in r.get("raw_diff") or []])
        _sheet(wb, "Command telemetry", ("Device", "Command", "Object", "Field",
                                         "PRE", "POST", "Delta", "Status", "Note"),
               [(r.get("device"), r.get("command"), t.get("object"), t.get("field"),
                 t.get("pre"), t.get("post"), t.get("delta"), t.get("status"), t.get("note"))
                for r in cc["results"] for t in r.get("telemetry") or []])
    pcs = (report.get("parser_coverage") or {}).get("summary")
    if pcs:
        _sheet(wb, "Coverage summary", ("Metric", "Value"),
               [(k.replace("_", " ").capitalize(), v) for k, v in pcs.items()])
    health = report.get("health") or {}
    if health.get("devices"):
        _sheet(wb, "Health", ("Result", "Device", "Check", "Category", "Severity", "Detail"),
               [(c.get("status"), d.get("device"), c.get("check"), c.get("category"),
                 c.get("severity"), c.get("message"))
                for d in health["devices"] for c in d.get("checks") or []])
    pc = report.get("parser_coverage") or {}
    if pc.get("devices"):
        _sheet(wb, "Parser coverage", ("Device", "Platform", "Metric", "Value"),
               [(dev, info.get("platform"), k, v) for dev, info in pc["devices"].items()
                for k, v in sorted((info.get("counts") or {}).items())])
    unsup = [u for c in (report.get("collection") or {}).values()
             for u in c.get("unsupported") or []]
    if unsup:
        _sheet(wb, "Unsupported commands", ("Device", "Command", "Status"),
               [(u.get("device"), u.get("command"), u.get("status")) for u in unsup])
    wb.save(path)


def _flat(value: Any) -> Any:
    if isinstance(value, (dict, list)):
        import json
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return value

"""Report model shared by every output format."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..exceptions import NetfishError
from ..redaction import RedactionMode, Sanitizer
from ..redaction import scrub as _scrub
from ..status import ExitCode, ResultStatus, worst_exit

if TYPE_CHECKING:
    from ..snapshot import ComparisonReport, Snapshot

R = ResultStatus
FORMATS = ("json", "html", "xlsx", "junit")
_CAPTURE_STATUS = {ExitCode.OK: R.PASS, ExitCode.INCOMPLETE: R.PARTIAL,
                   ExitCode.COLLECTION_FAILED: R.ERROR}
_EXIT = {R.PASS: ExitCode.OK, R.SKIP: ExitCode.OK, R.EXPECTED: ExitCode.OK,
         R.WARNING: ExitCode.OK, R.CHANGE: ExitCode.FAILED, R.FAIL: ExitCode.FAILED,
         R.PARTIAL: ExitCode.INCOMPLETE, R.UNSUPPORTED: ExitCode.INCOMPLETE,
         R.ERROR: ExitCode.COLLECTION_FAILED}


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def scrub(value: Any) -> Any:
    """Mask secrets in every string of a JSON-like structure."""
    return _scrub(value, "redacted")


def sanitizer_for(*snaps: Snapshot | None) -> Sanitizer:
    """A :class:`~netfish.redaction.Sanitizer` that knows the snapshots' names and serials."""
    hosts: set[str] = set()
    serials: set[str] = set()
    for snap in snaps:
        if snap is None:
            continue
        hosts.update(snap.devices)
        for ident in (snap.identities or {}).values():
            hosts.update(str(ident.get(k)) for k in ("hostname", "fqdn") if ident.get(k))
            if ident.get("serial_number"):
                serials.add(str(ident["serial_number"]))
        for feats in snap.features.values():
            plat = feats.get("platform") or {}
            if isinstance(plat, dict):
                if plat.get("hostname"):
                    hosts.add(str(plat["hostname"]))
                if plat.get("serial"):
                    serials.add(str(plat["serial"]))
    return Sanitizer(hostnames=hosts, serials=serials)


def _integrity(snap: Snapshot | None) -> dict[str, Any] | None:
    if snap is None or snap.integrity is None:
        return None
    return snap.integrity.to_dict()


def _snapshot_info(snap: Snapshot | None, path: Path | None) -> dict[str, Any] | None:
    if snap is None:
        return None
    return {**snap.metadata(), "path": str(path) if path else "", "summary": snap.summary(),
            "status": snap.status.value}


def _devices(pre: Snapshot | None, post: Snapshot) -> list[dict[str, Any]]:
    pre_recs = pre.records() if pre is not None else {}
    post_recs = post.records()
    rows = []
    for dev in sorted(set(pre_recs) | set(post_recs)):
        row: dict[str, Any] = {"device": dev}
        for side, recs in (("pre", pre_recs), ("post", post_recs)):
            rec = recs.get(dev)
            if rec is None:
                row[f"{side}_status"] = "-" if side == "pre" and pre is None else "NOT COLLECTED"
                continue
            items = rec._items()
            row["os"] = row.get("os") or rec.os
            row[f"{side}_status"] = rec.status.value
            row[f"{side}_items"] = f"{sum(1 for i in items if i.ok)}/{len(items)}"
            if rec.error:
                row[f"{side}_error"] = rec.error
        rows.append(row)
    return rows


def _changes(comp: ComparisonReport) -> list[dict[str, Any]]:
    rows = []
    groups: list[tuple[str, str, str, Iterable[Any]]] = []
    for dev, feats in sorted(comp.diffs.items()):
        groups += [(dev, "feature", f, d) for f, d in sorted(feats.items())]
    for dev, cmds in sorted(comp.command_diffs.items()):
        groups += [(dev, "command", c, d) for c, d in sorted(cmds.items())]
    groups += [(dev, "config", "running-config", d)
               for dev, d in sorted(comp.config_diffs.items())]
    for dev, scope, name, diff in groups:
        for ch in diff:
            rows.append({"device": dev, "scope": scope, "name": name, "kind": ch.kind,
                         "path": ".".join(map(str, ch.path)), "before": _text(ch.before),
                         "after": _text(ch.after)})
    return rows


def build_report(post: Snapshot, *, pre: Snapshot | None = None,
                 comparison: ComparisonReport | None = None,
                 validation: Mapping[str, Any] | None = None,
                 post_path: Path | None = None, pre_path: Path | None = None,
                 title: str | None = None,
                 redaction: RedactionMode = "redacted") -> dict[str, Any]:
    """The report model: plain JSON-compatible data, secrets masked.

    Every output format (console, JSON, HTML, Excel, JUnit) is rendered from
    this one model, so their statuses always agree. ``redaction="sanitized"``
    also replaces hostnames, addresses and serial numbers with placeholders;
    the snapshots themselves are never modified.

    The overall status never hides a collection problem: a POST capture that is
    incomplete makes the report at least PARTIAL, an unreachable device ERROR.
    """
    from .. import __version__

    if comparison is None and pre is not None:
        from ..snapshot import compare
        comparison = compare(pre, post, verify=False)
    statuses = [_CAPTURE_STATUS.get(post.exit_code(), R.ERROR)]
    if pre is not None:
        statuses.append(_CAPTURE_STATUS.get(pre.exit_code(), R.ERROR))
    if validation is not None:
        statuses.append(R(validation["status"]))
    elif comparison is not None:
        statuses.append(comparison.status)
    status = R.worst(statuses)
    exit_code = worst_exit(*(_EXIT[s] for s in statuses))
    if validation is not None:
        exit_code = worst_exit(exit_code, ExitCode(int(validation.get("exit_code", 0))))
    change_id = post.change_id or (pre.change_id if pre is not None else None)
    report = {
        "title": title or (f"Change {change_id}" if change_id else "Netfish report"),
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "netfish_version": __version__,
        "change_id": change_id,
        "status": status.value,
        "exit_code": int(exit_code),
        "snapshots": {"pre": _snapshot_info(pre, pre_path),
                      "post": _snapshot_info(post, post_path)},
        "devices": _devices(pre, post),
        "comparison": None if comparison is None else {
            "status": comparison.status.value, "compared": comparison.compared,
            "changes": _changes(comparison),
            "issues": [i.to_dict() | {"text": str(i)} for i in comparison.issues],
            "warnings": list(comparison.warnings)},
        "validation": None if validation is None else {
            "status": validation["status"], "counts": dict(validation.get("counts", {})),
            "coverage": validation.get("coverage"),
            "results": list(validation.get("results", []))},
        "integrity": {"pre": _integrity(pre), "post": _integrity(post)},
        "compatibility": None if comparison is None else comparison.compatibility,
        "identities": {**(pre.identities if pre is not None else {}), **post.identities},
        "redaction": redaction,
    }
    sanitizer = sanitizer_for(pre, post) if redaction == "sanitized" else None
    return _scrub(report, redaction, sanitizer)  # type: ignore[no-any-return]


def write_reports(report: Mapping[str, Any], dest: Path, formats: Iterable[str],
                  stem: str = "report") -> list[Path]:
    """Write ``report`` in each format to ``dest``; returns the files written."""
    fmts = list(dict.fromkeys(formats))
    unknown = [f for f in fmts if f not in FORMATS]
    if unknown:
        raise NetfishError(f"unknown report format(s) {', '.join(unknown)}; "
                           f"available: {', '.join(FORMATS)}")
    if "xlsx" in fmts:
        from .excel import require_openpyxl
        require_openpyxl()  # fail before writing anything
    dest.mkdir(parents=True, exist_ok=True)
    out: list[Path] = []
    for fmt in fmts:
        if fmt == "json":
            path = dest / f"{stem}.json"
            path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        elif fmt == "html":
            from .html import render_html
            path = dest / f"{stem}.html"
            path.write_text(render_html(report), encoding="utf-8")
        elif fmt == "junit":
            from .junit import render_junit
            path = dest / f"{stem}.junit.xml"
            path.write_bytes(render_junit(report))
        else:
            from .excel import write_xlsx
            path = dest / f"{stem}.xlsx"
            write_xlsx(report, path)
        out.append(path)
    return out

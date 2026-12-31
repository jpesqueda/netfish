"""Offline, verified comparisons and exports from the same report model."""

from __future__ import annotations

import csv
import json
from datetime import datetime
from pathlib import Path
from typing import Any

from ..reports import build_report, write_reports
from ..snapshot import Snapshot, compare
from .common import snapshot_path
from .ui import Back, UI


def _browse(ui: UI, change: str) -> None:
    roots = [Path("snapshots"), Path(".")]
    seen = set()
    for root in roots:
        if not root.exists():
            continue
        for path in sorted({p for pattern in ("manifest.json", "*/manifest.json",
                           "*/*/manifest.json", "*/*/*/manifest.json")
                            for p in root.glob(pattern)}):
            if path.resolve() in seen:
                continue
            seen.add(path.resolve())
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(data, dict) or (change and data.get("change_id") != change):
                continue
            ui.line(f" {path.parent} | {data.get('label') or '-'} | {data.get('taken_at', '-')}")


def _summary(model: dict[str, Any]) -> list[tuple[str, str, int, int]]:
    comparison = model["comparison"]
    changes, issues = comparison["changes"], comparison["issues"]
    rows = []
    for device in model["devices"]:
        name = device["device"]
        n = sum(c["device"] == name for c in changes)
        errors = sum(i["device"] == name for i in issues)
        status = ("INCOMPLETE" if errors or not device.get("compared_items") else
                  "CHANGE" if n else "No differences found")
        rows.append((name, status, n, errors))
    return rows


def _export_summary(model: dict[str, Any], dest: Path, stem: str) -> list[Path]:
    dest.mkdir(parents=True, exist_ok=True)
    txt, csv_path = dest / f"{stem}.txt", dest / f"{stem}.csv"
    rows = _summary(model)
    txt.write_text(f"Status: {model['status']}\n" + "\n".join(
        f"{name}: {status} ({count} differences, {issues} issues)"
        for name, status, count, issues in rows) + "\n", encoding="utf-8")
    with csv_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(["Device", "Status", "Differences", "Issues", "Overall status"])
        for name, status, count, issues in rows:
            # Prevent spreadsheet formula injection from a device hostname.
            safe = "'" + name if name.startswith(("=", "+", "-", "@", "\t", "\r")) else name
            writer.writerow([safe, status, count, issues, model["status"]])
    return [txt, csv_path]


def compare_snapshots(ui: UI) -> None:
    mode = ui.menu("COMPARE SNAPSHOTS", [
        ("1", "Compare Two Snapshots (e.g., PRE vs POST)"),
        ("2", "Compare Against Golden Snapshot")])
    change = ui.ask("Change ID (Enter to browse all snapshots)")
    _browse(ui, change)
    base_path = snapshot_path(ui.ask("Golden snapshot" if mode == "2" else
                                    "Base snapshot (file or directory)", required=True))
    target_path = snapshot_path(ui.ask("Target snapshot (file or directory)", required=True))
    if base_path.resolve() == target_path.resolve():
        raise ValueError("Base and target must be different snapshots")
    base, target = Snapshot.load(base_path, verify=True), Snapshot.load(target_path, verify=True)
    if mode == "2":
        if (base.label or "").lower() != "golden" and not (
                base_path.parent / "golden.json").is_file():
            raise ValueError("The base snapshot must have the GOLDEN label or be a stored Golden")
        if not base.status.ok:
            raise ValueError("Golden baseline must have a complete capture")
    result = compare(base, target, policy="golden" if mode == "2" else "activity")
    model = build_report(target, pre=base, comparison=result,
                         pre_path=base_path, post_path=target_path,
                         title="Netfish Snapshot Comparison", include_legacy_views=False)
    for device in model["devices"]:
        name = device["device"]
        device["compared_items"] = (len(result.diffs.get(name, {})) +
                                    len(result.command_diffs.get(name, {})) +
                                    int(name in result.config_diffs))
    ui.header("DIFF RESULTS")
    for name, status, changes, issues in _summary(model):
        ui.line(f" {name}: {status} ({changes} differences, {issues} issues)")
    ui.line(f" Overall: {model['status']} | Exit code: {model['exit_code']}")
    ui.line(f" Assurance: {model.get('assurance_status') or '-'}")
    try:
        action = ui.menu("Export report", [("1", "HTML Report"),
                         ("2", "TXT / CSV Summary"), ("3", "Skip (console only)"),
                         ("4", "Excel Report")])
    except Back:
        return
    if action == "3":
        return
    dest = Path("reports")
    stem = datetime.now().strftime("diff_%Y-%m-%d_%H%M%S_%f")
    files = (write_reports(model, dest, ["html"], stem=stem) if action == "1" else
             write_reports(model, dest, ["xlsx"], stem=stem) if action == "4" else
             _export_summary(model, dest, stem))
    for path in files:
        ui.ok(f"Report saved: {path}")

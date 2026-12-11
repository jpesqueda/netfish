"""``netfish health``: device health from a live collection or a saved snapshot.

::

    netfish health -t testbed.yaml                     # collect now (health profile)
    netfish health --snapshot CHG1/Pre_Checks          # offline, from any snapshot
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .exceptions import TestbedError
from .status import ExitCode, worst_exit

log = logging.getLogger("netfish.cli")

HEALTH_PROFILE = "health"


def _percent(value: str) -> float:
    try:
        number = float(value)
    except ValueError:
        number = -1
    if not 0 <= number <= 100:
        raise argparse.ArgumentTypeError(f"must be a percentage 0-100, not {value!r}")
    return number


def add_parsers(sub: Any) -> None:
    from .cli_activity import _collection_args

    h = sub.add_parser(
        "health", help="Assess device health (live, or offline with --snapshot)",
        description="Assess CPU, memory, interfaces, routing adjacencies and VLANs with a "
                    "transparent score. Missing data is UNKNOWN (never PASS) and a failed "
                    "critical check fails the device whatever the score.")
    h.add_argument("-s", "--snapshot", type=Path,
                   help="Assess a saved snapshot instead of connecting")
    h.add_argument("--no-verify", action="store_true",
                   help="Skip the snapshot integrity check (offline mode)")
    h.add_argument("--json", type=Path, help="Also write the health report as JSON here")
    h.add_argument("--min-score", type=_percent,
                   help="Exit 1 when the lowest device score is below this value")
    t = h.add_argument_group("thresholds (percent)")
    t.add_argument("--cpu-warn", type=_percent, default=70.0)
    t.add_argument("--cpu-fail", type=_percent, default=90.0)
    t.add_argument("--memory-warn", type=_percent, default=80.0)
    t.add_argument("--memory-fail", type=_percent, default=90.0)
    _collection_args(h)


def _policy(args: argparse.Namespace) -> Any:
    from .health import HealthPolicy

    try:
        return HealthPolicy(args.cpu_warn, args.cpu_fail, args.memory_warn, args.memory_fail)
    except ValueError as exc:
        raise TestbedError(str(exc)) from exc


def dispatch(args: argparse.Namespace) -> int:
    from .health import assess
    from .snapshot import Snapshot

    policy = _policy(args)
    live = bool(args.host or args.host_file or args.testbed)
    if args.snapshot and live:
        raise TestbedError("use either --snapshot (offline) or devices (-ho/-hf/-t), not both")
    if args.snapshot:
        snap = Snapshot.load(args.snapshot, verify=not args.no_verify)
        report = assess(snap, policy)
        out_json = args.json
        code = ExitCode.OK
    else:
        if not live:
            raise TestbedError("give devices (-ho/-hf/-t) or --snapshot")
        result = _collect(args)
        if result is None:
            return int(ExitCode.OK)  # dry run
        snap, path = result
        report = assess(snap, policy)
        out_json = args.json or path / "health.json"
        code = snap.exit_code()
    print_report(report)
    if out_json:
        out_json.parent.mkdir(parents=True, exist_ok=True)
        out_json.write_text(json.dumps(report.to_dict(), indent=2), encoding="utf-8")
        print(f"\n    Health report        : {out_json}")
    return int(worst_exit(code, report.exit_code(args.min_score)))


def _collect(args: argparse.Namespace) -> tuple[Any, Path] | None:
    from .cli_activity import _commands, _devices, _hms, _kv
    from .logging_setup import activity_log
    from .ops import get_feature
    from .profiles import load_profile
    from .snapshot import take_snapshot

    profile = load_profile(args.profile or HEALTH_PROFILE)
    features = list(dict.fromkeys(args.features or []))
    for f in features:
        get_feature(f)
    commands = _commands(args)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    base = args.output / (args.change or "Health")
    target = base / f"Health_{stamp}"
    devices = _devices(args)
    print(f"    Health collection    : profile {profile.name}, {len(devices)} device(s)")
    if args.dry_run:
        for dev in devices:
            print(f"    {dev.name:<24} {dev.os if dev.os != 'unknown' else 'auto'}")
        print("\n[dry-run] nothing was collected")
        return None
    started = time.monotonic()
    (base / "Logs").mkdir(parents=True, exist_ok=True)
    with activity_log(base / "Logs" / f"health_{stamp}.log"):
        snap = take_snapshot(devices, features=features, commands=commands,
                             workers=args.workers, change_id=args.change, label="health",
                             retries=args.retries, profile=profile, backup=bool(args.backup),
                             command_timeout=args.timeout, backup_timeout=args.backup_timeout)
        for dev in devices:
            try:
                dev.disconnect()
            except Exception as exc:  # cleanup must not hide results
                log.warning("%s: disconnect failed: %s", dev.name, exc)
        path = snap.save(target)
    _kv([("Snapshot", path), ("Execution time", _hms(time.monotonic() - started))])
    return snap, path


def print_report(report: Any) -> None:
    from .cli import _table

    rows = []
    for d in report.devices:
        cats = d.categories()
        rows.append((d.device, d.os or "-", d.status.value,
                     "-" if d.score is None else f"{d.score:.1f}",
                     "-" if d.coverage is None else f"{d.coverage:.0f}%",
                     *(cats.get(c, {}).get("status", "-")
                       for c in ("system", "interfaces", "routing", "l2"))))
    print()
    _table(("Device", "OS", "Health", "Score", "Coverage", "System", "Interfaces", "Routing",
            "L2"), rows)
    problems = [(d.device, c) for d in report.devices for c in d.checks
                if c.status.value in ("FAIL", "WARNING", "UNKNOWN")]
    if problems:
        print()
        for dev, c in problems:
            print(f"  {dev:<20} {c.status.value:<8} {c.check:<26} {c.message}",
                  file=sys.stderr if c.status.value == "FAIL" else sys.stdout)
    critical = [d.device for d in report.devices if d.critical_failed]
    print()
    score = "-" if report.score is None else f"{report.score:.1f}"
    low = "-" if report.lowest_score is None else f"{report.lowest_score:.1f}"
    print(f"    Overall health       : {report.status.value}  (mean score {score}, "
          f"lowest {low})")
    if critical:
        print(f"    Critical failures    : {', '.join(critical)} (score capped, status FAIL)")
    print("    Scoring              : critical 5, major 3, minor 1; PASS 1, WARNING 0.5, "
          "FAIL/UNKNOWN 0")

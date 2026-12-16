"""``netfish parsers audit`` and ``netfish parsers test``.

::

    netfish parsers audit --os iosxe -cf commands.txt
    netfish parsers test  --os iosxe -c "show version" -f output.txt
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .exceptions import TestbedError
from .status import ExitCode


def add_actions(nsub: Any) -> None:
    """Add ``audit`` and ``test`` to the ``netfish parsers`` sub-parser."""
    a = nsub.add_parser("audit", help="Report which commands have a parser (native or Genie)",
                        description="For each command: native Netfish parser, Genie parser "
                                    "(when genie is installed), the learn features that use "
                                    "it, or RAW only. Nothing is executed on any device.")
    a.add_argument("--os", required=True, help="Platform (iosxe, nxos, ios, eos, f5, ...)")
    a.add_argument("-cf", "--command-file", type=Path, help="One command per line")
    a.add_argument("-c", "--command", action="append", default=[],
                   help="Command to audit (repeatable)")
    a.add_argument("--json", type=Path, help="Write the audit as JSON")
    a.add_argument("--min-coverage", type=float,
                   help="Exit 1 when the share of parsed commands is below this percent")

    cv = nsub.add_parser("coverage", help="Parser coverage of a snapshot (0.3.1)",
                         description="What a snapshot parsed: executed vs unsupported "
                                     "commands, parser outcomes, model completeness, "
                                     "by platform and by feature")
    cv.add_argument("--snapshot", "-s", type=Path, required=True, help="Snapshot directory")
    cv.add_argument("--json", type=Path, help="Write the coverage as JSON")
    cv.add_argument("--no-verify", action="store_true",
                    help="Skip the SHA-256 integrity check (not recommended)")
    t = nsub.add_parser("test", help="Parse a saved command output and show the result",
                        description="Run the parser for --os/-c on a text file. Exit 0 when "
                                    "it produced data, 1 when the output is a device error, "
                                    "empty or failed to parse, 4 when no parser exists.")
    t.add_argument("--os", required=True)
    t.add_argument("-c", "--command", required=True)
    t.add_argument("-f", "--file", type=Path, required=True, help="Saved CLI output")
    t.add_argument("--genie", action="store_true",
                   help="Use the Genie parser even when a native one exists")
    t.add_argument("--json", type=Path, help="Write the parsed data as JSON")
    t.add_argument("-q", "--quiet", action="store_true", help="Do not print the parsed data")


@dataclass
class CommandAudit:
    command: str
    native: str | None = None
    genie: str | None = None
    genie_checked: bool = False
    features: list[str] = field(default_factory=list)
    read_only: bool = True

    @property
    def status(self) -> str:
        if not self.read_only:
            return "REJECTED"
        if self.native:
            return "NATIVE"
        if self.genie:
            return "GENIE"
        return "RAW_ONLY" if self.genie_checked else "RAW_ONLY?"

    def to_dict(self) -> dict[str, Any]:
        return {"command": self.command, "status": self.status, "native": self.native,
                "genie": self.genie if self.genie_checked else "genie not installed",
                "features": self.features, "read_only": self.read_only}


def audit(os_name: str, commands: list[str]) -> list[CommandAudit]:
    from .cli_activity import is_read_only
    from .engine import get_engine, normalize_command
    from .exceptions import ParserNotFoundError
    from .genie_compat import find_genie_parser, genie_available
    from .ops import get_feature, list_features

    engine = get_engine()
    use_genie = genie_available()
    by_command: dict[str, list[str]] = {}
    for name in list_features():
        for cmd in get_feature(name).commands.get(os_name, ()):
            by_command.setdefault(normalize_command(cmd), []).append(name)
    out: list[CommandAudit] = []
    for cmd in commands:
        item = CommandAudit(cmd, read_only=is_read_only(cmd), genie_checked=use_genie,
                            features=by_command.get(normalize_command(cmd), []))
        try:
            cls, _ = engine.lookup(os_name, cmd)
            item.native = f"{cls.__module__}.{cls.__name__}"
        except ParserNotFoundError:
            pass
        if use_genie:
            try:
                gcls, _ = find_genie_parser(os_name, cmd)
                item.genie = f"{gcls.__module__}.{gcls.__name__}"
            except Exception:  # not found, or a broken Genie module: no Genie parser
                item.genie = None
        out.append(item)
    return out


def _audit_cmd(args: argparse.Namespace) -> int:
    from .cli import _table
    from .cli_activity import read_command_file

    commands = [*args.command, *(read_command_file(args.command_file)
                                 if args.command_file else [])]
    commands = list(dict.fromkeys(c.strip() for c in commands if c.strip()))
    if not commands:
        raise TestbedError("give commands with -c or -cf")
    items = audit(args.os.lower(), commands)
    _table(("Command", "Status", "Parser", "Features"),
           [(i.command, i.status, i.native or i.genie or "-", ", ".join(i.features) or "-")
            for i in items])
    readable = [i for i in items if i.read_only]
    parsed = sum(1 for i in readable if i.status in ("NATIVE", "GENIE"))
    pct = 100.0 * parsed / len(readable) if readable else 0.0
    counts = {s: sum(1 for i in items if i.status == s)
              for s in ("NATIVE", "GENIE", "RAW_ONLY", "RAW_ONLY?", "REJECTED")}
    print()
    print(f"    Parsed               : {parsed}/{len(readable)} ({pct:.0f}%)  "
          + "  ".join(f"{k} {v}" for k, v in counts.items() if v))
    if not items[0].genie_checked:
        print("    Genie                : not installed; RAW_ONLY? commands might have a "
              'Genie parser (pip install "netfish[genie]")')
    if counts["REJECTED"]:
        print("    REJECTED             : not read-only; snapshots never run these commands")
    if args.json:
        args.json.write_text(json.dumps({"os": args.os, "parsed": parsed,
                                         "total": len(readable), "coverage": round(pct, 1),
                                         "commands": [i.to_dict() for i in items]}, indent=2),
                             encoding="utf-8")
    if args.min_coverage is not None and pct < args.min_coverage:
        return int(ExitCode.FAILED)
    return int(ExitCode.OK)


def _coverage_cmd(args: argparse.Namespace) -> int:
    from .cli import _table
    from .parsing.coverage import snapshot_coverage
    from .snapshot import Snapshot

    snap = Snapshot.load(args.snapshot, verify=not args.no_verify)
    cov = snapshot_coverage(snap)
    rows = []
    for dev, d in cov["devices"].items():
        c = d["counts"]
        rows.append((dev, d["platform"], str(c.get("executed", 0)),
                     str(c.get("parse_parsed", 0)), str(c.get("parse_partially_parsed", 0)),
                     str(c.get("parse_valid_empty", 0)), str(c.get("parse_no_parser", 0)),
                     str(c.get("parse_parse_error", 0)), str(c.get("parse_raw_only", 0)),
                     str(c.get("unsupported", 0)), str(c.get("failed", 0)),
                     "-" if d["parse_coverage"] is None else f"{d['parse_coverage']}%"))
    _table(("Device", "Platform", "Executed", "Parsed", "Partial", "Valid empty",
            "No parser", "Parse error", "RAW only", "Unsupported", "Failed", "Coverage"), rows)
    print()
    _table(("Platform", "Parsed", "Partial", "Valid empty", "No parser", "Parse error",
            "RAW only", "Coverage"),
           [(p, *(str(v[k]) for k in ("PARSED", "PARTIALLY_PARSED", "VALID_EMPTY",
                                      "NO_PARSER", "PARSE_ERROR", "RAW_ONLY")),
             "-" if v["coverage"] is None else f"{v['coverage']}%")
            for p, v in cov["by_platform"].items()])
    print()
    _table(("Model", "Complete", "Partial", "Failed", "Empty", "Comparison"),
           [(f, str(c.get("COMPLETE", 0)), str(c.get("PARTIAL", 0)), str(c.get("FAILED", 0)),
             str(c.get("EMPTY", 0)), "counter deltas" if c.get("counter_deltas") else
             "semantic rules" if c.get("semantic_rules") else "plain diff")
            for f, c in cov["by_feature"].items()])
    if cov["to_extend"]:
        print("\n    Where to extend (commands executed without a full parser):")
        for e in cov["to_extend"][:30]:
            print(f"      {e['platform']:<8} {e['command']}  ({e['devices']} device(s))")
    if args.json:
        args.json.write_text(json.dumps(cov, indent=2, default=str), encoding="utf-8")
    return int(ExitCode.OK)


def _test_cmd(args: argparse.Namespace) -> int:
    from .engine import get_engine
    from .exceptions import ParserNotFoundError
    from .genie_compat import genie_available, genie_parse
    from .status import classify_cli_error

    try:
        raw = args.file.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise TestbedError(f"cannot read {args.file}: {exc}") from exc
    os_name = args.os.lower()
    rejected = classify_cli_error(raw)
    if rejected is not None:
        print(f"FAIL: the output is a device error ({rejected.value}), not command data",
              file=sys.stderr)
        return int(ExitCode.FAILED)
    if not raw.strip():
        print("FAIL: the output is empty", file=sys.stderr)
        return int(ExitCode.FAILED)
    engine = get_engine()
    parser_name: str | None = None
    use_genie = args.genie
    if use_genie and not genie_available():
        raise TestbedError('--genie needs genie.libs.parser: pip install "netfish[genie]"')
    if not use_genie:
        try:
            cls, _ = engine.lookup(os_name, args.command)
            parser_name = f"{cls.__module__}.{cls.__name__}"
        except ParserNotFoundError:
            use_genie = genie_available()
            if not use_genie:
                print(f"UNSUPPORTED: no native parser for {args.command!r} on {os_name} and "
                      "genie is not installed", file=sys.stderr)
                return int(ExitCode.INCOMPLETE)
    try:
        if use_genie:
            data = genie_parse(os_name, args.command, raw)
            parser_name = parser_name or "genie"
        else:
            data = engine.parse(os_name, args.command, raw)
    except ParserNotFoundError:
        print(f"UNSUPPORTED: no parser for {args.command!r} on {os_name}", file=sys.stderr)
        return int(ExitCode.INCOMPLETE)
    except Exception as exc:
        print(f"FAIL: {type(exc).__name__}: {exc}", file=sys.stderr)
        return int(ExitCode.FAILED)
    keys = ", ".join(list(data)[:8]) + (" ..." if len(data) > 8 else "")
    print(f"PASS: {parser_name} parsed {len(raw.splitlines())} lines; top-level keys: {keys}")
    text = json.dumps(data, indent=2, sort_keys=True)
    if not args.quiet:
        print(text)
    if args.json:
        args.json.write_text(text + "\n", encoding="utf-8")
    return int(ExitCode.OK)


def dispatch(args: argparse.Namespace) -> int:
    if args.action == "audit":
        return _audit_cmd(args)
    if args.action == "coverage":
        return _coverage_cmd(args)
    return _test_cmd(args)

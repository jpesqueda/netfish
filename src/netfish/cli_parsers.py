"""``netfish parser ...`` (alias ``netfish parsers``): parser development tools.

::

    netfish parser list     [--os iosxe] [--backend genie_native] [--all] [--json]
    netfish parser find     --os iosxe --command "show device-tracking database"
    netfish parser test     --os iosxe --command "show lacp neighbor" --raw output.txt
    netfish parser coverage --os iosxe -cf commands.txt      (theoretical, no device)
    netfish parser coverage --snapshot ./snapshots/Pre_Checks (what really happened)
    netfish parser reparse  --snapshot ./snapshots/Pre_Checks [-o DIR]
    netfish parser register DIR [--trust-python] | unregister DIR | dirs
    netfish parser schemas
    netfish parser audit    --os iosxe -cf commands.txt       (0.3.1)

Nothing here connects to a device.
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

ACTIONS = ("matrix", "list", "find", "audit", "test", "coverage", "reparse", "register",
           "unregister",
           "dirs", "schemas")


def add_actions(nsub: Any, list_parser: Any = None) -> None:
    """Add the parser tools to the ``netfish parser(s)`` sub-parser."""
    if list_parser is not None:
        list_parser.add_argument("--os", help="Only this platform")
        list_parser.add_argument("--backend", choices=("user", "native", "genie_native",
                                                       "plugin", "ntc", "genie"))
        list_parser.add_argument("--all", action="store_true",
                                 help="Include every NTC template (long)")
        list_parser.add_argument("--json", type=Path, help="Write the registry as JSON")
        list_parser.add_argument("--parser-dir", type=Path, action="append", default=[],
                                 help="Extra user parser directory (repeatable)")
    fd = nsub.add_parser("find", help="Parsers that can read a command, in selection order")
    fd.add_argument("--os", required=True)
    fd.add_argument("-c", "--command", required=True)
    fd.add_argument("--json", action="store_true", help="Print JSON")
    fd.add_argument("--parser-dir", type=Path, action="append", default=[])
    rp = nsub.add_parser("reparse", help="Parse a snapshot again with the current parsers "
                                         "(offline; the original is never modified)")
    add_reparse_args(rp)
    rg = nsub.add_parser("register", help="Register a directory of user-defined parsers")
    rg.add_argument("directory", type=Path, nargs="?")
    rg.add_argument("--path", dest="directory_opt", type=Path,
                    help="Directory to register (same as the positional argument)")
    rg.add_argument("--trust-python", action="store_true",
                    help="Also load Python parser plugins from it (runs their code: only "
                         "for directories you control)")
    ug = nsub.add_parser("unregister", help="Remove a registered parser directory")
    ug.add_argument("directory", type=Path)
    nsub.add_parser("dirs", help="Registered user parser directories and load errors")
    sc = nsub.add_parser("schemas", help="Netfish common schemas (comparison keys)")
    sc.add_argument("--json", action="store_true")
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
    cv.add_argument("--snapshot", "-s", type=Path, help="Snapshot directory")
    cv.add_argument("--os", help="With -cf: theoretical coverage for this platform")
    cv.add_argument("-cf", "--command-file", type=Path, help="Command file (with --os)")
    cv.add_argument("-c", "--command", action="append", default=[], help="Command (with --os)")
    cv.add_argument("--json", type=Path, help="Write the coverage as JSON")
    cv.add_argument("--no-verify", action="store_true",
                    help="Skip the SHA-256 integrity check (not recommended)")
    mx = nsub.add_parser("matrix", help="Parser compatibility matrix: commands x platforms "
                                        "(backends, evidence level)",
                         description="For each command of a profile or command file and each "
                                     "platform: the parser backends in selection order and "
                                     "the evidence behind the first one. Nothing is executed.")
    mx.add_argument("--os", default="iosxe,ios,nxos,eos",
                    help="Comma-separated platforms (default: iosxe,ios,nxos,eos)")
    mx.add_argument("--profile", default="enterprise",
                    help="Profile whose commands are listed (default: enterprise)")
    mx.add_argument("-cf", "--command-file", type=Path, help="Use this command file instead")
    mx.add_argument("--json", type=Path, help="Write the matrix as JSON")
    mx.add_argument("--parser-dir", type=Path, action="append", default=[])
    t = nsub.add_parser("test", help="Parse a saved command output and show the result",
                        description="Run the parser for --os/-c on a text file. Exit 0 when "
                                    "it produced data, 1 when the output is a device error, "
                                    "empty or failed to parse, 4 when no parser exists.")
    t.add_argument("--os", required=True)
    t.add_argument("-c", "--command", required=True)
    t.add_argument("-f", "--file", "--raw", dest="file", type=Path, required=True,
                   help="Saved RAW CLI output")
    t.add_argument("--backend", choices=("user", "native", "genie_native", "plugin", "ntc",
                                         "genie"), help="Only this backend")
    t.add_argument("--parser-dir", type=Path, action="append", default=[])
    t.add_argument("--genie", action="store_true",
                   help="Use the Genie parser even when a native one exists")
    t.add_argument("--json", type=Path, help="Write the parsed data as JSON")
    t.add_argument("-q", "--quiet", action="store_true", help="Do not print the parsed data")


def add_reparse_args(rp: argparse.ArgumentParser) -> None:
    """Options of ``netfish reparse`` and ``netfish parser reparse`` (0.3.2)."""
    rp.add_argument("--snapshot", "-s", required=True, type=Path)
    rp.add_argument("--output", "-o", type=Path,
                    help="New snapshot directory (default: <snapshot>_reparsed_<UTC time>)")
    rp.add_argument("--overwrite", action="store_true",
                    help="Replace --output if it exists (never the original snapshot)")
    rp.add_argument("--no-verify", action="store_true")
    rp.add_argument("--parser-order", metavar="LIST",
                    help="Parser candidates in order, comma-separated")
    rp.add_argument("--parser-dir", type=Path, action="append", default=[])
    rp.add_argument("--device", dest="reparse_devices", action="append", default=[],
                    metavar="NAME", help="Only this device (repeatable; default: all)")
    rp.add_argument("--command", "-c", dest="reparse_commands", action="append", default=[],
                    metavar="CMD", help="Only this command (repeatable; default: all)")
    rp.add_argument("--backend", dest="reparse_backends", action="append", default=[],
                    choices=("user", "native", "genie_native", "plugin", "ntc", "genie"),
                    help="Only these parser backends (repeatable; default: all)")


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
    sm = cov.get("summary") or {}
    if sm:
        print()
        print(f"    Requested {sm['total_requested']}, collected "
              f"{sm['successful_collections']}, failed {sm['failed_collections']}, "
              f"unsupported {sm['unsupported']}")
        print(f"    Parsed {sm['parsed']}, valid empty {sm['valid_empty']}, partially parsed "
              f"{sm['partially_parsed']}, RAW only {sm['raw_only']}, no parser "
              f"{sm['no_parser']}, parse errors {sm['parse_errors']}")
        pc = sm['parser_coverage'] if sm['parser_coverage'] is not None else '-'
        print(f"    Parser coverage: {pc}%"
              f" of {sm['eligible']} eligible collection(s)")
        print(f"    ({sm['formula']})")
        if cov.get("by_backend"):
            print("    By backend: " + ", ".join(f"{k} {v}" for k, v in
                                                 cov["by_backend"].items()))
        if cov.get("by_model"):
            print("    By hardware model: " + ", ".join(
                f"{m} {v.get('coverage')}%" for m, v in cov["by_model"].items()))
    if cov["to_extend"]:
        print("\n    Where to extend (commands executed without a full parser):")
        for e in cov["to_extend"][:30]:
            print(f"      {e['platform']:<8} {e['command']}  ({e['devices']} device(s))")
    if args.json:
        args.json.write_text(json.dumps(cov, indent=2, default=str), encoding="utf-8")
    return int(ExitCode.OK)


def _test_cmd(args: argparse.Namespace) -> int:
    """Parse a RAW file with the hybrid selector (or one backend)."""
    from .genie_compat import genie_available
    from .parsing.selector import ParserSelector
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
    backend = "genie" if args.genie else args.backend
    if backend == "genie" and not genie_available():
        raise TestbedError('--genie needs genie.libs.parser: pip install "netfish[genie]"')
    sel = ParserSelector([backend] if backend else None)
    outcome = sel.parse(os_name, args.command, raw)
    st = outcome.status.value
    print(f"Command      : {args.command} ({os_name})")
    print(f"Candidates   : {', '.join(sel.available(os_name, args.command)) or 'none'}")
    if outcome.tried:
        print(f"Tried        : {'; '.join(outcome.tried)}")
    print(f"Status       : {st}")
    print(f"Parser       : {outcome.parser or '-'}  version {outcome.parser_version or '-'}")
    print(f"Schema       : {outcome.schema or '-'}")
    for w in outcome.warnings:
        print(f"Warning      : {w}")
    if outcome.error:
        print(f"Error        : {outcome.error}")
    if st == "NO_PARSER":
        print(f"UNSUPPORTED: no parser for {args.command!r} on {os_name}"
              + ("" if genie_available() else " (genie is not installed)"), file=sys.stderr)
        return int(ExitCode.INCOMPLETE)
    if not outcome.status.has_data:
        print(f"FAIL: {st}", file=sys.stderr)
        return int(ExitCode.FAILED)
    data = outcome.data if outcome.data is not None else {}
    keys = ", ".join(list(data)[:8]) + (" ..." if len(data) > 8 else "") \
        if isinstance(data, dict) else type(data).__name__
    verdict = "PASS" if st in ("PARSED", "VALID_EMPTY") else "PARTIAL"
    print(f"{verdict}: {outcome.parser} parsed {len(raw.splitlines())} lines; top-level "
          f"keys: {keys}")
    print("Note: a successful test proves compatibility with THIS output only.")
    text = json.dumps(data, indent=2, sort_keys=True, default=str)
    if not args.quiet:
        print(text)
    if args.json:
        args.json.write_text(text + "\n", encoding="utf-8")
    return int(ExitCode.OK if verdict == "PASS" else ExitCode.INCOMPLETE)


def _user_dirs(args: argparse.Namespace) -> None:
    from .parsing.user import get_user_parsers

    for d in getattr(args, "parser_dir", None) or []:
        get_user_parsers().add_dir(d)


def _list_cmd(args: argparse.Namespace) -> int:
    from .cli import _table
    from .parsing.registry import get_parser_registry

    entries = get_parser_registry().entries(include_ntc=args.all, os_name=(args.os or None)
                                            and args.os.lower(), backend=args.backend)
    _table(("Platform", "Command", "Backend", "Schema", "Parser ID"),
           [(e.os, e.command, e.backend, e.schema or "-", e.id) for e in entries])
    by: dict[str, int] = {}
    for e in entries:
        by[e.backend] = by.get(e.backend, 0) + 1
    print(f"\n    {len(entries)} parser route(s): "
          + ", ".join(f"{k} {v}" for k, v in sorted(by.items()))
          + ("" if args.all or args.backend == "ntc" else
             "  (NTC templates hidden: --all or --backend ntc)"))
    print("    Availability is theoretical: test a RAW output with 'netfish parser test'.")
    if args.json:
        args.json.write_text(json.dumps([e.to_dict() for e in entries], indent=2,
                                        default=str), encoding="utf-8")
    return int(ExitCode.OK)


def _find_cmd(args: argparse.Namespace) -> int:
    from .cli import _table
    from .parsing.registry import get_parser_registry
    from .parsing.schemas import get_catalog

    os_name = args.os.lower()
    found = get_parser_registry().find(os_name, args.command)
    entry = get_catalog().lookup(os_name, args.command)
    if args.json:
        print(json.dumps({"command": args.command, "os": os_name,
                          "schema": entry.to_dict() if entry else None,
                          "parsers": [f.to_dict() for f in found]}, indent=2, default=str))
        return int(ExitCode.OK if found else ExitCode.INCOMPLETE)
    if not found:
        print(f"No parser for {args.command!r} on {os_name}: the output is kept as RAW "
              "evidence and compared as normalized RAW text.")
        return int(ExitCode.INCOMPLETE)
    _table(("#", "Backend", "Parser ID", "Schema", "Version", "License"),
           [(str(i + 1), f.backend, f.id, f.schema or "-", f.parser_version or "-",
             f.license or "-") for i, f in enumerate(found)])
    first = found[0]
    if first.canonical_command:
        print(f"\n    Canonical command : {first.canonical_command}")
    if first.aliases:
        print(f"    Verified aliases  : {', '.join(first.aliases)}")
    if entry is not None:
        print(f"    Comparison key    : {' + '.join(entry.primary_key)} ({entry.schema})")
    for f in found:
        if f.provenance:
            print(f"    Derived from      : {f.provenance['class']} @ "
                  f"{f.provenance['commit'][:12]} ({f.provenance['license']})")
        for lim in f.limitations:
            print(f"    Limitation        : {lim}")
    print("    The first backend that parses the RAW output wins; the others are fallbacks "
          "on the same RAW (the command is never executed again).")
    return int(ExitCode.OK)


def _theoretical_coverage(args: argparse.Namespace) -> int:
    from .cli import _table
    from .cli_activity import read_command_file
    from .parsing.registry import get_parser_registry

    commands = [*args.command, *(read_command_file(args.command_file)
                                 if args.command_file else [])]
    commands = list(dict.fromkeys(c.strip() for c in commands if c.strip()))
    if not commands:
        raise TestbedError("give -cf or -c with --os")
    rows = get_parser_registry().coverage(args.os.lower(), commands)
    _table(("Command", "Classification", "Backends", "Schema"),
           [(r["command"], r["classification"], ", ".join(r.get("backends") or []) or "-",
             r.get("schema") or "-") for r in rows])
    # denominator: read-only commands supported on the platform that are meant to be
    # parsed (sensitive / declared RAW evidence such as the running-config is excluded)
    eligible = [r for r in rows if r["classification"] not in ("REJECTED",
                                                                "UNSUPPORTED_ON_PLATFORM")
                and not r.get("note")]
    parsed = [r for r in eligible if r.get("backends")]
    pct = round(100.0 * len(parsed) / len(eligible), 1) if eligible else None
    print(f"\n    Theoretical parser coverage: {len(parsed)}/{len(eligible)} eligible "
          f"command(s) ({'-' if pct is None else f'{pct}%'}). Not tested against RAW "
          "outputs: run a snapshot and 'netfish parser coverage --snapshot'.")
    if args.json:
        args.json.write_text(json.dumps({"os": args.os, "theoretical": True,
                                         "coverage": pct, "commands": rows}, indent=2),
                             encoding="utf-8")
    return int(ExitCode.OK)


def _reparse_cmd(args: argparse.Namespace) -> int:
    from .assurance.storage import timestamped
    from .cli import _print_capture
    from .parsing.selector import ParserSelector
    from .snapshot import reparse

    sel = None
    if args.parser_order:
        try:
            sel = ParserSelector([x.strip() for x in args.parser_order.split(",") if x.strip()])
        except ValueError as exc:
            raise TestbedError(f"--parser-order: {exc}") from exc
    _user_dirs(args)
    new = reparse(args.snapshot, verify=not args.no_verify, selector=sel,
                  devices=getattr(args, "reparse_devices", None) or None,
                  only_commands=getattr(args, "reparse_commands", None) or None,
                  candidates=getattr(args, "reparse_backends", None) or None)
    target = args.output or timestamped(args.snapshot.with_name(args.snapshot.name
                                                                + "_reparsed"))
    if Path(target).resolve() == args.snapshot.resolve():
        print("error: --output must differ from --snapshot (reparse never modifies the "
              "original)", file=sys.stderr)
        return int(ExitCode.INVALID_INPUT)
    path = new.save(target, overwrite=args.overwrite)
    _print_capture(new)
    info = new.reparse_info
    changed = [c for c in info.get("commands", []) if c["parser_changed"]
               or c["original"].get("status") != c["updated"].get("status")]
    print(f"\nRe-parsed {info['summary']['reparsed']} command output(s) offline; "
          f"{len(changed)} changed parser or status:")
    for c in changed[:50]:
        o, u = c["original"], c["updated"]
        print(f"  {c['device']} / {c['command']}: {o.get('status')} "
              f"{o.get('parser') or '-'} -> {u.get('status')} {u.get('parser') or '-'}")
    print(f"Reparsed snapshot saved to {path} (source {info.get('source_snapshot')}; the "
          "original snapshot and its RAW evidence were not modified)")
    return int(new.exit_code())


def _register_cmd(args: argparse.Namespace) -> int:
    from .parsing.user import UserParserError, load_directory, register_dir

    args.directory = args.directory or getattr(args, "directory_opt", None)
    if args.directory is None:
        raise TestbedError("give the parser directory (netfish parser register DIR or --path)")
    try:
        cfg = register_dir(args.directory, trusted_python=args.trust_python)
    except UserParserError as exc:
        raise TestbedError(str(exc)) from exc
    parsers, errors = load_directory(args.directory, trusted_python=args.trust_python)
    print(f"Registered {args.directory.resolve()} in {cfg}: {len(parsers)} parser(s)"
          + (" (Python plugins trusted)" if args.trust_python else ""))
    for p in parsers:
        print(f"  {p.id}: {p.command} [{p.type}] {', '.join(p.platforms) or 'all platforms'}")
    for e in errors:
        print(f"  error: {e}", file=sys.stderr)
    return int(ExitCode.OK if not errors else ExitCode.INCOMPLETE)


def _dirs_cmd(args: argparse.Namespace) -> int:
    from .parsing.user import config_file, get_user_parsers

    up = get_user_parsers().load()
    print(f"Configuration: {config_file()}")
    for d in up.dirs:
        print(f"  {d['path']}" + ("  (python trusted)" if d.get("trusted_python") else ""))
    if not up.dirs:
        print("  no user parser directories (netfish parser register DIR)")
    print(f"{len(up.parsers)} user parser(s) loaded")
    for e in up.errors:
        print(f"  error: {e}", file=sys.stderr)
    return int(ExitCode.OK)


def _schemas_cmd(args: argparse.Namespace) -> int:
    from .cli import _table
    from .parsing.schemas import get_catalog

    entries = get_catalog().entries()
    if args.json:
        print(json.dumps([e.to_dict() for e in entries], indent=2))
        return int(ExitCode.OK)
    _table(("Command", "Schema", "Comparison key", "Kind", "Backends"),
           [(e.command, e.schema, " + ".join(e.primary_key), e.kind,
             ", ".join(sorted(e.sources))) for e in entries])
    return int(ExitCode.OK)


def _matrix_cmd(args: argparse.Namespace) -> int:
    from .cli import _table
    from .cli_activity import read_command_file
    from .parsing.registry import get_parser_registry

    platforms = [p.strip().lower() for p in args.os.split(",") if p.strip()]
    if args.command_file:
        commands = read_command_file(args.command_file)
    else:
        from .profiles import load_profile

        commands = load_profile(args.profile).all_commands()
    commands = list(dict.fromkeys(c.strip() for c in commands if c.strip()))
    reg = get_parser_registry()
    rows: list[dict[str, Any]] = []
    for cmd in commands:
        row: dict[str, Any] = {"command": cmd, "platforms": {}}
        for plat in platforms:
            cov = reg.coverage(plat, [cmd])[0]
            found = reg.find(plat, cmd) if cov.get("backends") else []
            row["platforms"][plat] = {
                "classification": cov["classification"],
                "backends": list(dict.fromkeys(cov.get("backends") or [])),
                "evidence": found[0].evidence_level if found else None,
                "status": found[0].compatibility_status if found else None}
        rows.append(row)

    def cell(d: dict[str, Any]) -> str:
        if not d["backends"]:
            return {"RAW_ONLY": "raw", "REJECTED": "rejected",
                    "UNSUPPORTED_ON_PLATFORM": "n/a"}.get(d["classification"], "raw")
        return "+".join(d["backends"]) + (f" [{d['status']}]" if d["status"] else "")

    _table(("Command", *platforms), [(r["command"], *(cell(r["platforms"][p]) for p in
                                                      platforms)) for r in rows])
    print("\n    [verified] = netfish RAW fixtures pass in the test suite; [derived] = adapted "
          "from genieparser (upstream tests); [declared] = parser exists, no netfish fixture. "
          "No entry claims real-device testing.")
    if args.json:
        args.json.write_text(json.dumps({"platforms": platforms, "commands": rows}, indent=2),
                             encoding="utf-8")
    return int(ExitCode.OK)


def dispatch(args: argparse.Namespace) -> int:
    _user_dirs(args)
    if args.action == "matrix":
        return _matrix_cmd(args)
    if args.action == "audit":
        return _audit_cmd(args)
    if args.action == "coverage":
        if args.snapshot is None:
            if not args.os:
                raise TestbedError("give --snapshot, or --os with -cf/-c")
            return _theoretical_coverage(args)
        return _coverage_cmd(args)
    if args.action == "list":
        return _list_cmd(args)
    if args.action == "find":
        return _find_cmd(args)
    if args.action == "reparse":
        return _reparse_cmd(args)
    if args.action == "register":
        return _register_cmd(args)
    if args.action == "unregister":
        from .parsing.user import unregister_dir

        ok = unregister_dir(args.directory)
        print("removed" if ok else "not registered")
        return int(ExitCode.OK if ok else ExitCode.INVALID_INPUT)
    if args.action == "dirs":
        return _dirs_cmd(args)
    if args.action == "schemas":
        return _schemas_cmd(args)
    return _test_cmd(args)

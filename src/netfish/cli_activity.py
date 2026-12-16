"""PRE/POST activity commands of the CLI: ``netfish pre``, ``netfish post``, ``netfish compare``.

::

    netfish pre  -hf hosts.txt -u admin --platform iosxe --change CHG12345
    netfish post -hf hosts.txt -u admin --change CHG12345 --compare
    netfish compare --pre CHG12345/Pre_Checks --post CHG12345/Post_Checks
"""

from __future__ import annotations

import argparse
import getpass
import json
import logging
import os
import sys
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .exceptions import NetfishError, SnapshotError, SnapshotExistsError, TestbedError
from .status import ExitCode, worst_exit

log = logging.getLogger("netfish.cli")

DEFAULT_FEATURES = ("interface", "platform")
PASSWORD_ENV = "NETFISH_PASSWORD"
ENABLE_ENV = "NETFISH_ENABLE_PASSWORD"

#: First words of commands allowed in snapshots: read-only operations only.
_READ_ONLY = ("show", "sh", "display", "dis", "dir", "ping", "traceroute")
_TMSH_READ_ONLY = ("show", "list")


def is_read_only(command: str) -> bool:
    """True for commands that only read state (``show ...``, ``tmsh list ...``)."""
    words = command.strip().lower().split()
    if not words:
        return False
    if words[0] == "tmsh":
        return len(words) > 1 and words[1] in _TMSH_READ_ONLY
    return words[0] in _READ_ONLY


def read_command_file(path: Path) -> list[str]:
    if not path.is_file():
        raise TestbedError(f"command file not found: {path}")
    out: list[str] = []
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line and not line.startswith(("#", "!")):
            out.append(line)
    return out


# --------------------------------------------------------------------------- #
# Parser
# --------------------------------------------------------------------------- #
def add_parsers(sub: Any) -> None:
    for phase in ("pre", "post"):
        p = sub.add_parser(
            phase, help=f"Take the {phase.upper()} snapshot of a change activity",
            description=f"Collect the {phase.upper()} state of the network for a change.")
        _collection_args(p)
        if phase == "post":
            p.add_argument("--compare", action="store_true",
                           help="Compare with the latest PRE snapshot of the activity")
            p.add_argument("--pre", type=Path,
                           help="PRE snapshot to compare with (default: latest of the activity)")
            _validation_args(p)
            _assurance_args(p)
            p.add_argument("--report", metavar="FORMATS",
                           help="Also write reports to <CHANGE>/Reports: comma-separated "
                                "json, html, xlsx, junit")
            c = p.add_argument_group("convergence")
            c.add_argument("--wait-convergence", action="store_true",
                           help="Collect again until the validation passes (needs --rules "
                                "and/or --expected); every attempt is kept as evidence")
            c.add_argument("--convergence-timeout", type=float, default=600.0, metavar="SEC",
                           help="Give up after this many seconds (default: 600)")
            c.add_argument("--convergence-interval", type=float, default=30.0, metavar="SEC",
                           help="Wait between attempts (default: 30)")
            c.add_argument("--convergence-attempts", type=int, default=10, metavar="N",
                           help="Maximum number of POST collections (default: 10)")

    v = sub.add_parser("validate", help="Validate a snapshot with YAML rules / expected changes",
                       description="Validate a POST snapshot offline, optionally against a PRE.")
    v.add_argument("--snapshot", "-s", type=Path, help="Snapshot to validate (POST)")
    v.add_argument("--pre", type=Path, help="PRE snapshot (needed for cross-snapshot rules and "
                                            "expected changes)")
    v.add_argument("--change", help="Use the latest PRE and POST of this change activity")
    v.add_argument("--output", "-o", type=Path, default=Path("."),
                   help="Base directory of change activities (default: .)")
    v.add_argument("--json", type=Path, help="Also write the results as JSON here")
    v.add_argument("--no-verify", action="store_true", help="Skip the integrity check")
    _validation_args(v, standalone=True)
    _assurance_args(v)

    r = sub.add_parser("report", help="Write HTML / Excel / JUnit / JSON reports of an activity",
                       description="Build reports from saved snapshots (offline). The latest "
                                   "validation of the same POST snapshot is included.")
    r.add_argument("--change", help="Report on the latest PRE and POST of this change activity")
    r.add_argument("--snapshot", "-s", type=Path, help="POST snapshot")
    r.add_argument("--pre", type=Path, help="PRE snapshot")
    r.add_argument("--validation", type=Path,
                   help="Validation JSON to include (default: latest one of the activity "
                        "that matches the POST snapshot)")
    r.add_argument("--output", "-o", type=Path, default=Path("."),
                   help="Base directory of change activities (default: .)")
    r.add_argument("--format", "-F", default="html,json",
                   help="Comma-separated: json, html, xlsx, junit (default: html,json)")
    r.add_argument("--dest", type=Path,
                   help="Output directory (default: <CHANGE>/Reports, or the current directory)")
    r.add_argument("--title", help="Report title")
    r.add_argument("--no-verify", action="store_true", help="Skip the integrity check")
    red = r.add_mutually_exclusive_group()
    red.add_argument("--redact", dest="redaction", action="store_const", const="redacted",
                     help="Mask known secrets (passwords, keys, communities...); the default")
    red.add_argument("--sanitize", dest="redaction", action="store_const", const="sanitized",
                     help="Also anonymize hostnames, IP/MAC addresses and serial numbers "
                          "for sharing outside the organization")
    r.set_defaults(redaction="redacted")
    _assurance_args(r)

    g = sub.add_parser("golden", help="Manage golden (baseline) snapshots",
                       description="Named, verified baselines of a known-good state. Store: "
                                   "--store, $NETFISH_GOLDEN_DIR or ~/.netfish/golden.")
    gsub = g.add_subparsers(dest="golden_cmd", required=True)

    def store_arg(p: argparse.ArgumentParser) -> None:
        p.add_argument("--store", type=Path, help="Golden store directory")

    gc = gsub.add_parser("create", help="Save a snapshot as a golden baseline")
    gc.add_argument("name")
    gc.add_argument("--from", dest="source", type=Path,
                    help="Snapshot directory (default: latest POST of --change)")
    gc.add_argument("--change", help="Take the latest POST snapshot of this activity")
    gc.add_argument("--output", "-o", type=Path, default=Path("."),
                    help="Base directory of change activities (default: .)")
    gc.add_argument("--description", "-d", default="", help="Free text")
    gc.add_argument("--overwrite", action="store_true", help="Replace an existing golden")
    gc.add_argument("--allow-partial", action="store_true",
                    help="Accept a snapshot whose capture is not complete")
    store_arg(gc)
    gl = gsub.add_parser("list", help="List golden snapshots")
    store_arg(gl)
    gp = gsub.add_parser("compare", help="Compare a snapshot with a golden baseline")
    gp.add_argument("name")
    gp.add_argument("--snapshot", "-s", type=Path,
                    help="Snapshot to compare (default: latest POST of --change)")
    gp.add_argument("--change", help="Use the latest POST snapshot of this activity")
    gp.add_argument("--output", "-o", type=Path, default=Path("."),
                    help="Base directory of change activities (default: .)")
    gp.add_argument("--exclude", "-e", nargs="*", default=[],
                    help="Extra fields to ignore (fnmatch, e.g. '*.counters')")
    gp.add_argument("--json", type=Path, help="Also write the comparison as JSON here")
    gp.add_argument("--strict-integrity", action="store_true",
                    help="Also fail on unlisted files, schema v1 snapshots and unsigned "
                         "manifests when $NETFISH_SNAPSHOT_KEY is set")
    store_arg(gp)
    ge = gsub.add_parser("export", help="Export a golden snapshot to a zip file")
    ge.add_argument("name")
    ge.add_argument("--to", dest="dest", type=Path, default=Path("."),
                    help="Zip file or directory (default: ./<name>.golden.zip)")
    store_arg(ge)
    gi = gsub.add_parser("import", help="Import a golden snapshot from a zip file")
    gi.add_argument("archive", type=Path)
    gi.add_argument("--name", help="Store it under this name")
    gi.add_argument("--overwrite", action="store_true", help="Replace an existing golden")
    store_arg(gi)
    gd = gsub.add_parser("delete", help="Delete a golden snapshot")
    gd.add_argument("name")
    gd.add_argument("--yes", "-y", action="store_true", help="Do not ask for confirmation")
    store_arg(gd)

    c = sub.add_parser("compare", help="Compare two snapshots offline",
                       description="Compare a PRE and a POST snapshot without connecting.")
    c.add_argument("--pre", type=Path, help="PRE snapshot directory")
    c.add_argument("--post", type=Path, help="POST snapshot directory")
    c.add_argument("--change", help="Use the latest PRE and POST of this change activity")
    c.add_argument("--output", "-o", type=Path, default=Path("."),
                   help="Base directory of change activities (default: .)")
    c.add_argument("--exclude", "-e", nargs="*", default=[],
                   help="Extra fields to ignore (fnmatch, e.g. '*.counters')")
    c.add_argument("--json", type=Path, help="Also write the comparison as JSON here")
    c.add_argument("--no-verify", action="store_true",
                   help="Skip the SHA-256 integrity check (not recommended)")
    _assurance_args(c)


def _validation_args(p: argparse.ArgumentParser, standalone: bool = False) -> None:
    g = p.add_argument_group("validation")
    if not standalone:
        g.add_argument("--validate", action="store_true",
                       help="Validate the POST snapshot (implies --compare); needs --rules "
                            "and/or --expected")
    g.add_argument("--rules", "-r", type=Path,
                   help="Validation rules YAML (implies --validate on post)")
    g.add_argument("--expected", "-e", type=Path,
                   help="Expected changes YAML (implies --validate on post)")
    g.add_argument("--strict", action="store_true", help="WARNING results fail (exit 1)")
    g.add_argument("--min-coverage", type=float, metavar="PCT",
                   help="Minimum required-rule coverage in percent; lower is PARTIAL "
                        "(a rule set where no rule ran is always PARTIAL)")


def _assurance_args(p: argparse.ArgumentParser) -> None:
    g = p.add_argument_group("snapshot assurance")
    g.add_argument("--strict-integrity", action="store_true",
                   help="Also fail on unlisted files, schema v1 snapshots and unsigned "
                        "manifests when $NETFISH_SNAPSHOT_KEY is set")
    g.add_argument("--force", action="store_true",
                   help="Compare PRE/POST pairs the activity policy blocks (different change "
                        "IDs, POST older than PRE, other profile, platform or device "
                        "identity). Recorded in the results; never turns missing data or "
                        "integrity errors into PASS")
    g.add_argument("--force-reason", metavar="TEXT",
                   help="Why --force was needed (stored with the comparison)")
    g.add_argument("--assurance-policy", type=Path, metavar="YAML",
                   help="0.3.1 assurance policy: expected identity/hardware changes, "
                        "reload expectation, semantic and counter thresholds "
                        "(docs/semantic-comparison.md)")


def _collection_args(p: argparse.ArgumentParser) -> None:
    src = p.add_argument_group("devices (one of)")
    src.add_argument("-ho", "--host", action="append", default=[], metavar="HOST",
                     help="Device address; repeat or separate with commas")
    src.add_argument("-hf", "--host-file", type=Path, help="TXT or CSV inventory")
    src.add_argument("-t", "--testbed", type=Path, help="Testbed YAML")
    p.add_argument("-d", "--devices", nargs="*", default=[],
                   help="Only these devices of the inventory/testbed")
    p.add_argument("--platform",
                   help="Platform for records without one (iosxe, nxos, ios, ...). Default: "
                        "detect it automatically (discovery cache, then SSHDetect verified "
                        "with show version)")
    cred = p.add_argument_group("credentials")
    cred.add_argument("-u", "--username", help="Username (inventory files and --host)")
    cred.add_argument("-p", "--password",
                      help=f"Password. Prefer the prompt or ${PASSWORD_ENV}: command-line "
                           "values are visible in shell history and process lists")
    cred.add_argument("--allow-plaintext", action="store_true",
                      help="Allow plain-text passwords in the testbed (lab only)")
    what = p.add_argument_group("what to collect")
    what.add_argument("-f", "--features", nargs="+",
                      help=f"Features to learn (default: {' '.join(DEFAULT_FEATURES)})")
    what.add_argument("-c", "--commands", nargs="*", default=[], help="Raw commands to save")
    what.add_argument("-cf", "--command-file", type=Path, help="File with one command per line")
    what.add_argument("--profile", help="Activity profile: built-in name (netfish profiles list) "
                                        "or path to a profile YAML")
    what.add_argument("-b", "--backup", action="store_true",
                      help="Also save the running configuration")
    what.add_argument("--backup-timeout", type=_positive, default=600,
                      help="Timeout for the configuration backup in seconds (default: 600)")
    out = p.add_argument_group("output")
    out.add_argument("--change", help="Change/activity ID (folder name and metadata)")
    out.add_argument("-o", "--output", type=Path, default=Path("."),
                     help="Base directory (default: current directory)")
    ow = out.add_mutually_exclusive_group()
    ow.add_argument("--overwrite", action="store_true", help="Replace an existing snapshot")
    ow.add_argument("--timestamp", action="store_true",
                    help="Keep older snapshots: write to <Phase>_Checks_<UTC timestamp>")
    run = p.add_argument_group("execution")
    run.add_argument("-w", "--workers", type=_positive, default=20,
                     help="Devices in parallel (default: 20)")
    run.add_argument("--conn-timeout", type=_positive, default=30,
                     help="Connection timeout in seconds (default: 30)")
    run.add_argument("--timeout", type=_positive, default=180,
                     help="Command timeout in seconds (default: 180)")
    run.add_argument("--retries", type=_non_negative, default=2,
                     help="Reconnect attempts after connection errors (default: 2; never "
                          "after authentication errors)")
    run.add_argument("--backend", choices=("netmiko", "scrapli"), default="netmiko",
                     help="Connection library for inventory files (default: netmiko)")
    run.add_argument("--dry-run", action="store_true",
                     help="Validate inputs and show the plan without connecting")
    from .cli_discovery import cache_args

    cache_args(p)


def _positive(value: str) -> int:
    try:
        n = int(value)
    except ValueError:
        n = 0
    if n < 1:
        raise argparse.ArgumentTypeError(f"must be a positive integer, not {value!r}")
    return n


def _non_negative(value: str) -> int:
    try:
        n = int(value)
    except ValueError:
        n = -1
    if n < 0:
        raise argparse.ArgumentTypeError(f"must be 0 or a positive integer, not {value!r}")
    return n


# --------------------------------------------------------------------------- #
# Dispatch
# --------------------------------------------------------------------------- #
#: CLI-run state shared by the activity commands (the loaded assurance policy)
_STATE: dict[str, Any] = {}


def _load_policy(args: argparse.Namespace) -> Any:
    path = getattr(args, "assurance_policy", None)
    if not path:
        return None
    from .semantic import AssurancePolicy, PolicyError

    try:
        return AssurancePolicy.load(path)
    except PolicyError as exc:
        raise TestbedError(f"--assurance-policy: {exc}") from exc


def dispatch(args: argparse.Namespace) -> int:
    _STATE["policy"] = _load_policy(args)  # invalid policy -> error before connecting
    if args.cmd == "compare":
        return _compare(args)
    if args.cmd == "validate":
        return _validate_cmd(args)
    if args.cmd == "report":
        return _report_cmd(args)
    if args.cmd == "golden":
        from .assurance.golden import GoldenError
        try:
            return _golden_cmd(args)
        except GoldenError as exc:
            raise TestbedError(str(exc)) from exc
    return _collect(args)


def _load_validation(args: argparse.Namespace) -> tuple[Any, list[Any]]:
    """Rules and expected changes, validated before anything else runs."""
    from .validation import load_expected, load_rules

    if not (args.rules or args.expected):
        raise TestbedError("validation needs --rules and/or --expected")
    rules = load_rules(args.rules) if args.rules else None
    expected = load_expected(args.expected)[1] if args.expected else []
    return rules, expected


def _validate_cmd(args: argparse.Namespace) -> int:
    activity = _activity(args.output, args.change)
    rules, expected = _load_validation(args)
    if args.change:
        post = args.snapshot or activity.latest("post")
        pre = args.pre or (activity.latest("pre") if activity.snapshots("pre") else None)
    elif args.snapshot:
        post, pre = args.snapshot, args.pre
    else:
        raise TestbedError("give --snapshot (and optionally --pre), or --change")
    return int(_run_validation(post, pre, rules, expected, activity if args.change else None,
                               strict=args.strict, verify=not args.no_verify,
                               json_path=args.json, assurance=_assurance(args)))


def _assurance(args: argparse.Namespace) -> dict[str, Any]:
    """Snapshot assurance options shared by compare/validate/report/post."""
    if getattr(args, "force_reason", None) and not getattr(args, "force", False):
        raise TestbedError("--force-reason needs --force")
    return {"strict_integrity": bool(getattr(args, "strict_integrity", False)),
            "force": bool(getattr(args, "force", False)),
            "force_reason": getattr(args, "force_reason", None),
            "min_coverage": getattr(args, "min_coverage", None)}


def _run_validation(post_dir: Path, pre_dir: Path | None, rules: Any, expected: list[Any],
                    activity: Any, *, strict: bool, verify: bool,
                    json_path: Path | None, assurance: dict[str, Any] | None = None
                    ) -> ExitCode:
    from .assurance.activity import Activity
    from .logging_setup import activity_log
    from .snapshot import Snapshot
    from .validation import validate

    ctx = activity_log(activity.logs / "validation.log") if isinstance(
        activity, Activity) else _null()
    from .snapshot import compare

    opts = assurance or {}
    strict_int = bool(opts.get("strict_integrity"))
    with ctx:
        post = Snapshot.load(post_dir, verify=verify, strict_integrity=strict_int)
        pre = Snapshot.load(pre_dir, verify=verify,
                            strict_integrity=strict_int) if pre_dir else None
        comparison = compare(pre, post, policy="activity", force=bool(opts.get("force")),
                             force_reason=opts.get("force_reason"),
                             assurance_policy=_STATE.get("policy")) if pre else None
        report = validate(post, pre=pre, rules=rules, expected=expected, strict=strict,
                          comparison=comparison, min_coverage=opts.get("min_coverage"))
        for r in report.results:
            if r.status.severity >= report.status.severity and r.status.value != "PASS":
                log.info("%s %s/%s %s: %s", r.status.value, r.device, r.feature, r.path,
                         r.message)
        log.info("validation status=%s", report.status.value)
    _banner("NETFISH ACTIVITY VALIDATION")
    _kv([("Change ID", post.change_id or "-"), ("PRE", pre_dir or "-"), ("POST", post_dir)])
    print()
    print(report)
    data = json.dumps({**report.to_dict(), "post_snapshot_id": post.snapshot_id,
                       "pre_snapshot_id": pre.snapshot_id if pre else None},
                      indent=2, ensure_ascii=False, default=str)
    if isinstance(activity, Activity):
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        out_dir = activity.root / "Validations"
        out_dir.mkdir(parents=True, exist_ok=True)
        out = out_dir / f"validation_{stamp}.json"
        out.write_text(data, encoding="utf-8")
        (out_dir / f"validation_{stamp}.txt").write_text(str(report), encoding="utf-8")
        print(f"\nValidation saved to {out}")
    if json_path:
        json_path.write_text(data, encoding="utf-8")
    return report.exit_code


def _password(args: argparse.Namespace) -> str | None:
    if args.password:
        print("warning: a password given with -p/--password is visible in shell history and "
              f"process lists; prefer the prompt or ${PASSWORD_ENV}", file=sys.stderr)
        return str(args.password)
    env = os.environ.get(PASSWORD_ENV)
    if env:
        return env
    if sys.stdin.isatty():
        return getpass.getpass(f"Password for {args.username}: ")
    raise TestbedError(f"no password: use the prompt (interactive terminal), ${PASSWORD_ENV} "
                       "or -p")


def _devices(args: argparse.Namespace, pre_platforms: dict[str, str] | None = None
             ) -> list[Any]:
    from . import inventory
    from .testbed import load

    sources = sum(bool(x) for x in (args.host, args.host_file, args.testbed))
    if sources != 1:
        raise TestbedError("give exactly one of -ho/--host, -hf/--host-file or -t/--testbed")
    password: str | None = None
    if args.testbed:
        if args.username or args.password:
            raise TestbedError("-u/-p are not used with -t: put credentials in the testbed")
        tb = load(args.testbed, allow_plaintext=args.allow_plaintext)
    else:
        if args.host_file:
            records = inventory.read_records(args.host_file)
        else:
            hosts = [h.strip() for item in args.host for h in item.split(",") if h.strip()]
            records = inventory.parse_txt("\n".join(hosts), "--host")
        records = inventory.validate(records, platform=args.platform, require_platform=False)
        if not args.username:
            raise TestbedError("-u/--username is required with an inventory file or --host")
        settings = _backend_settings(args)
        password = None if args.dry_run else _password(args)
        tb = inventory.build_testbed(records, username=args.username, password=password,
                                     enable_password=os.environ.get(ENABLE_ENV),
                                     backend=args.backend, settings=settings)
    devices = [tb[n] for n in args.devices] if args.devices else list(tb)
    if not devices:
        raise TestbedError("no devices selected")
    if not args.dry_run:
        from .cli_discovery import resolve_devices

        devices = resolve_devices(
            devices, username=args.username, password=password,
            platform=args.platform, args=args, workers=args.workers,
            conn_timeout=args.conn_timeout, pre_platforms=pre_platforms)
    return devices


def _pre_platforms(args: argparse.Namespace, activity: Any, pre_dir: Path | None
                   ) -> dict[str, str]:
    """Platforms recorded in the PRE snapshot: POST reuses the PRE identities."""
    from .snapshot import Snapshot

    path = pre_dir or (activity.latest("pre") if activity.snapshots("pre") else None)
    if path is None:
        return {}
    try:
        pre = Snapshot.load(path)
    except SnapshotError as exc:
        log.warning("PRE snapshot %s not reusable for platforms: %s", path, exc)
        return {}
    return {d: r.os for d, r in pre.records().items() if r.os and r.connected}


def _backend_settings(args: argparse.Namespace) -> dict[str, Any]:
    if args.backend == "scrapli":
        return {"timeout_socket": args.conn_timeout, "timeout_transport": args.conn_timeout}
    return {"conn_timeout": args.conn_timeout}


def _commands(args: argparse.Namespace) -> list[str]:
    cmds = list(args.commands)
    if args.command_file:
        cmds += read_command_file(args.command_file)
    unsafe = [c for c in cmds if not is_read_only(c)]
    if unsafe:
        raise TestbedError("only read-only commands (show, display, dir, ping, traceroute, "
                           "tmsh show/list) are allowed in snapshots; refused: "
                           + "; ".join(repr(c) for c in unsafe))
    return list(dict.fromkeys(cmds))


def _collect(args: argparse.Namespace) -> int:
    from .logging_setup import activity_log
    from .ops import get_feature
    from .profiles import load_profile
    from .snapshot import take_snapshot

    phase = args.cmd
    activity = _activity(args.output, args.change)
    profile = load_profile(args.profile) if args.profile else None  # validated up front
    features = list(dict.fromkeys(args.features or ([] if profile else DEFAULT_FEATURES)))
    for f in features:
        get_feature(f)  # unknown feature -> error before connecting
    commands = _commands(args)
    backup = True if args.backup else None  # None: the profile decides
    try:
        target = activity.new_snapshot_target(phase, overwrite=args.overwrite,
                                              timestamp=args.timestamp)
    except SnapshotExistsError:
        if not _confirm(f"{activity.snapshot_dir(phase)} already exists. Overwrite it?"):
            raise
        target = activity.new_snapshot_target(phase, overwrite=True)
        args.overwrite = True
    except SnapshotError as exc:
        raise TestbedError(str(exc)) from exc
    pre_dir: Path | None = None
    rules: Any = None
    expected: list[Any] = []
    validating = phase == "post" and bool(args.validate or args.rules or args.expected)
    if validating:
        rules, expected = _load_validation(args)
    report_formats = _parse_formats(args.report) if phase == "post" and args.report else []
    converge = phase == "post" and args.wait_convergence
    if converge:
        if not validating:
            raise TestbedError("--wait-convergence needs --rules and/or --expected")
        if (args.convergence_attempts < 1 or args.convergence_interval < 0
                or args.convergence_timeout <= 0):
            raise TestbedError("--convergence-attempts must be >= 1, --convergence-interval "
                               ">= 0 and --convergence-timeout > 0")
    if phase == "post" and (args.compare or validating):
        pre_dir = args.pre or activity.latest("pre")  # fail early if there is no PRE
    devices = _devices(args, _pre_platforms(args, activity, pre_dir) if phase == "post"
                       else None)

    _banner(f"NETFISH {phase.upper()} SNAPSHOT")
    all_features = list(dict.fromkeys([*features, *(profile.features if profile else [])]))
    n_commands = len(set(commands) | set(profile.all_commands() if profile else []))
    do_backup = bool(args.backup or (profile and profile.backup))
    _kv([("Change ID", args.change or "-"), ("Profile", profile.name if profile else "-"),
         ("Devices", len(devices)), ("Features", ", ".join(all_features) or "-"),
         ("Commands", n_commands), ("Configuration backup", "yes" if do_backup else "no"),
         ("Workers", args.workers), ("Output", target)])
    if args.dry_run:
        for dev in devices:
            print(f"    {dev.name:<24} {dev.os if dev.os != 'unknown' else 'auto':<8} "
                  f"{next(iter(dev.connections.values())).address or '-'}")
        print("\n[dry-run] nothing was collected")
        return int(ExitCode.OK)

    log_path = activity.logs / f"{phase}.log"
    started = time.monotonic()
    convergence: list[tuple[str, str]] = []

    def collect() -> Any:
        snap = take_snapshot(devices, features=features, commands=commands,
                             workers=args.workers, change_id=args.change, label=phase,
                             retries=args.retries, profile=profile, backup=backup,
                             command_timeout=args.timeout, backup_timeout=args.backup_timeout)
        for dev in devices:
            try:
                dev.disconnect()
            except Exception as exc:  # cleanup must not hide results
                log.warning("%s: disconnect failed: %s", dev.name, exc)
        return snap

    with activity_log(log_path):
        log.info("%s snapshot: change=%s devices=%d features=%s commands=%d", phase,
                 args.change, len(devices), features, len(commands))
        if converge:
            snap, convergence = _wait_convergence(args, activity, collect, pre_dir, rules,
                                                  expected)
        else:
            snap = collect()
        path = snap.save(target, overwrite=args.overwrite)
        log.info("snapshot saved to %s status=%s", path, snap.status.value)

    from .cli import _print_capture

    print()
    _print_capture(snap, max_errors=10)
    summary = snap.summary()
    _banner("SUMMARY")
    _kv([("Status", snap.status.value),
         ("Devices", f"{len(summary['devices_connected'])} connected, "
                     f"{len(summary['devices_failed'])} failed"),
         ("Items", f"{summary['items_ok']} ok, {summary['items_failed']} failed"),
         ("Snapshot", path), ("Log", log_path), *convergence,
         ("Execution time", _hms(time.monotonic() - started))])
    code = snap.exit_code()
    opts = _assurance(args) if phase == "post" else {}
    if pre_dir is not None and not validating:
        print()
        code = worst_exit(code, _run_compare(pre_dir, path, activity, exclude=[],
                                             verify=True, json_path=None, **_cmp_opts(opts)))
    if validating:
        print()
        code = worst_exit(code, _run_validation(path, pre_dir, rules, expected, activity,
                                                strict=args.strict, verify=True,
                                                json_path=None, assurance=opts))
    if report_formats:
        print()
        _write_report(path, pre_dir or (activity.latest("pre") if activity.snapshots("pre")
                                        else None), activity, report_formats,
                      **_cmp_opts(opts))
    return int(code)


def _golden_cmd(args: argparse.Namespace) -> int:
    from .assurance.golden import GoldenStore

    store = GoldenStore(args.store)
    cmd = args.golden_cmd
    if cmd == "list":
        goldens = store.entries()
        if not goldens:
            print(f"no golden snapshots in {store.root}")
            return int(ExitCode.OK)
        from .cli import _table
        _table(("Name", "Created", "Devices", "Source status", "Description"),
               [(g.name, str(g.meta.get("created_at", "")), str(len(g.meta.get("devices", []))),
                 str((g.meta.get("source") or {}).get("status", "")),
                 str(g.meta.get("description", ""))) for g in goldens])
        return int(ExitCode.OK)
    if cmd == "create":
        source = args.source or (_activity(args.output, args.change).latest("post")
                                 if args.change else None)
        if source is None:
            raise TestbedError("give --from SNAPSHOT or --change")
        golden = store.create(args.name, source, description=args.description,
                              overwrite=args.overwrite, allow_partial=args.allow_partial)
        print(f"Golden snapshot {golden.name!r} saved to {golden.path} "
              f"({len(golden.meta.get('devices', []))} device(s))")
        return int(ExitCode.OK)
    if cmd == "compare":
        golden = store.get(args.name)
        activity = _activity(args.output, args.change) if args.change else None
        post = args.snapshot or (activity.latest("post") if activity is not None else None)
        if post is None:
            raise TestbedError("give --snapshot SNAPSHOT or --change")
        print(f"Golden: {golden.name} ({golden.meta.get('description') or 'no description'})")
        return int(_run_compare(golden.snapshot_dir, post, activity, exclude=args.exclude,
                                verify=True, json_path=args.json, policy="golden",
                                strict_integrity=args.strict_integrity))
    if cmd == "export":
        print(f"Exported to {store.export(args.name, args.dest)}")
        return int(ExitCode.OK)
    if cmd == "import":
        golden = store.import_(args.archive, name=args.name, overwrite=args.overwrite)
        print(f"Imported golden snapshot {golden.name!r} into {golden.path}")
        return int(ExitCode.OK)
    # delete
    golden = store.get(args.name)
    if not args.yes:
        if not sys.stdin.isatty():
            raise TestbedError("refusing to delete without confirmation: add --yes")
        if not _confirm(f"Delete golden snapshot {golden.name!r} ({golden.path})?"):
            print("cancelled")
            return int(ExitCode.OK)
    store.delete(args.name)
    print(f"Deleted golden snapshot {golden.name!r}")
    return int(ExitCode.OK)


def _report_cmd(args: argparse.Namespace) -> int:
    formats = _parse_formats(args.format)
    activity = _activity(args.output, args.change) if args.change else None
    if activity is not None:
        post_dir = args.snapshot or activity.latest("post")
        pre_dir = args.pre or (activity.latest("pre") if activity.snapshots("pre") else None)
    elif args.snapshot:
        post_dir, pre_dir = args.snapshot, args.pre
    else:
        raise TestbedError("give --snapshot (and optionally --pre), or --change")
    return _write_report(post_dir, pre_dir, activity, formats, validation_path=args.validation,
                         dest=args.dest, title=args.title, verify=not args.no_verify,
                         redaction=args.redaction, **_cmp_opts(_assurance(args)))


def _parse_formats(value: str) -> list[str]:
    from .reports import FORMATS

    formats = [f.strip().lower() for f in value.split(",") if f.strip()]
    bad = [f for f in formats if f not in FORMATS]
    if not formats or bad:
        raise TestbedError(f"invalid report format(s) {', '.join(bad) or repr(value)}; "
                           f"available: {', '.join(FORMATS)}")
    if "xlsx" in formats:
        from .reports.excel import require_openpyxl
        try:
            require_openpyxl()
        except NetfishError as exc:
            raise TestbedError(str(exc)) from exc
    return formats


def _cmp_opts(opts: dict[str, Any]) -> dict[str, Any]:
    return {k: opts[k] for k in ("strict_integrity", "force", "force_reason") if k in opts}


def _write_report(post_dir: Path, pre_dir: Path | None, activity: Any, formats: list[str], *,
                  validation_path: Path | None = None, dest: Path | None = None,
                  title: str | None = None, verify: bool = True,
                  redaction: str = "redacted", strict_integrity: bool = False,
                  force: bool = False, force_reason: str | None = None) -> int:
    from .reports import build_report, write_reports
    from .snapshot import Snapshot, compare

    post = Snapshot.load(post_dir, verify=verify, strict_integrity=strict_integrity)
    pre = Snapshot.load(pre_dir, verify=verify,
                        strict_integrity=strict_integrity) if pre_dir else None
    comparison = compare(pre, post, policy="activity", force=force,
                         force_reason=force_reason,
                         assurance_policy=_STATE.get("policy")) if pre is not None else None
    validation = _find_validation(validation_path, activity, post.snapshot_id)
    report = build_report(post, pre=pre, comparison=comparison, validation=validation,
                          post_path=post_dir, pre_path=pre_dir, title=title,
                          redaction=redaction)  # type: ignore[arg-type]
    dest = dest or (activity.root / "Reports" if activity is not None else Path("."))
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    files = write_reports(report, dest, formats, stem=f"report_{stamp}")
    print(f"Report status: {report['status']} (exit code {report['exit_code']})")
    if validation is None:
        print("note: no validation of this POST snapshot found; the report shows the "
              "comparison only")
    for f in files:
        print(f"  {f}")
    return int(report["exit_code"])


def _find_validation(path: Path | None, activity: Any, post_id: str) -> dict[str, Any] | None:
    """An explicit validation JSON, or the latest one of the activity for this POST."""
    def read(p: Path) -> dict[str, Any]:
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise TestbedError(f"{p}: not a validation JSON: {exc}") from exc
        if not isinstance(data, dict) or "status" not in data or "results" not in data:
            raise TestbedError(f"{p}: not a validation JSON")
        return data

    if path is not None:
        data = read(path)
        if data.get("post_snapshot_id") not in (None, post_id):
            raise TestbedError(f"{path} validated another POST snapshot "
                               f"({data['post_snapshot_id']})")
        return data
    if activity is None:
        return None
    for p in sorted((activity.root / "Validations").glob("validation_*.json"), reverse=True):
        data = read(p)
        if data.get("post_snapshot_id") == post_id:
            return data
    return None


#: replaced in tests
_sleep = time.sleep


def _wait_convergence(args: argparse.Namespace, activity: Any, collect: Callable[[], Any],
                      pre_dir: Path | None, rules: Any, expected: list[Any]
                      ) -> tuple[Any, list[tuple[str, str]]]:
    """Collect POST until the validation passes, the attempts run out or time is up.

    Every attempt is saved under ``<CHANGE>/Convergence/<UTC timestamp>/attempt_NN``
    with its validation result (``attempt_NN_validation.json``), so the path to
    convergence (or the lack of it) is evidence. The last attempt is returned; the caller
    saves it as the POST snapshot.
    """
    from .snapshot import Snapshot
    from .validation import validate

    pre = Snapshot.load(pre_dir) if pre_dir else None
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    root = activity.root / "Convergence" / stamp
    deadline = time.monotonic() + args.convergence_timeout
    attempt = 0
    while True:
        attempt += 1
        snap = collect()
        report = validate(snap, pre=pre, rules=rules, expected=expected, strict=args.strict)
        code = report.exit_code
        snap.save(root / f"attempt_{attempt:02d}")
        (root / f"attempt_{attempt:02d}_validation.json").write_text(
            json.dumps(report.to_dict(), indent=2, ensure_ascii=False, default=str),
            encoding="utf-8")
        counts = ", ".join(f"{k} {v}" for k, v in report.counts().items()
                           if v and k not in ("PASS", "EXPECTED", "SKIP"))
        line = (f"Convergence attempt {attempt}/{args.convergence_attempts}: "
                f"{report.status.value}" + (f" ({counts})" if counts else ""))
        log.info(line)
        print(line)
        if code is ExitCode.OK:
            return snap, [("Convergence", f"converged after {attempt} attempt(s)"),
                          ("Convergence evidence", str(root))]
        remaining = deadline - time.monotonic()
        if attempt >= args.convergence_attempts or remaining <= args.convergence_interval:
            reason = ("attempts exhausted" if attempt >= args.convergence_attempts
                      else "timeout")
            log.info("not converged after %d attempt(s): %s", attempt, reason)
            return snap, [("Convergence",
                           f"NOT converged after {attempt} attempt(s) ({reason})"),
                          ("Convergence evidence", str(root))]
        print(f"    waiting {args.convergence_interval:g}s before the next collection...")
        _sleep(args.convergence_interval)


def _activity(output: Path, change: str | None) -> Any:
    from .assurance.activity import Activity

    try:
        return Activity.create(output, change)
    except SnapshotError as exc:  # invalid change ID: a usage error
        raise TestbedError(str(exc)) from exc


def _compare(args: argparse.Namespace) -> int:
    activity = _activity(args.output, args.change)
    if args.change and not (args.pre and args.post):
        pre = args.pre or activity.latest("pre")
        post = args.post or activity.latest("post")
    elif args.pre and args.post:
        pre, post = args.pre, args.post
    else:
        raise TestbedError("give --pre and --post, or --change")
    return int(_run_compare(pre, post, activity if args.change else None,
                            exclude=args.exclude, verify=not args.no_verify,
                            json_path=args.json, **_cmp_opts(_assurance(args))))


def _run_compare(pre: Path, post: Path, activity: Any, *, exclude: list[str], verify: bool,
                 json_path: Path | None, policy: str = "activity",
                 strict_integrity: bool = False, force: bool = False,
                 force_reason: str | None = None) -> ExitCode:
    from .assurance.activity import Activity
    from .logging_setup import activity_log
    from .snapshot import compare

    log_ctx = activity_log(activity.logs / "comparison.log") if isinstance(
        activity, Activity) else _null()
    with log_ctx:
        log.info("compare pre=%s post=%s", pre, post)
        if force:
            log.warning("comparison forced: %s", force_reason or "no reason given")
        report = compare(pre, post, exclude=exclude, verify=verify, policy=policy,
                         strict_integrity=strict_integrity, force=force,
                         force_reason=force_reason, assurance_policy=_STATE.get("policy"))
        log.info("comparison status=%s issues=%d assurance=%s", report.status.value,
                 len(report.issues), report.assurance_status)
    _banner("NETFISH PRE/POST COMPARISON")
    _kv([("PRE", pre), ("POST", post)])
    print()
    print(report)
    data = json.dumps(report.to_dict(), indent=2, ensure_ascii=False, default=str)
    if isinstance(activity, Activity):
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        activity.diffs.mkdir(parents=True, exist_ok=True)
        out = activity.diffs / f"compare_{stamp}.json"
        out.write_text(data, encoding="utf-8")
        (activity.diffs / f"compare_{stamp}.txt").write_text(str(report), encoding="utf-8")
        print(f"\nComparison saved to {out}")
    if json_path:
        json_path.write_text(data, encoding="utf-8")
    return report.exit_code


class _null:
    def __enter__(self) -> None:
        return None

    def __exit__(self, *exc: object) -> None:
        return None


def _confirm(question: str) -> bool:
    from .cli import _confirm as confirm

    return confirm(question)


def _banner(title: str) -> None:
    line = "=" * 68
    print(f"{line}\n{title.center(68).rstrip()}\n{line}")


def _kv(rows: list[tuple[str, Any]]) -> None:
    for key, value in rows:
        print(f"    {key:<22}: {value}")



def _hms(seconds: float) -> str:
    s = int(round(seconds))
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"

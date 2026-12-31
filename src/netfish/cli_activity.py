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


def read_command_specs(path: Path) -> tuple[list[str], dict[str, float]]:
    """Commands of a command file and their per-command timeouts (0.3.2).

    A text file has one command per line (``#`` / ``!`` comments). A YAML file
    (``.yaml`` / ``.yml``) has ``commands:`` with strings or
    ``{command: ..., timeout: seconds}`` entries.
    """
    if not path.is_file():
        raise TestbedError(f"command file not found: {path}")
    text = path.read_text(encoding="utf-8-sig")
    out: list[str] = []
    timeouts: dict[str, float] = {}
    if path.suffix.lower() in (".yaml", ".yml"):
        import yaml

        try:
            data = yaml.safe_load(text) or {}
        except yaml.YAMLError as exc:
            raise TestbedError(f"{path}: invalid YAML: {exc}") from exc
        items = data.get("commands") if isinstance(data, dict) else data
        if not isinstance(items, list):
            raise TestbedError(f"{path}: expected a 'commands:' list")
        for it in items:
            if isinstance(it, str):
                cmd, tmo = it, None
            elif isinstance(it, dict) and it.get("command"):
                cmd, tmo = str(it["command"]), it.get("timeout")
            else:
                raise TestbedError(f"{path}: invalid command entry {it!r}")
            cmd = " ".join(cmd.split())
            out.append(cmd)
            if tmo is not None:
                try:
                    value = float(tmo)
                except (TypeError, ValueError) as exc:
                    raise TestbedError(f"{path}: {cmd!r}: timeout must be a number") from exc
                if value <= 0:
                    raise TestbedError(f"{path}: {cmd!r}: timeout must be > 0")
                timeouts[cmd] = value
        return out, timeouts
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith(("#", "!")):
            out.append(line)
    return out, timeouts


def read_command_file(path: Path) -> list[str]:
    return read_command_specs(path)[0]


def _file_record(path: Path | str | None, *, content: bool = True) -> dict[str, Any] | None:
    """Path, SHA-256 and (optionally) content of an input file, for POST --reuse-pre.

    Content is kept only for files that hold no credentials (profiles, command
    files, rules, expected changes, assurance policies); a testbed keeps only its
    checksum."""
    if not path:
        return None
    import hashlib

    p = Path(path)
    if not p.is_file():
        return {"path": str(path), "sha256": None}
    data = p.read_bytes()
    rec: dict[str, Any] = {"path": str(p.resolve()), "sha256": hashlib.sha256(data).hexdigest()}
    if content:
        rec["content"] = data.decode("utf-8-sig", errors="replace")
    return rec


# --------------------------------------------------------------------------- #
# Parser
# --------------------------------------------------------------------------- #
def add_parsers(sub: Any) -> None:
    snapshot = sub.add_parser("snapshot", help="Create a labeled standalone snapshot")
    _collection_args(snapshot)
    snapshot.add_argument("--label", default="timestamp",
                          help="PRE, POST, GOLDEN or custom label (default: timestamp)")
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
            p.add_argument("--reuse-pre", action="store_true",
                           help="Reuse the PRE settings: devices, profile, features, "
                                "commands, timeouts and validation files (never passwords; "
                                "platforms and capabilities are verified again)")
            p.add_argument("--use-current-files", action="store_true",
                           help="With --reuse-pre: when a PRE input file (profile, rules, "
                                "expected changes, assurance policy) changed since PRE, use "
                                "the current file instead of the copy stored in the PRE")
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
                     help="Validate inputs and show the collection plan of every device "
                          "without collecting (add --discover to identify unknown platforms "
                          "first, read-only)")
    c31 = p.add_argument_group("collection intelligence (0.3.1)")
    c31.add_argument("--discover", action="store_true",
                     help="With --dry-run: identify the platform of devices without one "
                          "(read-only commands) to show their exact plan")
    c31.add_argument("--no-progress", action="store_true",
                     help="Do not draw live progress bars (they need Rich and a terminal)")
    c31.add_argument("--no-auto-learn", action="store_true",
                     help="Do not build models automatically from the collected commands")
    c31.add_argument("--command-retries", type=_non_negative, default=0, metavar="N",
                     help="Retry a command that timed out N times (default: 0, max 3). "
                          "Authentication errors are never retried")
    c31.add_argument("--parser-order", metavar="LIST",
                     help="Parser candidates in order, comma-separated: native, plugin, "
                          "ntc, genie (default: native,plugin,ntc,genie)")
    c31.add_argument("--command-registry", type=Path, action="append", default=[],
                     metavar="YAML", help="Extra command registry file (repeatable)")
    c31.add_argument("--resume", action="store_true",
                     help="Resume an interrupted collection of this phase: devices already "
                          "collected successfully are reused, the rest are collected")
    c31.add_argument("--retry-failed", nargs="?", const="latest", metavar="SNAPSHOT",
                     help="Collect again only the devices that failed or are incomplete in "
                          "SNAPSHOT (default: latest of this phase) and merge them into it. "
                          "Devices that failed authentication are skipped (account lockout)")
    c31.add_argument("--retry-auth", action="store_true",
                     help="With --retry-failed: also retry devices that failed authentication")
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
    """The password, asked once per run (a recursive discovery collects in rounds)."""
    cache = getattr(args, "_password_cache", None)
    if cache is None:
        return _read_password(args)
    if "password" not in cache:
        cache["password"] = _read_password(args)
    return cache["password"]  # type: ignore[no-any-return]


def _read_password(args: argparse.Namespace) -> str | None:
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

    reuse = getattr(args, "_reuse_records", None)
    sources = sum(bool(x) for x in (args.host, args.host_file, args.testbed, reuse))
    if sources != 1:
        raise TestbedError("give exactly one of -ho/--host, -hf/--host-file or -t/--testbed")
    password: str | None = None
    if args.testbed:
        if args.username or args.password:
            raise TestbedError("-u/-p are not used with -t: put credentials in the testbed")
        tb = load(args.testbed, allow_plaintext=args.allow_plaintext)
    else:
        if reuse:
            records = [inventory.InventoryRecord(r["name"], r["address"], r.get("platform"),
                                                 r.get("port"), "pre-snapshot") for r in reuse]
        elif args.host_file:
            records = inventory.read_records(args.host_file)
        else:
            hosts = [h.strip() for item in args.host for h in item.split(",") if h.strip()]
            records = inventory.parse_txt("\n".join(hosts), "--host")
        records = inventory.validate(records, platform=args.platform, require_platform=False)
        connecting = not args.dry_run or getattr(args, "discover", False)
        lookup = getattr(args, "_credentials_for", None)  # credential profiles (0.3.3)
        own = {r.name: c for r in records if (c := lookup(r, connecting))} if lookup else {}
        shared = any(r.name not in own for r in records)  # someone needs -u and the password
        if shared and not args.username:
            raise TestbedError("-u/--username is required with an inventory file or --host")
        settings = _backend_settings(args)
        password = _password(args) if shared and connecting else None
        tb = inventory.build_testbed(records, username=args.username, password=password,
                                     enable_password=os.environ.get(ENABLE_ENV),
                                     backend=args.backend, settings=settings,
                                     credentials=own)
    devices = [tb[n] for n in args.devices] if args.devices else list(tb)
    if not devices:
        raise TestbedError("no devices selected")
    if not args.dry_run or getattr(args, "discover", False):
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


def _command_timeouts(args: argparse.Namespace) -> dict[str, float]:
    out = dict(getattr(args, "_reuse_timeouts", None) or {})
    if args.command_file:
        out.update(read_command_specs(args.command_file)[1])
    return out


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


_DEFAULTS = {"timeout": 180, "backup_timeout": 600, "conn_timeout": 30, "retries": 2,
             "workers": 20, "backend": "netmiko"}


def _apply_reuse_pre(args: argparse.Namespace, activity: Any) -> Path:
    """POST --reuse-pre: take what the user did not give from the PRE settings."""
    from .snapshot import Snapshot

    pre_dir = args.pre or activity.latest("pre")
    pre = Snapshot.load(pre_dir, verify=True)
    st = pre.collection or {}
    if not st:
        raise TestbedError(f"{pre_dir}: the PRE snapshot has no reusable settings (taken "
                           "with netfish < 0.3.1); give the options explicitly")
    used: list[str] = []
    if not (args.host or args.host_file or args.testbed):
        if st.get("testbed") and Path(st["testbed"]).is_file():
            args.testbed = Path(st["testbed"])
            used.append(f"testbed {args.testbed}")
        elif st.get("inventory"):
            args._reuse_records = st["inventory"]
            used.append(f"{len(st['inventory'])} devices")
        else:
            raise TestbedError("the PRE device list cannot be reused (testbed file moved?); "
                               "give -t/-hf/-ho")
    if not args.devices and st.get("devices"):
        args.devices = list(st["devices"])
    if not args.username and st.get("username") and not args.testbed:
        args.username = st["username"]
        used.append(f"username {args.username}")
    if not args.profile and st.get("profile_source"):
        args.profile = st["profile_source"]
        used.append(f"profile {args.profile}")
    if not args.features and st.get("features"):
        args.features = list(st["features"])
        used.append("features")
    if not args.commands and not args.command_file and st.get("commands"):
        args.commands = list(st["commands"])
        used.append(f"{len(args.commands)} custom commands")
    if st.get("command_timeouts") and not args.command_file:
        args._reuse_timeouts = dict(st["command_timeouts"])
    if st.get("backup") and not args.backup:
        args.backup = True
    if not args.parser_order and st.get("parser_order"):
        args.parser_order = st["parser_order"]
    if st.get("auto_learn") is False:
        args.no_auto_learn = True
    for key in ("timeout", "backup_timeout", "conn_timeout", "retries", "workers", "backend"):
        if getattr(args, key, None) == _DEFAULTS[key] and st.get(f"cli_{key}") is not None:
            setattr(args, key, st[f"cli_{key}"])
    if not args.command_retries and st.get("command_retries"):
        args.command_retries = int(st["command_retries"])
    files = st.get("files") or {}
    val = st.get("validation") or {}
    keep = Path(pre_dir).resolve().parent / ".reuse-pre"
    for attr, kind, label in (("rules", "rules", "rules"),
                              ("expected", "expected", "expected changes"),
                              ("assurance_policy", "assurance_policy", "assurance policy")):
        if not hasattr(args, attr) or getattr(args, attr):
            continue  # given explicitly: that is the override
        path = _reuse_file(files.get(kind), (val.get(kind) if kind != "assurance_policy"
                                             else None), keep, kind, args)
        if path is not None:
            setattr(args, attr, path)
            used.append(f"{label} {path}")
    if args.profile and files.get("profile"):
        rec = files["profile"]
        if Path(str(args.profile)).suffix.lower() in (".yaml", ".yml"):
            path = _reuse_file(rec, str(args.profile), keep, "profile", args)
            if path is not None:
                args.profile = str(path)
        elif rec.get("sha256"):
            import hashlib

            from .profiles import _builtin_dir

            entry = _builtin_dir().joinpath(f"{str(args.profile).lower()}.yaml")
            now_sha = (hashlib.sha256(entry.read_bytes()).hexdigest() if entry.is_file()
                       else None)
            if now_sha != rec["sha256"] and rec.get("content"):
                if getattr(args, "use_current_files", False):
                    print(f"  note: built-in profile {args.profile!r} changed since PRE; "
                          "using the current one (--use-current-files)")
                else:
                    keep.mkdir(parents=True, exist_ok=True)
                    copy = keep / f"profile_{str(args.profile).lower()}.yaml"
                    copy.write_text(rec["content"], encoding="utf-8")
                    print(f"  note: built-in profile {args.profile!r} changed since PRE; "
                          f"using the PRE copy {copy} (--use-current-files to override)")
                    args.profile = str(copy)
    tb = files.get("testbed")
    if tb and args.testbed and tb.get("sha256"):
        now = _file_record(args.testbed, content=False) or {}
        if now.get("sha256") and now["sha256"] != tb["sha256"]:
            print(f"  warning: testbed {args.testbed} changed since PRE (checksum differs); "
                  "device identities are verified again")
    if not args.change and pre.change_id:
        args.change = pre.change_id
    print(f"Reusing PRE settings from {pre_dir}: {', '.join(used) or 'timeouts only'} "
          "(passwords are never stored: give them again; platforms and capabilities are "
          "verified again)")
    args.pre = pre_dir
    return Path(pre_dir)


def _reuse_file(rec: dict[str, Any] | None, legacy: str | None, keep: Path, kind: str,
                args: argparse.Namespace) -> Path | None:
    """The file to use on POST for a PRE input file: the original when unchanged,
    else the copy stored in the PRE (or the current file with --use-current-files)."""
    if rec is None:
        if legacy and Path(legacy).is_file():
            return Path(legacy)  # snapshot from 0.3.1: path only
        return None
    path = Path(rec["path"]) if rec.get("path") else None
    now = _file_record(path, content=False) if path else None
    if now and now.get("sha256") and now["sha256"] == rec.get("sha256"):
        return path
    if now and now.get("sha256") and getattr(args, "use_current_files", False):
        print(f"  note: {kind} {path} changed since PRE; using the current file "
              "(--use-current-files)")
        return path
    if rec.get("content") is None:
        return path if path and path.is_file() else None
    keep.mkdir(parents=True, exist_ok=True)
    copy = keep / f"{kind}{(path.suffix if path else '') or '.yaml'}"
    copy.write_text(rec["content"], encoding="utf-8")
    state = "changed" if now and now.get("sha256") else "is missing"
    print(f"  note: {kind} {path} {state} since PRE; using the PRE copy {copy} "
          "(--use-current-files to take the current file)")
    return copy


def _collection_settings(args: argparse.Namespace, devices: list[Any]) -> dict[str, Any]:
    """What POST --reuse-pre needs. Never passwords or other secrets."""
    from .normalize import NORMALIZATION_VERSION
    from .parsing.user import registered_dirs

    prof_file = None
    if args.profile:
        pp = Path(str(args.profile))
        if pp.suffix.lower() in (".yaml", ".yml") or pp.is_file():
            prof_file = pp
        else:
            from .profiles import _builtin_dir

            entry = _builtin_dir().joinpath(f"{str(args.profile).lower()}.yaml")
            prof_file = Path(str(entry)) if entry.is_file() else None
    st: dict[str, Any] = {
        "files": {k: v for k, v in {
            "profile": _file_record(prof_file),
            "command_file": _file_record(args.command_file),
            "rules": _file_record(getattr(args, "rules", None)),
            "expected": _file_record(getattr(args, "expected", None)),
            "assurance_policy": _file_record(getattr(args, "assurance_policy", None)),
            "testbed": _file_record(args.testbed, content=False),
        }.items() if v},
        "command_timeouts": _command_timeouts(args),
        "parser_dirs": [str(d.get("path")) for d in registered_dirs()],
        "normalization_version": NORMALIZATION_VERSION,
        "devices": [d.name for d in devices] if args.devices else [],
        "profile_source": str(args.profile) if args.profile else None,
        "command_file": str(args.command_file) if args.command_file else None,
        **{f"cli_{k}": getattr(args, k, None) for k in _DEFAULTS},
        "parser_order": args.parser_order, "auto_learn": not args.no_auto_learn,
        "validation": {"rules": str(getattr(args, "rules", None) or "") or None,
                       "expected": str(getattr(args, "expected", None) or "") or None},
    }
    if args.testbed:
        st["testbed"] = str(Path(args.testbed).resolve())
    else:
        st["username"] = args.username
        st["inventory"] = [
            {"name": d.name, "address": next(iter(d.connections.values())).address,
             "port": getattr(next(iter(d.connections.values())), "port", None),
             "platform": d.os if d.os != "unknown" else None} for d in devices]
    return st


def _print_plans(devices: list[Any], features: list[str], commands: list[str],
                 profile: Any, do_backup: bool) -> None:
    from .cli import _table
    from .collection.plan import build_plan
    from .profiles import BACKUP_COMMANDS, Profile

    def decide(pc: Any) -> str | None:
        if pc.requires:
            return ("optional: runs only if " + "/".join(pc.requires)
                    + " is detected (read-only check at collection time)")
        return None

    total = 0
    for dev in devices:
        print()
        if dev.os in ("", "unknown", None):
            print(f"  {dev.name} {next(iter(dev.connections.values())).address or '-'}: "
                  "platform auto (not identified yet) - the plan depends on it (use "
                  "--discover for a read-only identification, or give --platform)")
            continue
        prof = profile if isinstance(profile, Profile) else None
        opt = list(prof.optional_features) if prof else []
        feats = list(dict.fromkeys([*features, *(prof.features if prof else []), *opt]))
        plan = build_plan(dev.name, dev.os, features=feats, optional_features=opt,
                          commands=commands, profile=prof, decide=decide,
                          backup_command=BACKUP_COMMANDS.get(dev.os) if do_backup else None)
        c = plan.counts()
        total += c["to_run"]
        print(f"  {dev.name} ({dev.os}): {c['to_run']} command(s) to run, "
              f"{c['deduplicated']} duplicate request(s) merged, {c['required']} required, "
              f"{c['optional']} optional")
        rows = []
        for it in plan.items:
            klass = ("Sensitive" if it.sensitive else "Capability dependent" if it.requires
                     else "High cost" if it.cost == "high" else
                     "Required" if it.required else "Optional")
            rows.append((it.command, it.decision, klass,
                         ", ".join(sorted(set(it.requested) - {it.command})) or "-",
                         ", ".join(sorted({x.split(":", 1)[0] for x in it.sources}))))
        _table(("Command", "Decision", "Class", "Also requested as", "Requested by"), rows)
        for sk in plan.skipped:
            print(f"    skipped: {sk}")
    print(f"\n[dry-run] {total} command(s) planned on {len(devices)} device(s); nothing was "
          "collected")


def _failed_devices(snap: Any, retry_auth: bool) -> tuple[list[str], list[str]]:
    """(devices to collect again, devices skipped because of authentication)."""
    again, auth = [], []
    for name, rec in snap.records().items():
        if rec.connected and rec.status.ok:
            continue
        if rec.connect_status.value == "AUTHENTICATION_ERROR" and not retry_auth:
            auth.append(name)
            continue
        again.append(name)
    return sorted(again), sorted(auth)


def _collect(args: argparse.Namespace) -> int:
    from .collection.checkpoint import CheckpointStore, completed
    from .collection.progress import ProgressTracker, RichProgress
    from .logging_setup import activity_log
    from .ops import get_feature
    from .profiles import load_profile
    from .snapshot import Snapshot, take_snapshot

    phase = args.cmd
    standalone = phase == "snapshot"
    if standalone:
        from .assurance.activity import validate_change_id

        label = validate_change_id(args.label)
        if args.resume or args.retry_failed or args.profile:
            raise TestbedError("snapshot uses labels, not --profile, --resume or --retry-failed")
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        folder_label = "snapshot" if label.lower() == "timestamp" else label
        if label.lower() == "timestamp":
            label = stamp
        if args.change:
            validate_change_id(args.change)
        root = Path(args.output) / args.change if args.change else Path(args.output)
        target = root / "snapshots" / f"{folder_label}_{stamp}"
    else:
        label = phase
    activity = _activity(args.output, args.change)
    reuse_pre: Path | None = None
    if phase == "post" and args.pre and not (args.host or args.host_file or args.testbed) \
            and not getattr(args, "reuse_pre", False):
        # 0.3.2: "netfish post --pre DIR -u admin" reuses the PRE settings
        args.reuse_pre = True
        if str(args.output) == "." and not args.change:
            args.output = _activity_base(Path(args.pre))
    if phase == "post" and getattr(args, "reuse_pre", False):
        reuse_pre = _apply_reuse_pre(args, activity)
        activity = _activity(args.output, args.change)
    if args.command_retries > 3:
        raise TestbedError("--command-retries is limited to 3")
    if args.retry_auth and not args.retry_failed:
        raise TestbedError("--retry-auth needs --retry-failed")
    if args.resume and args.retry_failed:
        raise TestbedError("use either --resume or --retry-failed")
    if args.parser_order:
        from .parsing import set_parser_order

        try:
            set_parser_order([x.strip() for x in args.parser_order.split(",") if x.strip()])
        except ValueError as exc:
            raise TestbedError(f"--parser-order: {exc}") from exc
    registry = None
    if args.command_registry:
        from .collection import get_registry
        from .collection.registry import RegistryError

        registry = get_registry()
        for f in args.command_registry:
            try:
                registry.load_file(f)
            except (RegistryError, OSError) as exc:
                raise TestbedError(f"--command-registry {f}: {exc}") from exc
    profile = load_profile(args.profile) if args.profile else None  # validated up front
    commands = _commands(args)
    # 0.3.2 Custom Commands Mode: a command list without profile or -f runs ONLY those
    # commands (plus discovery); default learn features are added only without both.
    features = list(dict.fromkeys(args.features or (
        [] if profile or commands else DEFAULT_FEATURES)))
    for f in features:
        get_feature(f)  # unknown feature -> error before connecting
    backup = True if args.backup else None  # None: the profile decides
    base: Snapshot | None = None
    retry_only: list[str] = []
    if args.retry_failed:
        src = activity.latest(phase) if args.retry_failed == "latest" else Path(
            args.retry_failed)
        base = Snapshot.load(src, verify=True)
        retry_only, auth_skipped = _failed_devices(base, args.retry_auth)
        target = Path(src)
        print(f"Retrying failed/incomplete devices of {target}: "
              f"{', '.join(retry_only) or 'none'}")
        if auth_skipped:
            print(f"  not retried (authentication failed; use --retry-auth after fixing the "
                  f"credentials): {', '.join(auth_skipped)}")
        if not retry_only:
            print("nothing to retry")
            return int(base.exit_code())
        args.devices = [d for d in (args.devices or retry_only) if d in retry_only]
        args.overwrite = True
    elif not standalone:
        try:
            target = activity.new_snapshot_target(phase, overwrite=args.overwrite or args.resume,
                                                  timestamp=args.timestamp)
        except SnapshotExistsError:
            if not _confirm(f"{activity.snapshot_dir(phase)} already exists. Overwrite it?"):
                raise
            target = activity.new_snapshot_target(phase, overwrite=True)
            args.overwrite = True
        except SnapshotError as exc:
            raise TestbedError(str(exc)) from exc
    run_name = target.name if standalone else phase
    ckpt = CheckpointStore(activity.root / ".checkpoints" / run_name)
    resumed: dict[str, dict[str, Any]] = {}
    if args.resume:
        resumed = {n: d for n, d in ckpt.load().items() if completed(d)}
        print(f"Resuming: {len(resumed)} device(s) already collected "
              f"({', '.join(sorted(resumed)) or '-'}); collecting the rest")
    elif not args.dry_run:
        ckpt.clear()
    pre_dir: Path | None = reuse_pre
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
    if phase == "post" and (args.compare or validating or reuse_pre):
        pre_dir = args.pre or activity.latest("pre")  # fail early if there is no PRE
    all_devices = _devices(args, _pre_platforms(args, activity, pre_dir) if phase == "post"
                           else None)
    devices = [d for d in all_devices if d.name not in resumed]

    _banner("NETFISH CREATE SNAPSHOT" if standalone else f"NETFISH {phase.upper()} SNAPSHOT")
    all_features = list(dict.fromkeys([*features, *(profile.features if profile else [])]))
    plats = sorted({d.os for d in all_devices if d.os not in ("", "unknown")})
    n_commands = len(set(commands) | {c.command for p in plats for c in
                                      (profile.commands_for(p) if profile else [])})
    do_backup = bool(args.backup or (profile and profile.backup))
    _kv(([("Label", label), ("Change ID", args.change or "-")] if standalone else
         [("Change ID", args.change or "-"), ("Profile", profile.name if profile else "-")]) + [
         ("Devices", len(all_devices)), ("Features", ", ".join(all_features) or "-"),
         ("Commands", f"{n_commands} requested" + (f" ({', '.join(plats)})" if plats else "")),
         ("Configuration backup", "yes" if do_backup else "no"),
         ("Workers", args.workers), ("Output", target)])
    if args.dry_run:
        _print_plans(all_devices, features, commands, profile, do_backup)
        return int(ExitCode.OK)

    log_path = activity.logs / f"{run_name}.log"
    started = time.monotonic()
    convergence: list[tuple[str, str]] = []
    tracker = ProgressTracker()
    settings = _collection_settings(args, all_devices)

    def collect() -> Any:
        draw = not args.no_progress and RichProgress.available()
        title = "NETFISH - CREATE SNAPSHOT" if standalone else (
            f"NETFISH - {phase.upper()} ACTIVITY SNAPSHOT")
        ctx = RichProgress(tracker, title=title,
                           info=[("Profile", profile.name if profile else "-"),
                                 ("Devices", len(devices)), ("Workers", args.workers)]
                           ) if draw else _null()
        with ctx:
            tracker.event("discover_total", total=len(devices))
            for _ in devices:
                tracker.event("discovered")
            snap = take_snapshot(
                devices, features=features, commands=commands, workers=args.workers,
                change_id=args.change, label=label, retries=args.retries, profile=profile,
                backup=backup, command_timeout=args.timeout,
                backup_timeout=args.backup_timeout, progress=tracker,
                command_timeouts=_command_timeouts(args),
                auto_learn=not args.no_auto_learn, command_retries=args.command_retries,
                registry=registry, collection_settings=settings, phase=phase,
                on_device_done=lambda sn, name: _checkpoint(ckpt, sn, name))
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
        if base is not None:  # --retry-failed: merge the new attempt into the snapshot
            for name in snap.records():
                base.merge_device(snap.device_slice(name), kind="retry")
            base.attempts.extend(dict(a, kind="retry") for a in snap.attempts)
            snap = base
        elif resumed:
            for _name, data in sorted(resumed.items()):
                snap.merge_device(data, kind="resume")
            snap.expected_devices = sorted({*snap.expected_devices, *resumed})
            snap.attempts.insert(0, {"kind": "resumed-from-checkpoint",
                                     "run_id": next(iter(resumed.values())).get("run_id"),
                                     "devices": sorted(resumed)})
        path = snap.save(target, overwrite=args.overwrite or base is not None or args.resume)
        ckpt.clear()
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
         ("Commands", f"{tracker.state.commands_done} executed, "
                      f"{tracker.state.commands_failed} failed, "
                      f"{tracker.state.commands_unsupported} unsupported, "
                      f"{_dedup_count(snap)} duplicate request(s) served from the cycle cache"),
         ("Snapshot", path), ("Log", log_path), *convergence,
         ("Execution time", _hms(time.monotonic() - started))])
    failed_now, _auth = _failed_devices(snap, False)
    if failed_now and not standalone:
        print(f"\n  Retry the failed/incomplete devices with: netfish {phase} ... "
              f"--retry-failed {path}")
    code = snap.exit_code()
    opts = _assurance(args) if phase == "post" else {}
    if pre_dir is not None and not validating and (args.compare or reuse_pre):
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
                          redaction=redaction,  # type: ignore[arg-type]
                          include_legacy_views=("json" in formats or pre is None))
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


def _activity_base(pre_dir: Path) -> Path:
    """Base directory (-o) of the activity that holds ``pre_dir``."""
    from .snapshot import Snapshot

    root = pre_dir.resolve().parent
    try:
        change = Snapshot.load(pre_dir, verify=False).change_id
    except SnapshotError:
        change = None
    return root.parent if change and root.name == change else root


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


def _dedup_count(snap: Any) -> int:
    return sum(p.get("counts", {}).get("deduplicated", 0) for p in snap.plans.values())


def _checkpoint(store: Any, snap: Any, name: str) -> None:
    store.write(snap.device_slice(name))

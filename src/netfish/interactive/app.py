"""Interactive menus. Every operation builds the same arguments as the direct CLI
and runs it through :func:`netfish.cli.main`, so both share one implementation.

Menus are loops, never recursive calls. B goes back, Q quits, Ctrl+C cancels the
current operation and returns to the menu. Passwords are passed through the
``NETFISH_PASSWORD`` environment variable of this process for the duration of
one operation, never on the argument list, and are kept in memory only when the
user asks for it (cleared on exit).
"""

from __future__ import annotations

import csv
import json
import logging
import os
import shutil
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from ..exceptions import NetfishError
from ..status import ExitCode
from .ui import UI, Back, Quit

log = logging.getLogger("netfish.interactive")

PASSWORD_ENV = "NETFISH_PASSWORD"
EXIT_MEANING = {0: "OK", 1: "changes or failures found", 2: "invalid input",
                3: "collection failed", 4: "incomplete data", 5: "internal error",
                130: "cancelled"}


# --------------------------------------------------------------------------- #
# Session memory (no secrets unless the user opts in for this session)
# --------------------------------------------------------------------------- #
@dataclass
class Source:
    kind: str  # host, file, testbed
    value: str

    def args(self) -> list[str]:
        flag = {"host": "-ho", "file": "-hf", "testbed": "-t"}[self.kind]
        return [flag, self.value]

    def label(self) -> str:
        return {"host": "Host", "file": "Host file", "testbed": "Testbed"}[self.kind] + \
            f" {self.value}"


@dataclass
class Collect:
    source: Source | None = None
    username: str | None = None
    platform: str = ""
    profile: str = ""
    command_file: str = ""
    backup: bool = False
    change: str = ""
    output: str = "."
    features: str = ""
    backend: str = "netmiko"
    workers: int = 20
    conn_timeout: int = 30
    timeout: int = 180
    backup_timeout: int = 600
    retries: int = 2
    timestamp: bool = False
    overwrite: bool = False
    cache: str = "use"  # use, refresh, off
    discover: bool = False
    auto_learn: bool = True
    command_retries: int = 0

    def argv(self, phase: str) -> list[str]:
        assert self.source is not None
        a = [phase, *self.source.args()]
        if self.username and self.source.kind != "testbed":
            a += ["-u", self.username]
        for flag, value in (("--platform", self.platform), ("--profile", self.profile),
                            ("-cf", self.command_file), ("--change", self.change)):
            if value:
                a += [flag, value]
        if self.features:
            a += ["-f", *self.features.replace(",", " ").split()]
        if self.backup:
            a.append("-b")
        a += ["-o", self.output or ".", "-w", str(self.workers),
              "--conn-timeout", str(self.conn_timeout), "--timeout", str(self.timeout),
              "--backup-timeout", str(self.backup_timeout), "--retries", str(self.retries),
              "--backend", self.backend]
        if self.timestamp:
            a.append("--timestamp")
        elif self.overwrite:
            a.append("--overwrite")
        if self.cache == "refresh":
            a.append("--refresh")
        elif self.cache == "off":
            a.append("--no-cache")
        if self.discover:
            a.append("--discover")
        if not self.auto_learn:
            a.append("--no-auto-learn")
        if self.command_retries:
            a += ["--command-retries", str(self.command_retries)]
        return a

    def plan(self) -> list[tuple[str, Any]]:
        return [
            ("Inventory", self.source.label() if self.source else "-"),
            ("Platform", self.platform or "Automatic Detection"),
            ("Profile", self.profile or "default"),
            ("Features", self.features or "-"),
            ("Commands file", self.command_file or "-"),
            ("Configuration backup", "Enabled" if self.backup else "Disabled"),
            ("Change ID", self.change or "-"),
            ("Output", self.output or "."),
            ("Workers", self.workers),
            ("Timeouts (s)", f"connect {self.conn_timeout}, command {self.timeout}, "
                             f"backup {self.backup_timeout}"),
            ("Retries", self.retries),
            ("Backend", self.backend),
            ("Discovery cache", {"use": "use", "refresh": "refresh", "off": "disabled"}[
                self.cache]),
            ("Discovery before collection", "Enabled" if self.discover else "Disabled"),
            ("Auto learn detection", "Enabled" if self.auto_learn else "Disabled"),
            ("Command retries (timeouts)", self.command_retries),
        ]


@dataclass
class Session:
    last: Collect = field(default_factory=Collect)
    pre: Collect | None = None
    last_pre: str = ""
    last_post: str = ""
    last_topology: str = ""
    #: project folder of the topology workspace (0.3.3)
    project: str = ""
    credential_profiles: str = ""
    rules: str = ""
    expected: str = ""
    discovery_dir: str = "Discovery"
    _password: str | None = field(default=None, repr=False)
    keep_password: bool = False

    def forget_secrets(self) -> None:
        self._password = None
        self.keep_password = False


# --------------------------------------------------------------------------- #
# Running CLI operations
# --------------------------------------------------------------------------- #
@contextmanager
def _password_env(password: str | None) -> Iterator[None]:
    if password is None:
        yield
        return
    previous = os.environ.get(PASSWORD_ENV)
    os.environ[PASSWORD_ENV] = password
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop(PASSWORD_ENV, None)
        else:
            os.environ[PASSWORD_ENV] = previous


def run_cli(ui: UI, argv: list[str], password: str | None = None) -> int:
    from ..cli import main

    log.info("interactive: netfish %s", " ".join(argv))
    ui.line()
    try:
        with _password_env(password):
            code = main(argv)
    except KeyboardInterrupt:
        code = 130
    except SystemExit as exc:  # argparse errors
        code = int(exc.code) if isinstance(exc.code, int) else int(ExitCode.INVALID_INPUT)
    meaning = EXIT_MEANING.get(code, "")
    (ui.ok if code == 0 else ui.warn)(f"finished with exit code {code} ({meaning})")
    return code


def _pause(ui: UI) -> None:
    ui.ask("Press Enter to continue")


# --------------------------------------------------------------------------- #
# Shared prompts
# --------------------------------------------------------------------------- #
def ask_source(ui: UI, s: Session, title: str, *, saved: bool = True) -> Source:
    options = [("1", "Single Host"), ("2", "Host File"), ("3", "Testbed YAML")]
    if saved:
        options.append(("4", "Saved Inventory"))
    choice = ui.menu(title, options, subtitle="Device source")
    prev = s.last.source
    if choice == "1":
        value = ui.ask("Host (address, or several separated by commas)",
                       prev.value if prev and prev.kind == "host" else None, required=True)
        return Source("host", value)
    if choice == "2":
        path = ui.path("Host file", prev.value if prev and prev.kind == "file" else None)
        return Source("file", str(path))
    if choice == "3":
        path = ui.path("Testbed YAML", prev.value if prev and prev.kind == "testbed" else None)
        return Source("testbed", str(path))
    default = str(Path(s.discovery_dir) / "testbed.yaml")
    path = ui.path("Saved inventory testbed", default)
    return Source("testbed", str(path))


def ask_credentials(ui: UI, s: Session, source: Source) -> tuple[str | None, str | None]:
    if source.kind == "testbed":
        return None, None
    username = ui.ask("Username", s.last.username, required=True)
    if s.keep_password and s._password is not None and username == s.last.username:
        ui.ok("using the password kept in memory for this session")
        return username, s._password
    password = ui.secret("Password")
    if not s.keep_password and ui.confirm(
            "Keep the password in memory until you quit (never written to disk)", False):
        s.keep_password = True
    if s.keep_password:
        s._password = password
    return username, password


def list_snapshots(base: Path, depth: int = 3) -> list[tuple[Path, dict[str, Any]]]:
    found: list[tuple[Path, dict[str, Any]]] = []
    if not base.is_dir():
        return found

    def walk(d: Path, level: int) -> None:
        manifest = d / "manifest.json"
        if manifest.is_file():
            with suppress(OSError, ValueError):
                found.append((d, json.loads(manifest.read_text(encoding="utf-8"))))
            return
        if level >= depth:
            return
        try:
            children = sorted(p for p in d.iterdir() if p.is_dir())
        except OSError:
            return
        for child in children:
            walk(child, level + 1)

    walk(base, 0)
    return sorted(found, key=lambda t: str(t[1].get("taken_at", "")))


def _snapshot_row(path: Path, m: dict[str, Any]) -> str:
    devices = len(m.get("captures") or m.get("expected_devices") or m.get("devices") or [])
    statuses = [c.get("connect_status", "SUCCESS") for c in (m.get("captures") or {}).values()
                if isinstance(c, dict)]
    status = "COLLECTION ERRORS" if any(s != "SUCCESS" for s in statuses) else "collected"
    return (f"{path}  |  {str(m.get('taken_at', '?'))[:19]}  |  {devices} device(s)  |  "
            f"profile {m.get('profile') or '-'}  |  {status}  |  change "
            f"{m.get('change_id') or '-'}")


def pick_snapshot(ui: UI, label: str, base: Path, *, exclude: Path | None = None,
                  prefer: str = "") -> Path:
    snaps = [(p, m) for p, m in list_snapshots(base)
             if exclude is None or p.resolve() != exclude.resolve()]
    if not snaps:
        path = ui.path(f"{label} directory")
        assert path is not None
        if exclude is not None and path.resolve() == exclude.resolve():
            raise ValueError("PRE and POST must be different snapshots")
        return path
    ui.line(f" {label}:")
    default = next((i for i in range(len(snaps) - 1, -1, -1)
                    if prefer and prefer.lower() in snaps[i][0].name.lower()), len(snaps) - 1)
    idx = ui.pick(f"{label} number", [_snapshot_row(p, m) for p, m in snaps], default)
    return snaps[idx][0]


def _advanced(ui: UI, c: Collect) -> None:
    ui.header("ADVANCED OPTIONS")
    c.features = ui.ask("Features (space separated; - for profile/default)", c.features or None)
    c.backend = ui.ask("Backend (netmiko or scrapli)", c.backend)
    if c.backend not in ("netmiko", "scrapli"):
        ui.warn("unknown backend, using netmiko")
        c.backend = "netmiko"
    c.workers = ui.integer("Workers", c.workers, 1)
    c.conn_timeout = ui.integer("Connection timeout", c.conn_timeout, 1)
    c.timeout = ui.integer("Command timeout", c.timeout, 1)
    c.backup_timeout = ui.integer("Backup timeout", c.backup_timeout, 1)
    c.retries = ui.integer("Retries", c.retries, 0)
    c.timestamp = ui.confirm("Keep older snapshots (timestamped folder)", c.timestamp)
    c.overwrite = False if c.timestamp else ui.confirm("Overwrite an existing snapshot",
                                                       c.overwrite)
    cache = ui.ask("Discovery cache (use, refresh, off)", c.cache)
    c.cache = cache if cache in ("use", "refresh", "off") else "use"
    c.discover = ui.confirm("Run discovery before collecting (identity + confidence)",
                            c.discover)
    c.auto_learn = ui.confirm("Auto learn detection (build models from the commands file)",
                              c.auto_learn)
    c.command_retries = min(ui.integer("Command retries after a timeout (max 3)",
                                       c.command_retries, 0), 3)


def _ask_profile(ui: UI, current: str) -> str:
    """Profile selection with the available profiles listed."""
    from ..profiles import list_profiles

    try:
        names = [p.name for p in list_profiles()]
    except Exception:  # pragma: no cover - broken user profile
        names = []
    if names:
        ui.line(" Profiles: " + ", ".join(names))
    value = ui.ask("Activity profile (- for default features)", current or None) or ""
    if value and names and value not in names and not Path(value).exists():
        ui.warn(f"unknown profile {value!r}; the CLI will refuse it")
    return value


def _detect_from_file(ui: UI, platform: str, command_file: str) -> None:
    if not command_file:
        return
    run_cli(ui, ["features", "detect", "--os", platform or "iosxe", "-cf", command_file])


def _retry_failed(ui: UI, c: Collect, phase: str, snapshot: Path,
                  password: str | None) -> None:
    """Offer --retry-failed when the snapshot has failed or incomplete devices."""
    m = _manifest(snapshot)
    caps = m.get("captures") or {}
    failed = [d for d, info in caps.items()
              if isinstance(info, dict) and info.get("status") not in ("SUCCESS", None)]
    if not failed:
        return
    ui.warn(f"{len(failed)} device(s) failed or are incomplete: {', '.join(sorted(failed))}")
    if not ui.confirm("Retry failed devices now (authentication failures are not retried)",
                      False):
        return
    run_cli(ui, [*c.argv(phase), "--retry-failed", str(snapshot)], password)


# --------------------------------------------------------------------------- #
# [1] PRE
# --------------------------------------------------------------------------- #
def pre_menu(ui: UI, s: Session) -> None:
    c = Collect(**{k: v for k, v in vars(s.last).items()})
    c.source = ask_source(ui, s, "PRE ACTIVITY SNAPSHOT")
    c.username, password = ask_credentials(ui, s, c.source)
    _collection_mode(ui, c, "PRE ACTIVITY SNAPSHOT")
    c.platform = ui.ask("Platform (auto = detect)", c.platform or "auto")
    c.platform = "" if c.platform.lower() == "auto" else c.platform
    c.backup = ui.confirm("Configuration backup", c.backup)
    c.change = ui.ask("Change ID", c.change or None)
    c.output = ui.ask("Output directory", c.output or ".")
    while True:
        ui.header("EXECUTION PLAN")
        ui.kv(c.plan())
        choice = ui.menu("PRE ACTIVITY SNAPSHOT",
                         [("1", "Execute"), ("2", "Modify Options"),
                          ("3", "Preview Collection Plan (dry run)"),
                          ("4", "Detect Learn Models from Command File")])
        if choice == "2":
            _advanced(ui, c)
            continue
        if choice == "3":
            run_cli(ui, [*c.argv("pre"), "--dry-run"], password)
            _pause(ui)
            continue
        if choice == "4":
            _detect_from_file(ui, c.platform, c.command_file)
            _pause(ui)
            continue
        break
    s.last = c
    s.pre = Collect(**vars(c))
    code = run_cli(ui, c.argv("pre"), password)
    if code in (0, 1, 3, 4):
        s.last_pre = str(_activity_root(c) / "Pre_Checks")
        _retry_failed(ui, c, "pre", Path(s.last_pre), password)


def _collection_mode(ui: UI, c: Collect, title: str) -> str:
    """0.3.2: Default mode, Custom Commands or Profile-based collection."""
    choice = ui.menu(title, [
        ("1", "Default mode (interface and platform models)"),
        ("2", "Custom Commands (only the commands of a file, no profile)"),
        ("3", "Profile-based collection")], subtitle="Collection mode")
    if choice == "1":
        c.profile, c.command_file, c.features = "", "", ""
    elif choice == "2":
        c.profile, c.features = "", ""
        c.command_file = str(ui.path("Command file (one show command per line)",
                                     c.command_file or None))
    else:
        c.profile = _ask_profile(ui, c.profile)
        cf = ui.path("Also run the commands of a file (optional)", c.command_file or None,
                     required=False)
        c.command_file = str(cf) if cf else ""
    return choice


def _activity_root(c: Collect) -> Path:
    base = Path(c.output or ".")
    return base / c.change if c.change else base


# --------------------------------------------------------------------------- #
# [2] POST
# --------------------------------------------------------------------------- #
def _manifest(path: Path) -> dict[str, Any]:
    try:
        return dict(json.loads((path / "manifest.json").read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return {}


def post_menu(ui: UI, s: Session) -> None:
    ui.header("POST ACTIVITY SNAPSHOT")
    base = s.pre or s.last
    pre_dir = Path(s.last_pre) if s.last_pre else _activity_root(base) / "Pre_Checks"
    m = _manifest(pre_dir)
    reuse = False
    if m:
        ui.ok("Previous PRE snapshot found")
        ui.line()
        ui.kv([("PRE snapshot", pre_dir),
               ("Inventory", base.source.label() if base.source else "unknown"),
               ("Devices", len(m.get("captures") or {})),
               ("Profile", m.get("profile") or "-"),
               ("Command file", base.command_file or "-"),
               ("Configuration backup", "Enabled" if base.backup else "Disabled")])
        ui.line()
        coll = m.get("collection")
        stored = coll if isinstance(coll, dict) and (
            coll.get("testbed") or coll.get("inventory")) else None
        mode = ui.menu("POST ACTIVITY SNAPSHOT", [
            ("1", "Reuse PRE settings"), ("2", "Custom Commands"),
            ("3", "Profile-based collection")], subtitle="Collection mode")
        if mode == "1" and base.source is None and stored:
            # no memory of this session, but the PRE manifest has its settings
            ui.kv([("Stored PRE settings", "devices, commands, profile, options "
                                           "(no passwords)")])
            if ui.confirm("Reuse PRE settings stored in the snapshot (--reuse-pre)", True):
                _post_reuse_pre(ui, s, pre_dir, stored)
                return
        reuse = mode == "1" and base.source is not None
        if mode == "1" and not reuse:
            ui.warn("the PRE settings cannot be reused; give them below")
    else:
        mode = ""
    if reuse:
        c = Collect(**vars(base))
        assert c.source is not None
    else:
        if not m:
            ui.warn(f"no PRE snapshot found in {pre_dir}; POST runs without a comparison "
                    "unless you give one below")
        c = Collect(**vars(s.last))
        c.source = ask_source(ui, s, "POST ACTIVITY SNAPSHOT")
        if mode == "2":
            c.profile, c.features = "", ""
            c.command_file = str(ui.path("Command file (one show command per line)",
                                         c.command_file or None))
        elif mode == "3":
            c.profile = _ask_profile(ui, c.profile)
            cf = ui.path("Also run the commands of a file (optional)",
                         c.command_file or None, required=False)
            c.command_file = str(cf) if cf else ""
        else:
            _collection_mode(ui, c, "POST ACTIVITY SNAPSHOT")
        c.change = ui.ask("Change ID", c.change or None)
        c.output = ui.ask("Output directory", c.output or ".")
        if m and (m.get("profile") or "") != c.profile:
            ui.warn(f"PRE used profile {m.get('profile') or '-'!r}, POST uses "
                    f"{c.profile or '-'!r}: the comparison will be refused unless forced")
    username, password = ask_credentials(ui, s, c.source)
    c.username = username or c.username
    argv = c.argv("post")
    if ui.confirm("Compare snapshots", True):
        argv.append("--compare")
        if m:
            argv += ["--pre", str(pre_dir)]
    rules = ui.path("Validation rules", s.rules or None, required=False)
    expected = ui.path("Expected changes", s.expected or None, required=False)
    if rules:
        argv += ["--rules", str(rules)]
        s.rules = str(rules)
    if expected:
        argv += ["--expected", str(expected)]
        s.expected = str(expected)
    if (rules or expected) and m and "--pre" not in argv:
        argv += ["--pre", str(pre_dir)]
    if (rules or expected) and ui.confirm("Wait for convergence", False):
        argv += ["--wait-convergence"]
    if ui.confirm("Generate reports", True):
        argv += ["--report", ui.ask("Report formats", "html,xlsx")]
    ui.line()
    if not ui.confirm("Execute POST snapshot", True):
        return
    s.last = c
    code = run_cli(ui, argv, password)
    if code in (0, 1, 3, 4):
        s.last_post = str(_activity_root(c) / "Post_Checks")
        _retry_failed(ui, c, "post", Path(s.last_post), password)


def _post_reuse_pre(ui: UI, s: Session, pre_dir: Path, stored: dict[str, Any]) -> None:
    """POST from the settings stored in the PRE manifest (``netfish post --reuse-pre``)."""
    argv = ["post", "--pre", str(pre_dir), "--reuse-pre", "--compare"]
    password: str | None = None
    if stored.get("username") and not stored.get("testbed"):
        ui.line(f" Username from the PRE settings: {stored['username']}")
        password = ui.secret("Password")
    change = stored.get("change_id")
    root = pre_dir.parent
    argv += ["-o", str(root.parent if change else root)]
    if change:
        argv += ["--change", str(change)]
    if ui.confirm("Generate reports", True):
        argv += ["--report", ui.ask("Report formats", "html,xlsx")]
    if not ui.confirm("Execute POST snapshot", True):
        return
    run_cli(ui, argv, password)


# --------------------------------------------------------------------------- #
# [3] Compare
# --------------------------------------------------------------------------- #
def _force_args(ui: UI) -> list[str]:
    if ui.confirm("Strict compatibility", True):
        return []
    reason = ui.ask("Reason for overriding the compatibility checks", required=True)
    return ["--force", "--force-reason", reason]


def compare_menu(ui: UI, s: Session) -> None:
    ui.header("COMPARE SNAPSHOTS")
    base = Path(ui.ask("Search snapshots under", s.last.output or "."))
    pre = pick_snapshot(ui, "PRE snapshot", base, prefer="Pre_Checks")
    post = pick_snapshot(ui, "POST snapshot", base, exclude=pre, prefer="Post_Checks")
    argv = ["compare", "--pre", str(pre), "--post", str(post)]
    common: list[str] = []
    if not ui.confirm("Verify integrity", True):
        common.append("--no-verify")
    common += _force_args(ui)
    formats = [f for f, q in (("html", "Generate HTML report"), ("xlsx", "Generate Excel report"))
               if ui.confirm(q, f == "html")]
    ui.line()
    if not ui.confirm("Execute comparison", True):
        return
    s.last_pre, s.last_post = str(pre), str(post)
    run_cli(ui, argv + common)
    if formats:
        run_cli(ui, ["report", "--pre", str(pre), "--snapshot", str(post),
                     "--format", ",".join(formats), *common])


# --------------------------------------------------------------------------- #
# [4] Validate
# --------------------------------------------------------------------------- #
def validate_menu(ui: UI, s: Session) -> None:
    while True:
        choice = ui.menu("VALIDATE NETWORK STATE", [
            ("1", "Validate POST Snapshot"), ("2", "Validate PRE/POST Snapshots"),
            ("3", "Validate Expected Changes"), ("4", "Validate against Golden Snapshot")])
        try:
            post = ui.path("POST snapshot", s.last_post or None)
            assert post is not None
            if choice == "4":
                name = ui.ask("Golden snapshot name", required=True)
                run_cli(ui, ["golden", "compare", name, "--snapshot", str(post)])
                _pause(ui)
                continue
            argv = ["validate", "--snapshot", str(post)]
            if choice in ("2", "3"):
                pre = ui.path("PRE snapshot", s.last_pre or None)
                argv += ["--pre", str(pre)]
            if choice == "3":
                exp = ui.path("Expected changes", s.expected or None)
                argv += ["--expected", str(exp)]
                s.expected = str(exp)
                rules = ui.path("Validation rules", s.rules or None, required=False)
            else:
                rules = ui.path("Validation rules", s.rules or None)
            if rules:
                argv += ["--rules", str(rules)]
                s.rules = str(rules)
            cov = ui.ask("Minimum rule coverage percent")
            if cov:
                argv += ["--min-coverage", cov]
            run_cli(ui, argv)
            _pause(ui)
        except Back:
            continue


# --------------------------------------------------------------------------- #
# [5] Health
# --------------------------------------------------------------------------- #
def health_menu(ui: UI, s: Session) -> None:
    while True:
        choice = ui.menu("NETWORK HEALTH CHECK", [
            ("1", "Live Network Health Check"), ("2", "Analyze Existing Snapshot"),
            ("3", "Compare Network Health")])
        try:
            if choice == "1":
                source = ask_source(ui, s, "LIVE NETWORK HEALTH CHECK")
                username, password = ask_credentials(ui, s, source)
                argv = ["health", *source.args()]
                if username:
                    argv += ["-u", username]
                profile = ui.ask("Health profile", "health")
                output = ui.ask("Output directory", s.last.output or ".")
                argv += ["--profile", profile, "-o", output]
                run_cli(ui, argv, password)
            elif choice == "2":
                snap = ui.path("Snapshot", s.last_post or s.last_pre or None)
                run_cli(ui, ["health", "--snapshot", str(snap)])
            else:
                _compare_health(ui, s)
            _pause(ui)
        except Back:
            continue


def _compare_health(ui: UI, s: Session) -> None:
    from ..health import assess
    from ..snapshot import Snapshot

    before = ui.path("First snapshot (before)", s.last_pre or None)
    after = ui.path("Second snapshot (after)", s.last_post or None)
    assert before is not None and after is not None
    if before.resolve() == after.resolve():
        ui.warn("choose two different snapshots")
        return
    a, b = assess(Snapshot.load(before)), assess(Snapshot.load(after))
    old = {d.device: d for d in a.devices}
    rows = []
    for d in b.devices:
        o = old.get(d.device)
        delta = "-" if o is None or o.score is None or d.score is None else \
            f"{d.score - o.score:+.1f}"
        rows.append((d.device, o.status.value if o else "-",
                     "-" if o is None or o.score is None else o.score, d.status.value,
                     "-" if d.score is None else d.score, delta))
    ui.table(("Device", "Before", "Score", "After", "Score", "Delta"), rows)
    ui.line()
    ui.kv([("Overall before", f"{a.status.value} (mean {a.score})"),
           ("Overall after", f"{b.status.value} (mean {b.score})")])


# --------------------------------------------------------------------------- #
# [6] Golden
# --------------------------------------------------------------------------- #
def golden_menu(ui: UI, s: Session) -> None:
    while True:
        choice = ui.menu("GOLDEN SNAPSHOTS", [
            ("1", "Create Golden Snapshot"), ("2", "List Golden Snapshots"),
            ("3", "Compare against Golden Snapshot"), ("4", "Export Golden Snapshot"),
            ("5", "Import Golden Snapshot"), ("6", "Delete Golden Snapshot")])
        try:
            if choice == "2":
                run_cli(ui, ["golden", "list"])
            elif choice == "1":
                name = ui.ask("Golden name", required=True)
                src = ui.path("From snapshot", s.last_post or s.last_pre or None)
                argv = ["golden", "create", name, "--from", str(src)]
                desc = ui.ask("Description")
                if desc:
                    argv += ["--description", desc]
                if ui.confirm("Overwrite an existing golden with this name", False):
                    if not ui.confirm(f"Really replace golden {name!r}", False):
                        continue
                    argv.append("--overwrite")
                run_cli(ui, argv)
            elif choice == "3":
                name = ui.ask("Golden name", required=True)
                snap = ui.path("Snapshot", s.last_post or None)
                run_cli(ui, ["golden", "compare", name, "--snapshot", str(snap)])
            elif choice == "4":
                name = ui.ask("Golden name", required=True)
                dest = ui.ask("Destination zip", f"{name}.zip")
                run_cli(ui, ["golden", "export", name, "--to", dest])
            elif choice == "5":
                archive = ui.path("Archive (.zip)")
                argv = ["golden", "import", str(archive)]
                name = ui.ask("Name (default: from the archive)")
                if name:
                    argv += ["--name", name]
                if ui.confirm("Overwrite an existing golden", False):
                    argv.append("--overwrite")
                run_cli(ui, argv)
            else:
                name = ui.ask("Golden name to delete", required=True)
                if ui.confirm(f"Delete golden {name!r}? This cannot be undone", False):
                    run_cli(ui, ["golden", "delete", name, "--yes"])
            _pause(ui)
        except Back:
            continue


# --------------------------------------------------------------------------- #
# [7] Reports
# --------------------------------------------------------------------------- #
def reports_menu(ui: UI, s: Session) -> None:
    formats = {"1": "html", "2": "xlsx", "3": "json", "4": "junit", "5": "html,xlsx,json,junit"}
    while True:
        choice = ui.menu("GENERATE REPORTS", [
            ("1", "HTML Report"), ("2", "Excel Report"), ("3", "JSON Report"),
            ("4", "JUnit Report"), ("5", "All Formats")])
        try:
            post = ui.path("POST snapshot", s.last_post or None)
            argv = ["report", "--snapshot", str(post), "--format", formats[choice]]
            pre = ui.path("PRE snapshot", s.last_pre or None, required=False)
            if pre:
                argv += ["--pre", str(pre)]
            change = ui.ask("Change ID")
            if change:
                argv += ["--change", change]
            title = ui.ask("Report title")
            if title:
                argv += ["--title", title]
            dest = ui.ask("Output directory (default: <change>/Reports)")
            if dest:
                argv += ["--dest", dest]
            val = ui.path("Validation report (JSON)", required=False)
            if val:
                argv += ["--validation", str(val)]
            mode = ui.ask("Redaction (redacted or sanitized)", "redacted")
            if mode.lower().startswith("san"):
                argv.append("--sanitize")
            run_cli(ui, argv)
            _pause(ui)
        except Back:
            continue


# --------------------------------------------------------------------------- #
# [8] Parser tools
# --------------------------------------------------------------------------- #
def parser_menu(ui: UI, s: Session) -> None:
    """[8] Parser tools (0.3.2 layout; the 0.3.1 tools are under [8] More)."""
    while True:
        choice = ui.menu("PARSER TOOLS", [
            ("1", "List Parsers"), ("2", "Find Parser"), ("3", "Test Parser"),
            ("4", "Analyze Command Coverage"), ("5", "Re-parse Snapshot"),
            ("6", "Register Custom Parser"), ("7", "Parser Compatibility Matrix"),
            ("8", "More Parser Tools")])
        try:
            if choice == "8":
                more_parser_menu(ui, s)
                continue
            if choice == "1":
                os_name = ui.ask("Platform (- for all)", s.last.platform or "iosxe")
                run_cli(ui, ["parser", "list", *(["--os", os_name] if os_name else [])])
            elif choice == "2":
                os_name = ui.ask("Platform", s.last.platform or "iosxe")
                cmd = ui.ask("Command", "show version")
                run_cli(ui, ["parser", "find", "--os", os_name, "--command", cmd])
            elif choice == "3":
                os_name = ui.ask("Platform", s.last.platform or "iosxe")
                cmd = ui.ask("Command", "show version")
                raw = ui.path("RAW output file")
                run_cli(ui, ["parser", "test", "--os", os_name, "-c", cmd, "--raw", str(raw)])
            elif choice == "4":
                os_name = ui.ask("Platform", s.last.platform or "iosxe")
                cf = ui.path("Command file", s.last.command_file or None)
                run_cli(ui, ["parser", "coverage", "--os", os_name, "-cf", str(cf)])
            elif choice == "5":
                snap = ui.path("Snapshot", s.last_pre or None)
                argv = ["reparse", "--snapshot", str(snap)]
                out = ui.ask("New snapshot directory (the original is never modified)")
                if out:
                    argv += ["--output", out]
                dev = ui.ask("Only these devices (comma-separated)")
                if dev:
                    argv += [x for d in dev.split(",") if d.strip()
                             for x in ("--device", d.strip())]
                run_cli(ui, argv)
            elif choice == "6":
                d = ui.path("Parser directory (YAML definitions / TextFSM templates)")
                trust = ui.confirm("Also load Python parser plugins from it (runs their code)",
                                   False)
                run_cli(ui, ["parser", "register", "--path", str(d),
                             *(["--trust-python"] if trust else [])])
            else:
                plats = ui.ask("Platforms (comma-separated)", "iosxe,ios,nxos,eos")
                cf = ui.path("Command file (empty: enterprise profile)", required=False)
                argv = ["parser", "matrix", "--os", plats]
                if cf:
                    argv += ["-cf", str(cf)]
                run_cli(ui, argv)
            _pause(ui)
        except Back:
            continue


# --------------------------------------------------------------------------- #
# [10] Network diagrams & topology, [11] cross-device assurance (0.3.2)
# --------------------------------------------------------------------------- #
def _topology_source(ui: UI, s: Session, title: str) -> tuple[list[str], str | None]:
    """Arguments for the topology source, and the password for a live collection."""
    choice = ui.menu(title, [("1", "Collect now (read-only, topology profile)"),
                             ("2", "Existing snapshot"), ("3", "Saved topology JSON")],
                     subtitle="Topology source")
    if choice == "2":
        snap = ui.path("Snapshot directory", s.last_post or s.last_pre or None)
        return ["--snapshot", str(snap)], None
    if choice == "3":
        topo = ui.path("Topology JSON", s.last_topology or None)
        s.last_topology = str(topo)
        return ["--topology", str(topo)], None
    source = ask_source(ui, s, title)
    username, password = ask_credentials(ui, s, source)
    argv = [*source.args()]
    if username:
        argv += ["-u", username]
    out = ui.ask("Output base directory", ".")
    argv += ["-o", out or ".", "--overwrite"]
    if ui.confirm("Expand to discovered neighbors (needs an authorized CIDR scope)", False):
        scope = ui.ask("Authorized scope (CIDRs, comma-separated)", required=True)
        argv += ["--recursive", *[x for c in scope.split(",") if c.strip()
                                  for x in ("--scope", c.strip())]]
        argv += ["--max-depth", str(ui.integer("Maximum depth", 1, 1)),
                 "--max-devices", str(ui.integer("Maximum devices", 50, 1))]
    s.last.source = source
    if username:
        s.last.username = username
    return argv, password


DISCOVERY_MODES = ("Seed only: collect the given devices, draw their neighbors",
                   "Selective: choose which neighbors to collect",
                   "Recursive: collect the neighbors inside an authorized scope")


def _discovery_args(ui: UI, s: Session, source: Source) -> tuple[list[str], str | None]:
    """Credentials, project folder and discovery mode of a live discovery."""
    argv = [*source.args()]
    password: str | None = None
    profiles = ui.path("Credential profiles file (YAML)", s.credential_profiles or None,
                       required=False)
    s.credential_profiles = str(profiles or "")
    if profiles:
        argv += ["--credential-profiles", str(profiles)]
    if source.kind != "testbed" and (not profiles or ui.confirm(
            "Also use one user name for devices without a profile", False)):
        username, password = ask_credentials(ui, s, source)
        if username:
            argv += ["-u", username]
            s.last.username = username
    mode = ui.pick("Discovery mode", DISCOVERY_MODES, 0)
    if mode:
        required = mode == 2
        scope = ui.ask("Authorized scope (CIDRs, comma-separated)", required=required)
        argv.append("--recursive" if required else "--selective")
        argv += [x for c in scope.split(",") if c.strip() for x in ("--scope", c.strip())]
        deny = ui.ask("Never contact (addresses, CIDRs or name patterns)")
        argv += ["--deny", deny] if deny else []
        no_ssh = ui.ask("Never log in to these categories")
        argv += ["--no-ssh-category", no_ssh] if no_ssh else []
        if required:
            argv += ["--max-depth", str(ui.integer("Maximum depth", 1, 1))]
        argv += ["--max-devices", str(ui.integer("Maximum devices", 50, 1))]
    s.last.source = source
    return argv, password


def _workspace(ui: UI, s: Session) -> str:
    """The project folder of an existing workspace."""
    path = ui.path("Project folder or workspace file", s.project or None)
    s.project = str(path)
    return s.project


def _diagram_discover(ui: UI, s: Session, source: Source) -> None:
    argv, password = _discovery_args(ui, s, source)
    project = ui.ask("Project folder", s.project or "Topology_Project", required=True)
    argv += ["-o", project, "--timestamp" if (Path(project) / "Topology_Checks").is_dir()
             else "--overwrite"]
    if run_cli(ui, ["topology", "discover", *argv], password) == 0:
        s.project = project
        s.last_topology = str(Path(project) / "Topology" / "topology.json")
        if ui.confirm("Open the topology editor", True):
            run_cli(ui, ["topology", "edit", "--workspace", project])


def _diagram_generate(ui: UI, s: Session) -> None:
    from ..topology.layout import LAYOUTS

    snap = ui.ask("Snapshot directories (comma-separated)", s.last_post or s.last_pre or None,
                  required=True)
    argv = ["diagram", *[x for p in snap.split(",") if p.strip()
                         for x in ("--snapshot", p.strip())]]
    argv += ["-F", ui.ask("Formats", "html,vsdx,drawio,json"),
             "--view", ui.ask("Links (physical, logical, both) and network view", "both")]
    layout = ui.ask(f"Layout ({', '.join(LAYOUTS)})", "automatic")
    if layout != "automatic":
        argv += ["--layout", layout]
    group = ui.ask("Group by (site, role, vendor, family; empty: none)")
    argv += ["--group-by", group] if group else []
    exclude = ui.ask("Leave out categories (e.g. access-point,ip-phone)")
    argv += ["--exclude-category", exclude] if exclude else []
    dest = ui.ask("Output directory (default: next to the evidence)")
    argv += ["--dest", dest] if dest else []
    if ui.confirm("Leave out management IPs, serials and descriptions (sharing)", False):
        argv.append("--redact")
    run_cli(ui, argv)


def _diagram_edit(ui: UI, s: Session) -> None:
    path = ui.path("Topology JSON, workspace file or project folder",
                   s.project or s.last_topology or None)
    assert path is not None
    known = path.is_dir() or path.name.startswith("topology_workspace")
    if known:
        s.project = str(path)
    else:
        s.last_topology = str(path)
    run_cli(ui, ["topology", "edit", "--workspace" if known else "--topology", str(path)])


def _diagram_update(ui: UI, s: Session) -> None:
    argv, password = ["topology", "update", "--workspace", _workspace(ui, s)], None
    kind = ui.pick("New evidence", ("Collect again (live, read-only)", "Existing snapshot",
                                    "Topology JSON"), 0)
    if kind == 0:
        more, password = _discovery_args(ui, s, ask_source(ui, s, "UPDATE TOPOLOGY"))
        argv += more
    elif kind == 1:
        argv += ["--snapshot", str(ui.path("Snapshot directory", s.last_post or None))]
    else:
        argv += ["--topology", str(ui.path("Topology JSON"))]
    run_cli(ui, argv, password)


def _diagram_export(ui: UI, s: Session) -> None:
    argv = ["topology", "export", "--workspace", _workspace(ui, s),
            "-F", ui.ask("Formats (vsdx, drawio, xlsx, json, svg, graphml, html, all)", "all")]
    view = ui.ask("Network view (visible: as in the editor; or infrastructure-only, campus, "
                  "no-endpoints, ...)", "visible")
    argv += ["--view", view] if view != "visible" else []
    dest = ui.ask("Output directory (default: <project>/Exports)")
    argv += ["--dest", dest] if dest else []
    run_cli(ui, argv)


def _diagram_credentials(ui: UI, s: Session) -> None:
    path = ui.path("Credential profiles file (YAML)", s.credential_profiles or None)
    s.credential_profiles = str(path)
    argv = ["topology", "credentials", "--credential-profiles", str(path)]
    if s.project and ui.confirm(f"Show the profile of every device of {s.project}", True):
        argv += ["--workspace", s.project]
    run_cli(ui, argv)


def diagrams_menu(ui: UI, s: Session) -> None:
    """Stays open until Q, also after an error."""
    while True:
        choice = ui.menu("NETWORK DIAGRAMS & TOPOLOGY", [
            ("1", "Discover from Seed IP"), ("2", "Discover from Host List"),
            ("3", "Discover from Testbed"), ("4", "Generate from Existing Snapshots"),
            ("5", "Open Interactive Topology Editor"), ("6", "Update Existing Topology"),
            ("7", "Export Diagram"), ("8", "View Discovery Inventory"),
            ("9", "Manage Credential Profiles")], q_returns=True)
        prev = s.last.source
        try:
            if choice == "1":
                host = ui.ask("Seed address (or several separated by commas)",
                              prev.value if prev and prev.kind == "host" else None, required=True)
                _diagram_discover(ui, s, Source("host", host))
            elif choice == "2":
                _diagram_discover(ui, s, Source("file", str(ui.path(
                    "Host file (TXT, CSV or Excel)",
                    prev.value if prev and prev.kind == "file" else None))))
            elif choice == "3":
                _diagram_discover(ui, s, Source("testbed", str(ui.path(
                    "Testbed YAML", prev.value if prev and prev.kind == "testbed" else None))))
            elif choice == "8":
                run_cli(ui, ["topology", "show", "--workspace", _workspace(ui, s)])
            else:
                {"4": _diagram_generate, "5": _diagram_edit, "6": _diagram_update,
                 "7": _diagram_export, "9": _diagram_credentials}[choice](ui, s)
            _pause(ui)
        except Back:
            continue
        except KeyboardInterrupt:
            ui.warn("operation cancelled")
        except (NetfishError, ValueError, OSError) as exc:
            ui.error(str(exc))


def assurance_menu(ui: UI, s: Session) -> None:
    areas = {"1": "all", "2": "l2", "3": "l3", "4": "etherchannel", "5": "redundancy",
             "6": "risks", "7": "all"}
    while True:
        choice = ui.menu("CROSS-DEVICE ASSURANCE", [
            ("1", "Validate All Links"), ("2", "Validate Layer 2 Consistency"),
            ("3", "Validate Layer 3 Adjacencies"), ("4", "Validate EtherChannel / LACP"),
            ("5", "Validate Network Redundancy"), ("6", "Detect Single Points of Failure"),
            ("7", "Generate Assurance Report")])
        try:
            src, password = _topology_source(ui, s, "CROSS-DEVICE ASSURANCE")
            argv = ["topology", "validate", *src, "--only", areas[choice],
                    "-F", "html,json,xlsx" if choice == "7" else "json"]
            rules = ui.path("Rules file (YAML, optional)", required=False)
            if rules:
                argv += ["--rules", str(rules)]
            if choice == "7":
                dest = ui.ask("Output directory (default: next to the evidence)")
                if dest:
                    argv += ["--dest", dest]
            run_cli(ui, argv, password)
            _pause(ui)
        except Back:
            continue


def more_parser_menu(ui: UI, s: Session) -> None:
    while True:
        choice = ui.menu("MORE PARSER TOOLS", [
            ("1", "List Parsers"), ("2", "List Learn Features"),
            ("3", "Parser Coverage Audit"), ("4", "Parse RAW Output"), ("5", "Test Parser"),
            ("6", "Re-parse Snapshot"), ("7", "Snapshot Parser Coverage"),
            ("8", "Detect Learn Models from Command File"), ("9", "Find Parser"),
            ("10", "Analyze Command Coverage"), ("11", "Register Custom Parser")])
        try:
            if choice == "1":
                os_name = ui.ask("Platform (- for all)", s.last.platform or "iosxe")
                run_cli(ui, ["parser", "list", *(["--os", os_name] if os_name else [])])
            elif choice == "9":
                os_name = ui.ask("Platform", s.last.platform or "iosxe")
                cmd = ui.ask("Command", "show version")
                run_cli(ui, ["parser", "find", "--os", os_name, "--command", cmd])
            elif choice == "10":
                os_name = ui.ask("Platform", s.last.platform or "iosxe")
                cf = ui.path("Command file", s.last.command_file or None)
                run_cli(ui, ["parser", "coverage", "--os", os_name, "-cf", str(cf)])
            elif choice == "11":
                d = ui.path("Parser directory (YAML definitions)")
                trust = ui.confirm("Also load Python parser plugins from it (runs their code)",
                                   False)
                run_cli(ui, ["parser", "register", str(d), *(["--trust-python"] if trust
                                                             else [])])
            elif choice == "2":
                run_cli(ui, ["features", "list"])
            elif choice == "3":
                os_name = ui.ask("Platform", s.last.platform or "iosxe")
                cf = ui.path("Command file", s.last.command_file or None)
                run_cli(ui, ["parsers", "audit", "--os", os_name, "-cf", str(cf)])
            elif choice in ("4", "5"):
                os_name = ui.ask("Platform", s.last.platform or "iosxe")
                cmd = ui.ask("Command", "show version")
                raw = ui.path("RAW output file")
                if choice == "4":
                    run_cli(ui, ["parse", "--os", os_name, "--command", cmd, "--file", str(raw)])
                else:
                    run_cli(ui, ["parser", "test", "--os", os_name, "-c", cmd, "--raw",
                                 str(raw)])
            elif choice == "7":
                snap = ui.path("Snapshot", s.last_post or s.last_pre or None)
                run_cli(ui, ["parsers", "coverage", "--snapshot", str(snap)])
            elif choice == "8":
                os_name = ui.ask("Platform", s.last.platform or "iosxe")
                cf = ui.path("Command file", s.last.command_file or None)
                _detect_from_file(ui, os_name, str(cf))
            else:
                snap = ui.path("Snapshot", s.last_pre or None)
                argv = ["reparse", "--snapshot", str(snap)]
                out = ui.ask("New snapshot directory (the original is never modified)")
                if out:
                    argv += ["--output", out]
                run_cli(ui, argv)
            _pause(ui)
        except Back:
            continue


# --------------------------------------------------------------------------- #
# [9] Testbeds, discovery and inventory
# --------------------------------------------------------------------------- #
def testbeds_menu(ui: UI, s: Session) -> None:
    actions: dict[str, Callable[[UI, Session], None]] = {
        "1": _discover, "2": _view_inventory, "3": _generate_testbed, "4": _validate_testbed,
        "5": _connectivity, "6": _cache, "7": _export_inventory, "8": _capabilities}
    while True:
        choice = ui.menu("MANAGE TESTBEDS", [
            ("1", "Automatic Device Discovery"), ("2", "View Saved Inventory"),
            ("3", "Generate Testbed YAML"), ("4", "Validate Testbed"),
            ("5", "Test Device Connectivity"), ("6", "Manage Discovery Cache"),
            ("7", "Export Inventory"), ("8", "View Device Capabilities")])
        try:
            actions[choice](ui, s)
            _pause(ui)
        except Back:
            continue


def _discover(ui: UI, s: Session, *, connectivity_only: bool = False) -> None:
    title = "TEST DEVICE CONNECTIVITY" if connectivity_only else "AUTOMATIC DEVICE DISCOVERY"
    source = ask_source(ui, s, title, saved=False)
    username, password = ask_credentials(ui, s, source)
    argv = ["discover", *source.args()]
    if username:
        argv += ["-u", username]
    argv += ["-w", str(ui.integer("Workers", s.last.workers, 1)),
             "--conn-timeout", str(ui.integer("Connection timeout", s.last.conn_timeout, 1))]
    if connectivity_only:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        argv += ["--no-capabilities", "--no-raw", "--no-cache",
                 "-o", str(Path(s.discovery_dir) / f"connectivity_{stamp}")]
    else:
        if ui.confirm("Refresh existing cache", False):
            argv.append("--refresh")
        s.discovery_dir = ui.ask("Output directory", s.discovery_dir)
        argv += ["-o", s.discovery_dir]
    ui.ok("Discovering network devices (read-only commands)...")
    run_cli(ui, argv, password)
    s.last.source = source
    if username:
        s.last.username = username


def _connectivity(ui: UI, s: Session) -> None:
    _discover(ui, s, connectivity_only=True)


def _view_inventory(ui: UI, s: Session) -> None:
    path = ui.path("Inventory CSV", str(Path(s.discovery_dir) / "Inventory.csv"))
    assert path is not None
    with path.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    if not rows:
        ui.warn("the inventory is empty")
        return
    cols = ("hostname", "ip", "platform", "model", "version", "status")
    ui.table([c.capitalize() for c in cols], [[r.get(c) or "-" for c in cols] for r in rows])


def _generate_testbed(ui: UI, s: Session) -> None:
    """Testbed YAML from an inventory file, without connecting to any device."""
    import yaml

    from .. import inventory
    from ..discovery.export import _secret

    src = ui.path("Inventory file (TXT or CSV)")
    records = inventory.validate(inventory.read_records(str(src)), require_platform=False)
    username = ui.ask("Username", s.last.username, required=True)
    answer = ui.ask("Password source (env, keyring, ask)", "env")
    secret: Literal["env", "keyring", "ask"] = (
        "keyring" if answer == "keyring" else "ask" if answer == "ask" else "env")
    devices: dict[str, Any] = {}
    for r in records:
        conn: dict[str, Any] = {"protocol": "ssh", "ip": r.address}
        if r.port:
            conn["port"] = r.port
        devices[r.name] = {"os": r.platform or "auto", "connections": {"cli": conn}}
    data = {"testbed": {"name": Path(str(src)).stem, "credentials": {"default": {
        "username": username, "password": _secret(secret, username)}}}, "devices": devices}
    dest = Path(ui.ask("Testbed file", str(Path(str(src)).with_suffix(".yaml"))))
    if dest.exists() and not ui.confirm(f"{dest} exists. Overwrite it", False):
        return
    dest.write_text("# Generated by netfish interactive (no connection made). Platforms "
                    "marked auto are detected by pre/post.\n"
                    + yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    auto = sum(1 for r in records if not r.platform)
    ui.ok(f"{dest}: {len(records)} device(s), {auto} with platform auto")


def _validate_testbed(ui: UI, s: Session) -> None:
    from ..testbed import load

    path = ui.path("Testbed YAML", str(Path(s.discovery_dir) / "testbed.yaml"))
    try:
        tb = load(str(path))
    except Exception as exc:
        ui.error(f"invalid testbed: {exc}")
        return
    rows = []
    for dev in tb:
        conn = next(iter(dev.connections.values()), None)
        rows.append((dev.name, dev.os, getattr(conn, "address", None) or "-",
                     getattr(conn, "protocol", None) or "-"))
    ui.table(("Device", "OS", "Address", "Protocol"), rows)
    ui.ok(f"{len(rows)} device(s); no connection was made")


def _cache(ui: UI, s: Session) -> None:
    choice = ui.menu("DISCOVERY CACHE", [("1", "List cached devices"),
                                         ("2", "Show one device"), ("3", "Clear the cache")])
    if choice == "1":
        run_cli(ui, ["inventory", "list"])
    elif choice == "2":
        run_cli(ui, ["inventory", "show", ui.ask("Address", required=True)])
    elif ui.confirm("Delete every discovery cache entry", False):
        run_cli(ui, ["inventory", "clear-cache"])


def _export_inventory(ui: UI, s: Session) -> None:
    src_dir = Path(ui.ask("Discovery directory", s.discovery_dir))
    files = [p for p in (src_dir / "Inventory.csv", src_dir / "Inventory.json",
                         src_dir / "Capabilities.json", src_dir / "testbed.yaml") if p.is_file()]
    if not files:
        ui.warn(f"no discovery outputs in {src_dir}")
        return
    dest = Path(ui.ask("Export to directory", required=True))
    dest.mkdir(parents=True, exist_ok=True)
    for f in files:
        target = dest / f.name
        if target.exists() and not ui.confirm(f"{target} exists. Overwrite it", False):
            continue
        shutil.copy2(f, target)
        ui.ok(f"{target}")


def _capabilities(ui: UI, s: Session) -> None:
    run_cli(ui, ["inventory", "show", ui.ask("Device address", required=True)])


# --------------------------------------------------------------------------- #
# Main loop
# --------------------------------------------------------------------------- #
MAIN_MENU = [
    ("1", "PRE Activity Snapshot"), ("2", "POST Activity Snapshot"),
    ("3", "Compare Snapshots"), ("4", "Validate Network State"),
    ("5", "Network Health Check"), ("6", "Golden Snapshots"), ("7", "Generate Reports"),
    ("8", "Parser Tools"), ("9", "Manage Testbeds"),
    ("10", "Network Diagrams & Topology"), ("11", "Cross-Device Assurance"),
]
HANDLERS: dict[str, Callable[[UI, Session], None]] = {
    "1": pre_menu, "2": post_menu, "3": compare_menu, "4": validate_menu, "5": health_menu,
    "6": golden_menu, "7": reports_menu, "8": parser_menu, "9": testbeds_menu,
    "10": diagrams_menu, "11": assurance_menu,
}


def run(ui: UI | None = None) -> int:
    from .. import __version__

    ui = ui or UI()
    session = Session()
    try:
        while True:
            try:
                choice = ui.menu("NETFISH - NETWORK ASSURANCE", MAIN_MENU, back=False,
                                 subtitle=f"Version {__version__}")
                HANDLERS[choice](ui, session)
            except Back:
                continue
            except KeyboardInterrupt:
                ui.line()
                ui.warn("operation cancelled")
            except (NetfishError, ValueError, OSError) as exc:
                ui.error(str(exc))
    except (Quit, EOFError):
        ui.line()
    finally:
        session.forget_secrets()
    return 0

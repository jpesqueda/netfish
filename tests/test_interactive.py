"""Interactive mode, driven with scripted answers (no terminal needed)."""

from __future__ import annotations

import io
import os
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import pytest

from netfish.cli import main
from netfish.interactive import UI, Session, run
from netfish.interactive.app import Collect, Source, ask_credentials, run_cli
from netfish.status import ExitCode

LAB = Path(__file__).resolve().parent.parent / "examples" / "lab"


class Script:
    """Feeds answers to the UI; EOF (quit) when they run out."""

    def __init__(self, answers: Iterable[Any]) -> None:
        self.answers = list(answers)
        self.prompts: list[str] = []

    def __call__(self, prompt: str) -> str:
        self.prompts.append(prompt)
        if not self.answers:
            raise EOFError
        value = self.answers.pop(0)
        if isinstance(value, BaseException):
            raise value
        return str(value)


def make_ui(answers: Iterable[Any], secrets: Iterable[str] = ()) -> tuple[UI, io.StringIO,
                                                                          Script]:
    out = io.StringIO()
    script = Script(answers)
    secret = Script(secrets)
    return UI(input_fn=script, secret_fn=secret, out=out, use_rich=False), out, script


def test_main_menu_and_quit() -> None:
    ui, out, _ = make_ui(["x", "q"])
    assert run(ui) == 0
    text = out.getvalue()
    assert "NETFISH - NETWORK ASSURANCE" in text and "Version" in text
    for item in ("[1] PRE Activity Snapshot", "[2] POST Activity Snapshot",
                 "[3] Compare Snapshots", "[4] Validate Network State",
                 "[5] Network Health Check", "[6] Golden Snapshots", "[7] Generate Reports",
                 "[8] Parser Tools", "[9] Manage Testbeds", "[Q] Quit"):
        assert item in text
    assert "invalid option 'X'" in text
    assert "[B] Back" not in text.split("Select option")[0]  # no Back on the main menu


def test_back_ctrl_c_and_eof_return_to_menu() -> None:
    # submenu -> B, then Ctrl+C at the main menu prompt, then EOF quits
    ui, out, script = make_ui(["4", "b", KeyboardInterrupt(), "8", "b"])
    assert run(ui) == 0
    text = out.getvalue()
    assert "VALIDATE NETWORK STATE" in text and "operation cancelled" in text
    assert text.count("NETFISH - NETWORK ASSURANCE") >= 4
    assert not script.answers


def test_many_operations_do_not_grow_the_stack() -> None:
    ui, _, _ = make_ui(["4", "b"] * 500 + ["q"])
    assert run(ui) == 0  # 500 round trips without recursion


def test_pre_post_compare_flow_with_mock_lab(tmp_path: Path,
                                             monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NETFISH_CACHE_DIR", str(tmp_path / "cache"))
    tb = LAB / "testbed_mock.yaml"
    out_dir = tmp_path / "act"
    answers = [
        # PRE: testbed source, defaults, change id, output, execute
        "1", "3", str(tb), "1", "", "", "CHG1", str(out_dir), "1",
        # POST: [1] reuse PRE settings, compare, no rules/expected, no reports, execute
        "2", "1", "", "", "", "n", "",
        # Compare: search dir, PRE #1, POST #1 (PRE is not offered again), defaults
        "3", str(out_dir), "1", "1", "", "", "n", "n", "",
        "q",
    ]
    ui, out, script = make_ui(answers)
    assert run(ui) == 0
    text = out.getvalue()
    assert (out_dir / "CHG1" / "Pre_Checks" / "manifest.json").is_file()
    assert (out_dir / "CHG1" / "Post_Checks" / "manifest.json").is_file()
    assert "EXECUTION PLAN" in text and "Automatic Detection" in text
    assert "Previous PRE snapshot found" in text
    assert text.count("finished with exit code") == 3
    assert not script.answers, script.prompts[-3:]


def test_pre_modify_options(tmp_path: Path) -> None:
    c = Collect(source=Source("host", "192.0.2.1"), username="admin")
    ui, _, _ = make_ui(["interface bgp", "scrapli", "5", "10", "60", "120", "0", "y",
                        "refresh", "y", "n", "2"])
    from netfish.interactive.app import _advanced

    _advanced(ui, c)
    argv = c.argv("pre")
    assert argv[:5] == ["pre", "-ho", "192.0.2.1", "-u", "admin"]
    assert argv[argv.index("-f"):argv.index("-f") + 3] == ["-f", "interface", "bgp"]
    for flag, value in (("--backend", "scrapli"), ("-w", "5"), ("--conn-timeout", "10"),
                        ("--timeout", "60"), ("--backup-timeout", "120"), ("--retries", "0")):
        assert argv[argv.index(flag) + 1] == value
    assert "--timestamp" in argv and "--refresh" in argv and "--overwrite" not in argv
    assert "--discover" in argv and "--no-auto-learn" in argv
    assert argv[argv.index("--command-retries") + 1] == "2"


def test_password_never_in_argv_and_env_restored(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NETFISH_PASSWORD", raising=False)
    seen: dict[str, Any] = {}

    def fake_main(argv: list[str]) -> int:
        seen["argv"] = list(argv)
        seen["env"] = os.environ.get("NETFISH_PASSWORD")
        return 0

    monkeypatch.setattr("netfish.cli.main", fake_main)
    ui, _, _ = make_ui([])
    assert run_cli(ui, ["pre", "-ho", "192.0.2.1", "-u", "admin"], "s3cret") == 0
    assert seen["env"] == "s3cret" and "s3cret" not in seen["argv"]
    assert "NETFISH_PASSWORD" not in os.environ


def test_password_kept_only_on_request() -> None:
    s = Session()
    src = Source("host", "192.0.2.1")
    ui, _, _ = make_ui(["admin", "n"], ["pw1"])
    assert ask_credentials(ui, s, src) == ("admin", "pw1")
    assert s._password is None
    s.last.username = "admin"
    ui, _, _ = make_ui(["admin", "y"], ["pw2"])
    assert ask_credentials(ui, s, src) == ("admin", "pw2") and s._password == "pw2"
    ui, out, _ = make_ui(["admin"])
    assert ask_credentials(ui, s, src) == ("admin", "pw2")
    assert "kept in memory" in out.getvalue()
    assert "pw2" not in repr(s)
    s.forget_secrets()
    assert s._password is None


def test_quit_clears_kept_password(monkeypatch: pytest.MonkeyPatch) -> None:
    sessions: list[Session] = []
    real = Session

    def track() -> Session:
        sessions.append(real())
        sessions[-1]._password = "x"
        return sessions[-1]

    monkeypatch.setattr("netfish.interactive.app.Session", track)
    ui, _, _ = make_ui(["q"])
    run(ui)
    assert sessions[0]._password is None


def test_parser_tools_and_testbeds(tmp_path: Path) -> None:
    raw = tmp_path / "cpu.txt"
    raw.write_text("CPU utilization for five seconds: 1%/0%; one minute: 2%; "
                   "five minutes: 3%\n", "utf-8")
    hosts = tmp_path / "hosts.csv"
    hosts.write_text("hostname,ip,platform\nR1,192.0.2.1,iosxe\nR2,192.0.2.2,\n", "utf-8")
    tbfile = tmp_path / "hosts.yaml"
    answers = [
        "8", "1", "", "", "3", "iosxe", "show processes cpu", str(raw), "", "b",
        "9", "3", str(hosts), "admin", "", "", "", "4", str(tbfile), "", "b",
        "q",
    ]
    ui, out, script = make_ui(answers)
    assert run(ui) == 0
    text = out.getvalue()
    assert "PARSER TOOLS" in text and "MANAGE TESTBEDS" in text
    assert tbfile.is_file()
    content = tbfile.read_text("utf-8")
    assert "%ENV{NETFISH_PASSWORD}" in content and "os: auto" in content
    assert "2 device(s), 1 with platform auto" in text
    assert "no connection was made" in text
    assert not script.answers


def test_health_compare(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from netfish import load_testbed
    from netfish.snapshot import take_snapshot

    tb = load_testbed(LAB / "testbed_mock.yaml")
    a = take_snapshot(list(tb), features=["interface", "bgp"]).save(tmp_path / "a")
    b = take_snapshot(list(tb), features=["interface", "bgp"]).save(tmp_path / "b")
    tb.disconnect()
    ui, out, _ = make_ui(["5", "3", str(a), str(b), "", "b", "q"])
    assert run(ui) == 0
    text = out.getvalue()
    assert "Before" in text and "Delta" in text and "R1" in text


def test_non_tty_never_blocks(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == ExitCode.INVALID_INPUT
    assert main(["interactive"]) == ExitCode.INVALID_INPUT
    assert "needs a terminal" in capsys.readouterr().err


def test_rich_rendering_when_available() -> None:
    pytest.importorskip("rich")
    out = io.StringIO()
    ui = UI(input_fn=Script(["q"]), out=out, use_rich=True)
    assert ui.console is not None
    assert run(ui) == 0
    ui.table(("A", "B"), [("1", "2")])
    assert "PRE Activity Snapshot" in out.getvalue()


@pytest.fixture
def recorder(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    calls: list[list[str]] = []

    def fake_main(argv: list[str]) -> int:
        calls.append(list(argv))
        return 0

    monkeypatch.setattr("netfish.cli.main", fake_main)
    return calls


def test_menus_build_the_cli_commands(tmp_path: Path, recorder: list[list[str]]) -> None:
    snap = tmp_path / "Post_Checks"
    snap.mkdir()
    pre = tmp_path / "Pre_Checks"
    pre.mkdir()
    rules = tmp_path / "rules.yaml"
    rules.write_text("rules: []\n", "utf-8")
    exp = tmp_path / "expected.yaml"
    exp.write_text("[]\n", "utf-8")
    zipf = tmp_path / "g.zip"
    zipf.write_text("x", "utf-8")
    cf = tmp_path / "cmds.txt"
    cf.write_text("show version\n", "utf-8")
    disc = tmp_path / "Discovery"
    disc.mkdir()
    (disc / "Inventory.csv").write_text(
        "hostname,ip,port,vendor,platform,model,family,version,serial,driver,method,status\n"
        "R1,192.0.2.1,,Cisco,iosxe,C9300,Catalyst 9300,17.9,X,cisco_xe,sshdetect,SUCCESS\n",
        "utf-8")
    P, S = str(pre), str(snap)
    answers = [
        # validate: post / pre-post / expected / golden
        "4", "1", S, str(rules), "", "",
        "2", S, P, str(rules), "80", "",
        "3", S, P, str(exp), "-", "", "",
        "4", S, "base", "", "b",
        # health: live (host) / snapshot
        "5", "1", "1", "192.0.2.1", "admin", "n", "", str(tmp_path), "",
        "2", S, "", "b",
        # golden: create(+overwrite confirmed) list compare export import delete(no) delete(yes)
        "6", "1", "base", S, "desc", "y", "y", "", "2", "", "3", "base", S, "",
        "4", "base", "", "", "5", str(zipf), "new", "n", "",
        "6", "base", "n", "", "6", "base", "y", "", "b",
        # reports: all formats, sanitized
        "7", "5", S, P, "CHG1", "Title", str(tmp_path / "rep"), "", "sanitized", "", "b",
        # parser: features, audit, parse, reparse
        "8", "8", "2", "", "3", "iosxe", str(cf), "", "4", "nxos", "show version", str(cf), "",
        "6", P, str(tmp_path / "re"), "", "b", "b",
        # testbeds: discovery, view inventory, connectivity, cache x3, export, capabilities
        "9", "1", "2", str(cf), "admin", "n", "", "", "y", str(disc), "",
        "2", str(disc / "Inventory.csv"), "",
        "5", "1", "192.0.2.9", "admin", "", "", "", "",
        "6", "1", "", "6", "2", "192.0.2.1", "", "6", "3", "y", "",
        "7", str(disc), str(tmp_path / "exp"), "", "8", "192.0.2.1", "", "b",
        "q",
    ]
    ui, out, script = make_ui(answers, ["pw"] * 5)
    assert run(ui) == 0, out.getvalue()[-2000:]
    assert not script.answers, script.prompts[-5:]
    cmds = [" ".join(c) for c in recorder]
    expect = [
        f"validate --snapshot {S} --rules {rules}",
        f"validate --snapshot {S} --pre {P} --rules {rules} --min-coverage 80",
        f"validate --snapshot {S} --pre {P} --expected {exp}",
        f"golden compare base --snapshot {S}",
        f"health -ho 192.0.2.1 -u admin --profile health -o {tmp_path}",
        f"health --snapshot {S}",
        f"golden create base --from {S} --description desc --overwrite",
        "golden list", f"golden compare base --snapshot {S}",
        "golden export base --to base.zip", f"golden import {zipf} --name new",
        "golden delete base --yes",
        f"report --snapshot {S} --format html,xlsx,json,junit --pre {P} --change CHG1 "
        f"--title Title --dest {tmp_path / 'rep'} --sanitize",
        "features list", f"parsers audit --os iosxe -cf {cf}",
        f"parse --os nxos --command show version --file {cf}",
        f"reparse --snapshot {P} --output {tmp_path / 're'}",
        f"discover -hf {cf} -u admin -w 20 --conn-timeout 30 --refresh -o {disc}",
        "inventory list", "inventory show 192.0.2.1", "inventory clear-cache",
        "inventory show 192.0.2.1",
    ]
    for e in expect:
        assert e in cmds, (e, cmds)
    assert any(c.startswith("discover -ho 192.0.2.9 -u admin") and "--no-capabilities" in c
               for c in cmds)
    assert sum(c.startswith("golden delete") for c in cmds) == 1  # "n" deleted nothing
    assert (tmp_path / "exp" / "Inventory.csv").is_file()
    assert "C9300" in out.getvalue()


# --------------------------------------------------------------------------- #
# 0.3.1: plan preview, PRE reuse from the manifest, coverage, detection
# --------------------------------------------------------------------------- #
def test_post_reuses_pre_settings_stored_in_manifest(tmp_path: Path,
                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    code = main(["pre", "-t", str(LAB / "testbed_enterprise.yaml"), "--profile", "enterprise",
                 "-o", str(tmp_path), "--no-progress"])
    assert code == 0
    # a new interactive session: nothing in memory, only the PRE manifest
    ui, _, script = make_ui(["2", "1", "y", "n", "y"])
    run(ui)
    assert any("Reuse PRE settings stored in the snapshot" in p for p in script.prompts)
    assert (tmp_path / "Post_Checks" / "manifest.json").is_file()


def test_pre_plan_preview_runs_dry_run(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[list[str]] = []

    def fake_main(argv: list[str]) -> int:
        seen.append(list(argv))
        return 0

    monkeypatch.setattr("netfish.cli.main", fake_main)
    tb = str(LAB / "testbed_enterprise.yaml")
    # source testbed, [3] profile-based mode, profile, no command file, platform auto,
    # backup, change, output, then [3] preview, pause, quit from the plan menu
    ui, _, _ = make_ui(["1", "3", tb, "3", "enterprise", "", "auto", "n", "", ".", "3", ""])
    run(ui)
    assert seen and "--dry-run" in seen[0] and "--profile" in seen[0]


def test_parser_menu_coverage_and_detect(tmp_path: Path,
                                         monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[list[str]] = []

    def fake_main(argv: list[str]) -> int:
        seen.append(list(argv))
        return 0

    monkeypatch.setattr("netfish.cli.main", fake_main)
    cf = tmp_path / "commands.txt"
    cf.write_text("show version\nshow interfaces\n", encoding="utf-8")
    ui, _, _ = make_ui(["8", "8", "7", str(tmp_path), "", "8", "iosxe", str(cf), ""])
    run(ui)
    assert ["parsers", "coverage", "--snapshot", str(tmp_path)] in seen
    assert ["features", "detect", "--os", "iosxe", "-cf", str(cf)] in seen


def test_features_detect_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cf = tmp_path / "commands.txt"
    cf.write_text("show version\nshow etherchannel summary\n", encoding="utf-8")
    assert main(["features", "detect", "--os", "iosxe", "-cf", str(cf), "--json"]) == 0
    import json

    found = json.loads(capsys.readouterr().out)
    assert found["platform"]["complete"] and found["etherchannel"]["complete"]

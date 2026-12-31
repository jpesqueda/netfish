"""Regression tests for the simplified interactive workflow."""

from __future__ import annotations

import io
import os
from pathlib import Path

import pytest

from netfish.cli import _build, main
from netfish.interactive import UI, run
from netfish.interactive.common import run_cli
from netfish.status import ExitCode

LAB = Path(__file__).resolve().parent.parent / "examples" / "lab"


def scripted(answers, password="secret"):
    out = io.StringIO()
    choices = iter(answers)
    def feed(prompt):
        return next(choices, "q")
    return UI(input_fn=feed, secret_fn=lambda _: password, out=out, use_rich=False), out


def test_exact_main_menu_and_navigation():
    ui, out = scripted(["4", "b", "3", "b", "2", "b", "1", "b", "q"])
    assert run(ui) == 0
    first = out.getvalue().split("PARSER TOOLS")[0]
    for item in ("[1] Create Snapshot", "[2] Compare Snapshots",
                 "[3] Network Diagrams & Topology", "[4] Parser Tools", "[Q] Quit"):
        assert item in first
    for item in ("PRE Activity Snapshot", "Golden Snapshots", "Generate Reports",
                 "Profile-based collection", "Validate Network State"):
        assert item not in out.getvalue()


@pytest.mark.parametrize("mode", ["1", "2"])
def test_collection_argv(mode, tmp_path, monkeypatch):
    commands = tmp_path / "my commands.txt"
    commands.write_text("show version\n", encoding="utf-8")
    seen = []
    def fake(argv):
        assert os.environ["NETFISH_PASSWORD"] == "secret"
        seen.append(argv)
        _build().parse_args(argv)
        return 0
    monkeypatch.setattr("netfish.cli.main", fake)
    ui, out = scripted(["1", "1", "192.0.2.1", "admin", mode, str(commands),
                         "y", "CHG123", str(tmp_path), "1", "1", "q"])
    assert run(ui) == 0
    argv = seen[0]
    assert argv[0] == "snapshot" and "--label" in argv and "PRE" in argv
    assert ("--no-auto-learn" in argv) == (mode == "1")
    assert ("-f" in argv) == (mode == "2")
    assert "--platform" not in argv and argv[argv.index("--change") + 1] == "CHG123"
    assert "secret" not in argv and "secret" not in out.getvalue()


def test_password_env_restored(monkeypatch):
    monkeypatch.setenv("NETFISH_PASSWORD", "old")
    def fake(argv):
        assert os.environ["NETFISH_PASSWORD"] == "secret"
        return 0
    monkeypatch.setattr("netfish.cli.main", fake)
    ui, _ = scripted([])
    assert run_cli(ui, ["snapshot"], "secret") == 0
    assert os.environ["NETFISH_PASSWORD"] == "old"


def test_labeled_snapshots_and_export(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for label, tb in (("PRE", "testbed_mock.yaml"), ("POST", "testbed_mock_after.yaml"),
                      ("GOLDEN", "testbed_mock.yaml")):
        assert main(["snapshot", "-t", str(LAB / tb), "--label", label,
                     "--no-progress"]) == 0
    paths = {p.name.split("_")[0]: p for p in Path("snapshots").iterdir()}
    ui, out = scripted(["2", "1", "", str(paths["PRE"] / "manifest.json"),
                         str(paths["POST"]), "2", "2", "2", "", str(paths["GOLDEN"]),
                         str(paths["POST"]), "1", "q"])
    assert run(ui) == 0
    assert "DIFF RESULTS" in out.getvalue()
    assert list(Path("reports").glob("*.csv"))
    assert list(Path("reports").glob("*.txt"))
    assert list(Path("reports").glob("*.html"))


def test_topology_and_offline_parser(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr("netfish.cli.main", lambda argv: seen.append(argv) or 0)
    ui, out = scripted(["3", "1", "1", "192.0.2.1", "admin", str(tmp_path),
                         "b", "4", "1", "iosxe", "b", "q"])
    assert run(ui) == 0
    assert seen[0][:2] == ["topology", "discover"] and "--seed-only" in seen[0]
    assert seen[1] == ["parser", "list", "--os", "iosxe"]
    for argv in seen:
        _build().parse_args(argv)


def test_non_tty_never_blocks(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == ExitCode.INVALID_INPUT
    assert main(["interactive"]) == ExitCode.INVALID_INPUT
    assert "needs a terminal" in capsys.readouterr().err


def test_features_detect_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cf = tmp_path / "commands.txt"
    cf.write_text("show version\nshow etherchannel summary\n", encoding="utf-8")
    assert main(["features", "detect", "--os", "iosxe", "-cf", str(cf), "--json"]) == 0
    import json

    found = json.loads(capsys.readouterr().out)
    assert found["platform"]["complete"] and found["etherchannel"]["complete"]

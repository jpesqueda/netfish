"""Phase 4b (0.2.0): post --wait-convergence."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
import yaml

from netfish import cli_activity
from netfish.cli import main

from .conftest import LAB_DIR

EXPECTED = LAB_DIR.parent / "change" / "expected.yaml"


def lab(tmp_path: Path) -> str:
    """A mock testbed whose outputs move from 'before' to 'after' on the 2nd wait."""
    for dev in ("R1", "SW1"):
        shutil.copytree(LAB_DIR / "mocks" / dev, tmp_path / "out" / dev)
    tb = tmp_path / "tb.yaml"
    tb.write_text(yaml.safe_dump({"devices": {
        dev: {"os": os_, "connections": {"cli": {"protocol": "mock", "ip": ip, "settings": {
            "outputs_dir": f"out/{dev}"}}}}
        for dev, os_, ip in (("R1", "iosxe", "192.0.2.1"), ("SW1", "eos", "192.0.2.2"))}}),
        encoding="utf-8")
    return str(tb)


@pytest.fixture
def waits(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[float]:
    calls: list[float] = []

    def fake_sleep(sec: float) -> None:
        calls.append(sec)
        if len(calls) == 2:  # the network converges while we wait the 2nd time
            for dev in ("R1", "SW1"):
                shutil.rmtree(tmp_path / "out" / dev)
                shutil.copytree(LAB_DIR / "mocks_after" / dev, tmp_path / "out" / dev)

    monkeypatch.setattr(cli_activity, "_sleep", fake_sleep)
    return calls


def run(tmp_path: Path, tb: str, *extra: str) -> int:
    base = ["-t", tb, "-o", str(tmp_path), "--change", "CHG1", "-f", "interface", "platform"]
    return main(["post", *base, "-e", str(EXPECTED), "--wait-convergence",
                 "--convergence-interval", "5", *extra])


def test_converges_on_third_attempt(tmp_path: Path, waits: list[float],
                                    capsys: pytest.CaptureFixture[str]) -> None:
    tb = lab(tmp_path)
    assert main(["pre", "-t", tb, "-o", str(tmp_path), "--change", "CHG1",
                 "-f", "interface", "platform"]) == 0
    assert run(tmp_path, tb) == 0
    out = capsys.readouterr().out
    assert "Convergence attempt 1/10: FAIL" in out and "Convergence attempt 3/10: EXPECTED" in out
    assert "converged after 3 attempt(s)" in out
    assert waits == [5.0, 5.0]
    [run_dir] = (tmp_path / "CHG1" / "Convergence").iterdir()
    names = sorted(p.name for p in run_dir.iterdir())
    assert names == ["attempt_01", "attempt_01_validation.json", "attempt_02",
                     "attempt_02_validation.json", "attempt_03", "attempt_03_validation.json"]
    first = json.loads((run_dir / "attempt_01_validation.json").read_text("utf-8"))
    assert first["status"] == "FAIL"
    # the final POST is the converged attempt
    post = json.loads((tmp_path / "CHG1" / "Post_Checks" / "manifest.json").read_text("utf-8"))
    last = json.loads((run_dir / "attempt_03" / "manifest.json").read_text("utf-8"))
    assert post["snapshot_id"] == last["snapshot_id"]


def test_gives_up_after_attempts(tmp_path: Path, waits: list[float],
                                 capsys: pytest.CaptureFixture[str]) -> None:
    tb = lab(tmp_path)
    main(["pre", "-t", tb, "-o", str(tmp_path), "--change", "CHG1", "-f", "interface",
          "platform"])
    assert run(tmp_path, tb, "--convergence-attempts", "2") == 1
    out = capsys.readouterr().out
    assert "NOT converged after 2 attempt(s) (attempts exhausted)" in out
    assert waits == [5.0]


def test_gives_up_on_timeout(tmp_path: Path, waits: list[float],
                             capsys: pytest.CaptureFixture[str]) -> None:
    tb = lab(tmp_path)
    main(["pre", "-t", tb, "-o", str(tmp_path), "--change", "CHG1", "-f", "interface",
          "platform"])
    assert run(tmp_path, tb, "--convergence-timeout", "4") == 1
    assert "NOT converged after 1 attempt(s) (timeout)" in capsys.readouterr().out
    assert waits == []


@pytest.mark.parametrize("extra", [
    ["--convergence-attempts", "0"],
    ["--convergence-timeout", "0"],
    ["--convergence-interval", "-1"],
])
def test_invalid_convergence_args(tmp_path: Path, extra: list[str]) -> None:
    tb = lab(tmp_path)
    assert run(tmp_path, tb, *extra) == 2


def test_wait_convergence_needs_validation(tmp_path: Path,
                                           capsys: pytest.CaptureFixture[str]) -> None:
    tb = lab(tmp_path)
    assert main(["post", "-t", tb, "-o", str(tmp_path), "--change", "CHG1",
                 "--wait-convergence"]) == 2
    assert "needs --rules and/or --expected" in capsys.readouterr().err

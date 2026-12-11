from __future__ import annotations

import json
from pathlib import Path

import pytest

from netfish.cli import main

from .conftest import EXAMPLES_DIR, FIXTURES_DIR, LAB_DIR

pytest_plugins = ["pytester"]


def test_cli_list(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["list"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert "show version" in out["parsers"]["iosxe"] and "interface" in out["features"]


def test_cli_parse_file(capsys: pytest.CaptureFixture[str]) -> None:
    f = FIXTURES_DIR / "iosxe/show_version/golden_01/input.txt"
    assert main(["parse", "--os", "iosxe", "-c", "show version", "-f", str(f)]) == 0
    assert json.loads(capsys.readouterr().out)["version"]["hostname"] == "csr1000v-1"


def test_cli_exec_learn_diff(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    tb = str(LAB_DIR / "testbed_mock.yaml")
    assert main(["exec", "-t", tb, "-d", "SW1", "-c", "show version", "--parse"]) == 0
    assert "DCS-7050TX-64-R" in capsys.readouterr().out
    a, b = tmp_path / "a", tmp_path / "b"
    assert main(["learn", "-t", tb, "-f", "interface", "platform", "-o", str(a)]) == 0
    assert main(["learn", "-t", str(LAB_DIR / "testbed_mock_after.yaml"), "-f", "interface",
                 "platform", "-o", str(b)]) == 0
    capsys.readouterr()
    assert main(["diff", str(a), str(b), "--json", str(tmp_path / "d.json")]) == 1
    assert "Loopback0.enabled" in capsys.readouterr().out
    assert main(["diff", str(a), str(a)]) == 4  # same snapshot: nothing verified


def test_cli_run_writes_reports(tmp_path: Path) -> None:
    rc = main(["run", str(EXAMPLES_DIR / "test_interfaces.py"), "-t",
               str(LAB_DIR / "testbed_mock.yaml"), "--html", str(tmp_path / "r.html"),
               "--junit", str(tmp_path / "r.xml"), "--json", str(tmp_path / "r.json")])
    assert rc == 1  # el laboratorio tiene un fallo a propósito
    assert all((tmp_path / f).exists() for f in ("r.html", "r.xml", "r.json"))


def test_cli_error_message(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    assert main(["exec", "-t", str(tmp_path / "x.yaml"), "-c", "show clock"]) == 2
    assert "No existe" in capsys.readouterr().err


def test_pytest_plugin(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(
        """
        import pytest

        @pytest.mark.nf_devices("R1", "SW1")
        def test_platform(nf_device):
            assert nf_device.learn("platform").info["version"]

        def test_connect(connect, testbed):
            assert connect("R1").connected
            assert testbed.name == "lab-mock"
        """
    )
    # El plugin se registra solo (entry point pytest11).
    result = pytester.runpytest("--testbed", str(LAB_DIR / "testbed_mock.yaml"))
    result.assert_outcomes(passed=3)


def test_pytest_plugin_skips_without_testbed(pytester: pytest.Pytester) -> None:
    pytester.makepyfile("def test_x(testbed):\n    pass\n")
    pytester.runpytest().assert_outcomes(skipped=1)

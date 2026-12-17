"""netfish health, parsers audit / parsers test."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest
import yaml

from netfish import load_testbed
from netfish.cli import main
from netfish.health import CRITICAL_CAP, HealthPolicy, HealthStatus, assess
from netfish.snapshot import Snapshot, take_snapshot
from netfish.status import ExitCode

S = HealthStatus
LAB = Path(__file__).resolve().parent.parent / "examples" / "lab" / "mocks"
FIX = Path(__file__).parent / "fixtures"

CPU = "CPU utilization for five seconds: 13%/2%; one minute: 9%; five minutes: {}%\n"
MEM = "Processor Pool Total: 1000000 Used: {} Free: 0\n"
NX_RES = (FIX / "nxos" / "show_system_resources" / "golden_01" / "input.txt").read_text("utf-8")


def mock_dir(tmp: Path, name: str, base: str | None = "R1", **files: str) -> Path:
    d = tmp / "mocks" / name
    if base:
        shutil.copytree(LAB / base, d)
    else:
        d.mkdir(parents=True)
    for fname, text in files.items():
        (d / f"{fname}.txt").write_text(text, "utf-8")
    return d


def make_testbed(tmp: Path, devices: dict[str, tuple[str, Path | None]]) -> Path:
    devs: dict[str, Any] = {}
    for i, (name, (os_name, outputs)) in enumerate(devices.items()):
        settings: dict[str, Any] = {"outputs_dir": str(outputs)} if outputs else {
            "fail_connect": True}
        devs[name] = {"os": os_name, "connections": {"cli": {
            "protocol": "mock", "ip": f"192.0.2.{i + 1}", "settings": settings}}}
    path = tmp / "tb.yaml"
    path.write_text(yaml.safe_dump({"devices": devs}), "utf-8")
    return path


def health_snapshot(tmp: Path, devices: dict[str, tuple[str, Path | None]]) -> Snapshot:
    tb = load_testbed(make_testbed(tmp, devices))
    try:
        return take_snapshot(list(tb), profile="health", retries=0)
    finally:
        tb.disconnect()


@pytest.fixture
def healthy_r1(tmp_path: Path) -> Path:
    return mock_dir(tmp_path, "R1", show_processes_cpu_sorted=CPU.format(8),
                    show_processes_memory_sorted=MEM.format(400000),
                    show_logging="Syslog logging: enabled\n")


def checks(report: Any, device: str) -> dict[str, Any]:
    dev = next(d for d in report.devices if d.device == device)
    return {c.check: c for c in dev.checks}


def test_parsers_for_health_are_registered(engine: Any) -> None:
    assert engine.parse("iosxe", "show processes cpu", CPU.format(5))["five_min_cpu"] == 5
    assert engine.parse("ios", "show processes memory", MEM.format(1))["pools"][
        "processor_pool"]["used"] == 1
    data = engine.parse("nxos", "show system resources", NX_RES)
    assert data["cpu_state"]["cpu_state_idle"] == 96.26


def test_health_from_lab_snapshot(tmp_path: Path, healthy_r1: Path) -> None:
    snap = health_snapshot(tmp_path, {"R1": ("iosxe", healthy_r1)})
    report = assess(snap)
    c = checks(report, "R1")
    assert c["system.cpu"].status is S.PASS and c["system.cpu"].value == 8
    assert c["system.memory"].status is S.PASS and c["system.memory"].value == 40.0
    assert c["interfaces.enabled_down"].status is S.WARNING  # Gi3 up/down
    assert "GigabitEthernet3" in c["interfaces.enabled_down"].message
    # 10.0.0.3 Idle fails; 10.0.0.4 Idle (Admin) is listed, not counted
    bgp = c["routing.bgp_sessions"]
    assert bgp.status is S.FAIL and "10.0.0.3" in bgp.message
    assert "administratively shut" in bgp.message and "10.0.0.4 (" not in bgp.message
    assert c["routing.ospf_adjacencies"].status is S.PASS
    # 0.3.1: environment is assessed by the hardware.* checks (not a placeholder)
    assert "environment.status" not in c
    assert c["hardware.power_supplies"].status in (S.NOT_ASSESSED, S.NOT_APPLICABLE)
    dev = report.devices[0]
    # a failed critical check cannot be averaged away
    assert dev.status is S.FAIL and dev.score is not None and dev.score <= CRITICAL_CAP
    assert report.exit_code() == ExitCode.FAILED


def test_score_is_transparent(tmp_path: Path) -> None:
    good = mock_dir(tmp_path, "R1", show_processes_cpu_sorted=CPU.format(75),
                    show_processes_memory_sorted=MEM.format(100000),
                    show_logging="ok\n",
                    show_ip_bgp_summary="BGP router identifier 1.1.1.1, local AS number 1\n"
                    "Neighbor        V           AS MsgRcvd MsgSent   TblVer  InQ OutQ "
                    "Up/Down  State/PfxRcd\n10.0.0.2        4        65002     120     118"
                    "       12    0    0 01:45:10        3\n")
    report = assess(health_snapshot(tmp_path, {"R1": ("iosxe", good)}))
    dev = report.devices[0]
    c = checks(report, "R1")
    assert c["system.cpu"].status is S.WARNING
    # weights: reachable 5, cpu 3 (0.5), memory 3, interfaces 1 (0.5), bgp 5, ospf 5, vlans 1
    scored = [x for x in dev.checks if x.status in (S.PASS, S.WARNING, S.FAIL, S.UNKNOWN)]
    from netfish.health import WEIGHTS

    expected = 100 * sum(WEIGHTS[x.severity] * {S.PASS: 1, S.WARNING: 0.5}.get(x.status, 0)
                         for x in scored) / sum(WEIGHTS[x.severity] for x in scored)
    assert dev.score == round(expected, 1)
    assert dev.status is S.WARNING and report.exit_code() == ExitCode.OK
    assert report.exit_code(min_score=99) == ExitCode.FAILED


def test_missing_data_is_unknown_never_pass(tmp_path: Path) -> None:
    # CPU output that does not parse, memory missing (required command fails)
    r1 = mock_dir(tmp_path, "R1", show_processes_cpu_sorted="garbage\n",
                  show_logging="ok\n")
    report = assess(health_snapshot(tmp_path, {"R1": ("iosxe", r1)}))
    c = checks(report, "R1")
    assert c["system.cpu"].status is S.UNKNOWN and "parse error" in c["system.cpu"].message
    assert c["system.memory"].status is S.UNKNOWN
    dev = report.devices[0]
    assert dev.coverage is not None and dev.coverage < 100
    assert report.status is S.FAIL  # BGP neighbour down still fails


def test_unreachable_device_fails_and_exit_3(tmp_path: Path, healthy_r1: Path) -> None:
    report = assess(health_snapshot(tmp_path, {"R1": ("iosxe", healthy_r1),
                                               "DOWN": ("iosxe", None)}))
    down = next(d for d in report.devices if d.device == "DOWN")
    assert down.status is S.FAIL and down.score == 0.0
    assert report.collection_failed == ["DOWN"]
    assert report.exit_code() == ExitCode.COLLECTION_FAILED


def test_nxos_and_platforms_without_parsers(tmp_path: Path) -> None:
    nx = mock_dir(tmp_path, "NX", base=None, show_system_resources=NX_RES,
                  show_version=(FIX / "discovery" / "n9k_93180" / "show_version.txt"
                                ).read_text("utf-8"),
                  show_environment="ok\n", show_module="ok\n", show_logging_logfile="ok\n",
                  show_interface_counters_errors="ok\n")
    sw = mock_dir(tmp_path, "SW1", base="SW1", show_processes_top_once="x\n",
                  show_environment_all="x\n", show_logging="x\n",
                  show_interfaces_counters_errors="x\n")
    report = assess(health_snapshot(tmp_path, {"NX": ("nxos", nx), "SW1": ("eos", sw)}))
    c = checks(report, "NX")
    assert c["system.cpu"].status is S.PASS and c["system.cpu"].value == 3.7
    assert c["system.memory"].status is S.PASS
    e = checks(report, "SW1")
    # no CPU/memory parser for EOS yet: NOT_ASSESSED, not PASS and not scored
    assert e["system.cpu"].status is S.NOT_ASSESSED
    assert "no parser" in e["system.cpu"].message


def test_policy_validation() -> None:
    with pytest.raises(ValueError):
        HealthPolicy(cpu_warn=95, cpu_fail=90)


def test_cli_health_offline_and_live(tmp_path: Path, healthy_r1: Path,
                                     capsys: pytest.CaptureFixture[str]) -> None:
    tb = make_testbed(tmp_path, {"R1": ("iosxe", healthy_r1)})
    code = main(["health", "-t", str(tb), "-o", str(tmp_path / "out"), "--retries", "0"])
    assert code == ExitCode.FAILED
    out = capsys.readouterr().out
    assert "Overall health" in out and "R1" in out
    snaps = [p for p in (tmp_path / "out" / "Health").glob("Health_*") if p.is_dir()]
    assert len(snaps) == 1
    data = json.loads((snaps[0] / "health.json").read_text("utf-8"))
    assert data["status"] == "FAIL" and data["devices"][0]["critical_failed"] == [
        "routing.bgp_sessions"]
    assert data["scoring"]["critical_cap"] == CRITICAL_CAP
    # offline on the saved snapshot gives the same result
    js = tmp_path / "h.json"
    assert main(["health", "--snapshot", str(snaps[0]), "--json", str(js)]) == ExitCode.FAILED
    assert json.loads(js.read_text("utf-8"))["devices"] == data["devices"]


def test_cli_health_input_errors(tmp_path: Path, healthy_r1: Path) -> None:
    tb = make_testbed(tmp_path, {"R1": ("iosxe", healthy_r1)})
    assert main(["health"]) == ExitCode.INVALID_INPUT
    assert main(["health", "-t", str(tb), "--snapshot", str(tmp_path)]) == \
        ExitCode.INVALID_INPUT
    assert main(["health", "-t", str(tb), "--cpu-warn", "95", "--cpu-fail", "90"]) == \
        ExitCode.INVALID_INPUT
    assert main(["health", "-t", str(tb), "--dry-run"]) == ExitCode.OK


# --------------------------------------------------------------------------- #
# parsers audit / test
# --------------------------------------------------------------------------- #
def test_parsers_audit(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cf = tmp_path / "commands.txt"
    cf.write_text("show version\nshow ip interface brief\nshow processes cpu sorted\n"
                  "show platform hardware qfp active statistics drop\n", "utf-8")
    js = tmp_path / "audit.json"
    code = main(["parsers", "audit", "--os", "iosxe", "-cf", str(cf), "-c", "reload",
                 "--json", str(js)])
    assert code == ExitCode.OK
    data = json.loads(js.read_text("utf-8"))
    st = {c["command"]: c for c in data["commands"]}
    assert st["show version"]["status"] == "NATIVE" and st["show version"]["features"] == [
        "platform"]
    assert st["show processes cpu sorted"]["status"] == "NATIVE"
    assert st["show platform hardware qfp active statistics drop"]["status"].startswith(
        "RAW_ONLY")
    assert st["reload"]["status"] == "REJECTED"
    assert data["parsed"] == 3 and data["total"] == 4
    assert main(["parsers", "audit", "--os", "iosxe", "-cf", str(cf),
                 "--min-coverage", "90"]) == ExitCode.FAILED
    assert main(["parsers", "audit", "--os", "iosxe"]) == ExitCode.INVALID_INPUT


def test_parsers_test(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    f = tmp_path / "out.txt"
    f.write_text(CPU.format(4), "utf-8")
    js = tmp_path / "p.json"
    assert main(["parsers", "test", "--os", "iosxe", "-c", "show processes cpu sorted",
                 "-f", str(f), "--json", str(js), "-q"]) == ExitCode.OK
    assert json.loads(js.read_text("utf-8"))["five_min_cpu"] == 4
    assert "PASS" in capsys.readouterr().out
    f.write_text("                ^\n% Invalid input detected at '^' marker.\n", "utf-8")
    assert main(["parsers", "test", "--os", "iosxe", "-c", "show processes cpu",
                 "-f", str(f)]) == ExitCode.FAILED
    f.write_text("nothing useful\n", "utf-8")
    assert main(["parsers", "test", "--os", "iosxe", "-c", "show processes cpu",
                 "-f", str(f)]) == ExitCode.FAILED
    f.write_text("   \n", "utf-8")
    assert main(["parsers", "test", "--os", "iosxe", "-c", "show processes cpu",
                 "-f", str(f)]) == ExitCode.FAILED
    f.write_text("data\n", "utf-8")
    pytest.importorskip("netfish")  # genie absent in CI: no parser -> 4
    from netfish.genie_compat import genie_available
    from netfish.parsing.selector import ntc_available

    if not genie_available():
        # 0.3.2: the hybrid selector also tries NTC; an NTC template that finds nothing in
        # arbitrary text is a PARSE_ERROR (1), no parser at all is INCOMPLETE (4)
        assert main(["parsers", "test", "--os", "iosxe", "-c", "show clock", "-f",
                     str(f)]) == (ExitCode.FAILED if ntc_available() else ExitCode.INCOMPLETE)
        assert main(["parsers", "test", "--os", "iosxe", "-c", "show clock", "-f", str(f),
                     "--genie"]) == ExitCode.INVALID_INPUT
    assert main(["parsers", "test", "--os", "iosxe", "-c", "show clock", "-f",
                 str(tmp_path / "missing.txt")]) == ExitCode.INVALID_INPUT

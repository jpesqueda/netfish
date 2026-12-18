"""0.3.2 collection reliability: per-command timeouts, complete PRE reuse,
selective offline re-parsing, EXPECTED roll-up and parser registry metadata.

Mock devices only (no network). These prove the workflow logic, not behaviour of
real devices under load.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from netfish.assurance.commands import CommandComparison, ObjectChange, _rollup
from netfish.cli import main
from netfish.cli_activity import read_command_specs
from netfish.exceptions import TestbedError
from netfish.parsing.registry import get_parser_registry
from netfish.semantic.status import SemanticStatus as S
from netfish.snapshot import Snapshot, reparse

LAB = Path(__file__).resolve().parents[1] / "examples" / "lab"
VERSION = (LAB / "mocks" / "ACC-SW1" / "show_version.txt").read_text("utf-8")


def _testbed(tmp: Path, durations: dict[str, float]) -> Path:
    tb = {"devices": {"SW1": {"os": "iosxe", "connections": {"cli": {
        "protocol": "mock", "ip": "192.0.2.50", "settings": {
            "outputs": {"show version": VERSION, "show clock": "10:00:00 UTC Mon Dec 7 2026",
                        "show ip route summary": "IP routing table name is default\n",
                        "show logging": "Syslog logging: enabled\n"},
            "command_durations": durations}}}}}}
    path = tmp / "tb.yaml"
    path.write_text(yaml.safe_dump(tb), "utf-8")
    return path


def test_command_file_yaml_timeouts(tmp_path: Path) -> None:
    f = tmp_path / "c.yaml"
    f.write_text("commands:\n  - show clock\n  - {command: show logging, timeout: 5}\n", "utf-8")
    assert read_command_specs(f) == (["show clock", "show logging"], {"show logging": 5.0})
    f.write_text("commands:\n  - {command: show logging, timeout: -1}\n", "utf-8")
    with pytest.raises(TestbedError, match="> 0"):
        read_command_specs(f)
    f.write_text("commands:\n  - {command: show logging, timeout: soon}\n", "utf-8")
    with pytest.raises(TestbedError, match="number"):
        read_command_specs(f)


def test_per_command_timeout_is_applied_during_execution(tmp_path: Path) -> None:
    """show logging takes 100 s (simulated): its own 30 s timeout makes it time out,
    while show ip route summary (200 s) succeeds thanks to its 300 s timeout even
    though the default command timeout is 180 s."""
    tb = _testbed(tmp_path, {"show logging": 100, "show ip route summary": 200})
    cf = tmp_path / "cmds.yaml"
    cf.write_text("commands:\n  - show clock\n  - {command: show logging, timeout: 30}\n"
                  "  - {command: show ip route summary, timeout: 300}\n", "utf-8")
    code = main(["pre", "-t", str(tb), "-cf", str(cf), "-o", str(tmp_path / "o"),
                 "--no-progress"])
    snap = Snapshot.load(tmp_path / "o" / "Pre_Checks")
    cmds = snap.commands["SW1"]
    assert "show ip route summary" in cmds and "show clock" in cmds
    assert "show logging" not in cmds  # timed out under its own timeout
    assert code != 0  # the capture is incomplete and says so
    ev = {e["executed"]: e for e in snap.evidence["SW1"] if e.get("executed")}
    assert ev["show logging"]["timeout"] == 30.0
    assert ev["show ip route summary"]["timeout"] == 300.0
    assert snap.collection["command_timeouts"] == {"show logging": 30.0,
                                                   "show ip route summary": 300.0}


def test_default_and_registry_timeouts(tmp_path: Path) -> None:
    """Without a per-command value: --timeout for ordinary commands; the registry's
    recommendation (show logging: high cost) when it is longer than --timeout."""
    tb = _testbed(tmp_path, {"show clock": 100, "show logging": 100})
    cf = tmp_path / "cmds.txt"
    cf.write_text("show clock\nshow logging\n", "utf-8")
    main(["pre", "-t", str(tb), "-cf", str(cf), "-o", str(tmp_path / "a"), "--no-progress",
          "--timeout", "50"])
    cmds = Snapshot.load(tmp_path / "a" / "Pre_Checks").commands["SW1"]
    assert "show clock" not in cmds and "show logging" in cmds
    main(["pre", "-t", str(tb), "-cf", str(cf), "-o", str(tmp_path / "b"), "--no-progress"])
    assert "show clock" in Snapshot.load(tmp_path / "b" / "Pre_Checks").commands["SW1"]


def test_post_reuse_pre_restores_timeouts_and_files(tmp_path: Path,
                                                   capsys: pytest.CaptureFixture[str]) -> None:
    tb = _testbed(tmp_path, {"show logging": 100})
    cf = tmp_path / "cmds.yaml"
    cf.write_text("commands:\n  - show clock\n  - {command: show logging, timeout: 300}\n",
                  "utf-8")
    rules = tmp_path / "rules.yaml"
    rules.write_text("rules: []\n", "utf-8")
    out = tmp_path / "act"
    assert main(["pre", "-t", str(tb), "-cf", str(cf), "-o", str(out), "--no-progress",
                 "--change", "CHG1"]) == 0
    pre_dir = out / "CHG1" / "Pre_Checks"
    st = Snapshot.load(pre_dir).collection
    assert st["command_timeouts"] == {"show logging": 300.0}
    assert "password" not in json.dumps(st).lower()
    capsys.readouterr()
    main(["post", "--pre", str(pre_dir), "--reuse-pre", "-o", str(out), "--no-progress"])
    text = capsys.readouterr().out
    assert "Reusing PRE settings" in text
    post = Snapshot.load(out / "CHG1" / "Post_Checks")
    assert "show logging" in post.commands["SW1"]  # the 300 s PRE timeout was reused
    assert post.collection["command_timeouts"] == {"show logging": 300.0}


def test_reuse_detects_changed_profile_file(tmp_path: Path,
                                           capsys: pytest.CaptureFixture[str]) -> None:
    tb = _testbed(tmp_path, {})
    prof = tmp_path / "p.yaml"
    prof.write_text("name: mine\ndescription: test\ncommands:\n  iosxe:\n  - show clock\n",
                    "utf-8")
    out = tmp_path / "act"
    assert main(["pre", "-t", str(tb), "--profile", str(prof), "-o", str(out),
                 "--no-progress", "--change", "C2"]) == 0
    prof.write_text("name: mine\ndescription: test\ncommands:\n  iosxe:\n  - show logging\n",
                    "utf-8")
    capsys.readouterr()
    main(["post", "--pre", str(out / "C2" / "Pre_Checks"), "--reuse-pre", "-o", str(out),
          "--no-progress"])
    text = capsys.readouterr().out
    assert "changed since PRE" in text and "PRE copy" in text
    post = Snapshot.load(out / "C2" / "Post_Checks")
    assert "show clock" in post.commands["SW1"] and "show logging" not in post.commands["SW1"]
    capsys.readouterr()
    main(["post", "--pre", str(out / "C2" / "Pre_Checks"), "--reuse-pre", "-o", str(out),
          "--no-progress", "--use-current-files", "--overwrite"])
    assert "--use-current-files" in capsys.readouterr().out
    post = Snapshot.load(out / "C2" / "Post_Checks")
    assert "show logging" in post.commands["SW1"]


def test_selective_reparse_keeps_other_commands(tmp_path: Path) -> None:
    tb = _testbed(tmp_path, {})
    cf = tmp_path / "c.txt"
    cf.write_text("show version\nshow clock\n", "utf-8")
    main(["pre", "-t", str(tb), "-cf", str(cf), "-o", str(tmp_path / "o"), "--no-progress"])
    src = tmp_path / "o" / "Pre_Checks"
    snap = Snapshot.load(src)
    new = reparse(snap, only_commands=["show version"], devices=["SW1"])
    assert new.snapshot_id != snap.snapshot_id and new.source_snapshot == snap.snapshot_id
    assert new.reparse_info["selection"]["commands"] == ["show version"]
    assert new.parsing["SW1"]["show clock"] == snap.parsing["SW1"]["show clock"]
    assert main(["reparse", "--snapshot", str(src), "--output", str(tmp_path / "r"),
                 "--device", "SW1", "-c", "show version", "--backend", "native"]) in (0, 4)
    assert (tmp_path / "r" / "manifest.json").is_file()
    assert Snapshot.load(src).snapshot_id == snap.snapshot_id  # original untouched


def test_expected_rollup_is_blue_not_pass() -> None:
    cc = CommandComparison("SW1", "show interfaces status")
    cc.objects = [ObjectChange("Gi1/0/1", "modified", S.CHANGE, expected=True)]
    assert _rollup(cc) is S.EXPECTED
    cc.objects.append(ObjectChange("Gi1/0/2", "modified", S.FAIL))
    assert _rollup(cc) is S.FAIL
    assert S.EXPECTED.rank < S.CHANGE.rank if hasattr(S.EXPECTED, "rank") else True


def test_registry_metadata_is_honest() -> None:
    entries = get_parser_registry().entries(os_name="iosxe")
    assert entries
    for e in entries:
        d = e.to_dict()
        assert d["evidence_level"] in ("fixture", "upstream-fixture", "none")
        assert d["compatibility_status"] in ("verified", "derived", "declared")
        assert "real" not in d["evidence_level"]
    derived = [e for e in entries if e.backend == "genie_native"]
    assert derived and all(e.compatibility_status in ("verified", "derived") for e in derived)


def test_parser_matrix_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "m.json"
    assert main(["parser", "matrix", "--os", "iosxe,nxos", "--json", str(out)]) == 0
    data = json.loads(out.read_text())
    assert data["platforms"] == ["iosxe", "nxos"] and len(data["commands"]) > 40
    run = next(r for r in data["commands"] if r["command"] == "show running-config")
    assert run["platforms"]["iosxe"]["classification"] == "RAW_ONLY"
    assert "No entry claims real-device testing" in capsys.readouterr().out


def test_command_report_quick_filters_and_side_by_side() -> None:
    from netfish.reports.html import _command_section, _quick_tags

    base = {"device": "SW1", "platform": "iosxe", "method": "RAW", "objects": [],
            "reasons": [], "warnings": [], "backends": ["none"], "pre_parsed": None,
            "post_parsed": None, "validation_status": "UNVERIFIED"}
    ok = {**base, "command": "show a", "status": "CHANGE",
          "execution": {"pre": "SUCCESS", "post": "SUCCESS"},
          "parser": {"pre": {"status": "PARSED"}, "post": {"status": "PARSE_ERROR"}},
          "raw_diff": ["- x", "+ <y>"], "pre_raw": "x\n", "post_raw": "<y>\n"}
    gone = {**base, "command": "show b", "status": "FAIL",
            "execution": {"pre": "SUCCESS", "post": "TIMEOUT"},
            "parser": {"pre": {"status": "PARSED"}, "post": {}},
            "raw_diff": [], "pre_raw": "x\n", "post_raw": None}
    assert _quick_tags(ok, True) == "changed parser"
    assert _quick_tags(gone, False) == "failed missing"
    html = "\n".join(_command_section({"command_comparison": {
        "status": "FAIL", "counts": {}, "methods": {}, "results": [ok, gone]}}))
    assert 'id="cc-quick"' in html and 'data-quick="failed missing"' in html
    assert "PRE / POST RAW side by side" in html and "&lt;y&gt;" in html
    assert "<y>" not in html


def test_additional_normalizers() -> None:
    from netfish import normalize as n

    assert n.vrf_name("Global") == "default" and n.vrf_name("MGMT") == "MGMT"
    assert n.admin_status("administratively down") == "down" and n.admin_status("x") == "x"
    assert n.duplex("a-full") == "full" and n.duplex("Half-duplex") == "half"
    assert n.mtu("MTU 9216 bytes") == 9216 and n.mtu("jumbo") == "jumbo"
    assert n.power_watts("15.4W") == 15.4 and n.power_watts("350 mW") == 0.35
    assert n.optical_dbm("-2.30 dBm") == -2.3 and n.optical_dbm("N/A") == "N/A"
    assert n.optical_dbm(None) is None
    assert n.timestamp_iso("*10:11:12.345 UTC Mon Jan 5 2026") == \
        "2026-01-05T10:11:12.345000+00:00"
    assert n.timestamp_iso("2026-01-02 03:04:05") == "2026-01-02T03:04:05"
    assert n.timestamp_iso("00:01:02") == "00:01:02"
    assert n.ip_address("2001:DB8::0001") == "2001:db8::1"
    assert n.normalizer("dbm") is n.optical_dbm

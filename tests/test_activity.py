"""Phase 2 (0.2.0): inventories, PRE/POST activity CLI, logs, raw evidence and reparse."""

from __future__ import annotations

import json
import logging
import sys
import types
from pathlib import Path
from typing import Any, ClassVar

import pytest

from netfish import load_testbed, take_snapshot
from netfish.assurance.activity import Activity, validate_change_id
from netfish.cli import main
from netfish.cli_activity import is_read_only, read_command_file
from netfish.exceptions import SnapshotError, TestbedError
from netfish.inventory import (
    build_testbed,
    normalize_platform,
    parse_csv,
    parse_txt,
    read_records,
    supported_platforms,
    valid_address,
    validate,
)
from netfish.logging_setup import activity_log, redact
from netfish.snapshot import Snapshot, reparse
from netfish.status import CaptureStatus, ExitCode, worst_exit

from .conftest import LAB_DIR

MOCK_TB = str(LAB_DIR / "testbed_mock.yaml")
MOCK_TB_AFTER = str(LAB_DIR / "testbed_mock_after.yaml")
SECRET = "S3cr3t-pa55"


# --------------------------------------------------------------------------- #
# Inventory
# --------------------------------------------------------------------------- #
def test_parse_txt_formats() -> None:
    recs = parse_txt("# core\n192.0.2.10\nCORE-SW02 192.0.2.11 nxos  # dc\n\n"
                     "edge 192.0.2.12:2222\n[2001:db8::1]:830\n", "hosts.txt")
    assert [(r.name, r.address, r.platform, r.port) for r in recs] == [
        ("192.0.2.10", "192.0.2.10", None, None),
        ("CORE-SW02", "192.0.2.11", "nxos", None),
        ("edge", "192.0.2.12", None, 2222),
        ("2001:db8::1", "2001:db8::1", None, 830),
    ]
    assert recs[1].source == "hosts.txt:3"
    with pytest.raises(TestbedError, match="hosts.txt:1"):
        parse_txt("a b c d", "hosts.txt")


def test_parse_csv_flexible_headers() -> None:
    text = ("Hostname,Mgmt_IP,OS,Port\nCORE-SW01,192.0.2.10,IOS-XE,\n"
            "DC-NX01,192.0.2.12,nxos,22\n,,,\n")
    recs = parse_csv(text, "inv.csv")
    assert [(r.name, r.address, r.platform, r.port) for r in recs] == [
        ("CORE-SW01", "192.0.2.10", "IOS-XE", None), ("DC-NX01", "192.0.2.12", "nxos", 22)]
    with pytest.raises(TestbedError, match="needs an 'ip' or 'hostname'"):
        parse_csv("foo,bar\n1,2\n")
    with pytest.raises(TestbedError, match="empty CSV"):
        parse_csv("")
    with pytest.raises(TestbedError, match="invalid port"):
        parse_csv("ip,port\n192.0.2.1,x\n")


def test_validate_reports_all_problems_together() -> None:
    recs = parse_txt("192.0.2.1\nbad_addr!\n192.0.2.1\nR9 192.0.2.9 vrp\n999.1.1.1\n"
                     "R10 192.0.2.1\n", "h.txt")
    with pytest.raises(TestbedError) as exc:
        validate(recs, platform="iosxe")
    msg = str(exc.value)
    assert "h.txt:2" in msg and "h.txt:3: duplicate device" in msg
    assert "unsupported platform 'vrp'" in msg and "h.txt:5: invalid IP" in msg
    assert "h.txt:6: duplicate address" in msg
    with pytest.raises(TestbedError, match="no platform"):
        validate(parse_txt("192.0.2.1"))
    with pytest.raises(TestbedError, match="no devices"):
        validate([])
    ok = validate(parse_txt("A 192.0.2.1 nx-os\nb.example.com"), platform="cisco_xe")
    assert [r.platform for r in ok] == ["nxos", "iosxe"]


def test_platform_and_address_helpers() -> None:
    assert normalize_platform(" IOS-XE ") == "iosxe"
    assert valid_address("2001:db8::1") and valid_address("core-sw01.example.com")
    assert not valid_address("10.0.0") and not valid_address("-bad")
    assert {"iosxe", "nxos", "eos"} <= set(supported_platforms())


def test_read_records(tmp_path: Path) -> None:
    (tmp_path / "h.csv").write_text("﻿hostname,ip,platform\nR1,192.0.2.1,iosxe\n",
                                    encoding="utf-8")
    assert read_records(tmp_path / "h.csv")[0].name == "R1"  # BOM from Excel is fine
    (tmp_path / "h.txt").write_text("192.0.2.1\n", encoding="utf-8")
    assert read_records(tmp_path / "h.txt")[0].address == "192.0.2.1"
    with pytest.raises(TestbedError, match="not found"):
        read_records(tmp_path / "missing.txt")


def test_build_testbed_keeps_secret_out_of_repr() -> None:
    tb = build_testbed(validate(parse_txt("R1 192.0.2.1:2222 iosxe")), username="admin",
                       password=SECRET, enable_password="en", settings={"conn_timeout": 5})
    dev = tb["R1"]
    conn = dev.connections["cli"]
    assert (conn.address, conn.port, conn.backend) == ("192.0.2.1", 2222, "netmiko")
    assert conn.settings == {"conn_timeout": 5}
    creds = dev._credentials("default")
    assert creds == {"username": "admin", "password": SECRET, "enable_password": "en"}
    assert SECRET not in repr(tb.credentials) and SECRET not in str(tb.spec)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(("cmd", "ok"), [
    ("show version", True), ("sh run", True), ("display current-configuration", True),
    ("tmsh list ltm pool", True), ("ping 192.0.2.1", True),
    ("configure terminal", False), ("conf t", False), ("reload", False), ("write mem", False),
    ("copy run start", False), ("clear counters", False), ("tmsh delete ltm pool p", False),
    ("", False), ("debug ip packet", False),
])
def test_is_read_only(cmd: str, ok: bool) -> None:
    assert is_read_only(cmd) is ok


def test_read_command_file(tmp_path: Path) -> None:
    f = tmp_path / "cmds.txt"
    f.write_text("# comment\nshow version\n\n! cisco comment\nshow clock\n", encoding="utf-8")
    assert read_command_file(f) == ["show version", "show clock"]
    with pytest.raises(TestbedError):
        read_command_file(tmp_path / "nope.txt")


def test_redaction() -> None:
    assert redact("password=hunter2") == "password=***"
    assert "0822455D0A16" not in redact("tacacs-server key 7 0822455D0A16")
    assert redact("enable secret cisco") == "enable secret ***"
    assert redact("no password configured") == "no password configured"


def test_activity_log_writes_and_redacts(tmp_path: Path) -> None:
    path = tmp_path / "Logs" / "pre.log"
    with activity_log(path):
        logging.getLogger("netfish.test").debug("login password=%s", "hunter2")
    logging.getLogger("netfish.test").warning("after")  # handler removed
    text = path.read_text(encoding="utf-8")
    assert "password=***" in text and "hunter2" not in text and "after" not in text


def test_worst_exit() -> None:
    assert worst_exit() is ExitCode.OK
    assert worst_exit(ExitCode.FAILED, ExitCode.INCOMPLETE) is ExitCode.INCOMPLETE
    assert worst_exit(ExitCode.INCOMPLETE, ExitCode.COLLECTION_FAILED) is ExitCode.COLLECTION_FAILED
    assert worst_exit(ExitCode.OK, ExitCode.INTERNAL_ERROR) is ExitCode.INTERNAL_ERROR


def test_activity_layout(tmp_path: Path) -> None:
    act = Activity.create(tmp_path, "CHG12345")
    assert act.root == tmp_path / "CHG12345" and act.logs.name == "Logs"
    for bad in ("../x", "a/b", "", ".hidden", "x" * 65):
        with pytest.raises(SnapshotError):
            validate_change_id(bad)
    with pytest.raises(SnapshotError, match="no Pre_Checks"):
        act.latest("pre")
    snap = take_snapshot(load_testbed(MOCK_TB), features=["platform"])
    first = act.new_snapshot_target("pre")
    snap.save(first)
    with pytest.raises(SnapshotError):
        act.new_snapshot_target("pre")
    second = act.new_snapshot_target("pre", timestamp=True)
    snap2 = take_snapshot(load_testbed(MOCK_TB), features=["platform"])
    snap2.taken_at = "9999-01-01T00:00:00+00:00"
    snap2.save(second)
    snap.save(act.root / "Pre_Checks_reparsed_20260101-000000")  # not a PRE snapshot
    assert act.snapshots("pre") == [first, second]
    assert act.latest("pre") == second
    assert Activity.create(tmp_path).root == tmp_path


# --------------------------------------------------------------------------- #
# Raw evidence and reparse
# --------------------------------------------------------------------------- #
def test_raw_outputs_kept_when_parser_fails(tmp_path: Path) -> None:
    tb = load_testbed({"devices": {"R1": {"os": "iosxe", "connections": {"cli": {
        "protocol": "mock", "settings": {"outputs": {
            "show ip interface brief": "  ^\n% Invalid input detected at '^' marker.",
            "show version": "garbage"}}}}}}})
    snap = take_snapshot(tb, features=["interface", "platform"])
    rec = snap.captures["R1"]
    assert rec.features["interface"].status is CaptureStatus.COMMAND_ERROR
    assert rec.features["platform"].status is not CaptureStatus.SUCCESS
    assert snap.raw["R1"]["show version"] == "garbage"
    assert "% Invalid input" in snap.raw["R1"]["show ip interface brief"]


def test_reparse_is_offline_and_non_destructive(tmp_path: Path) -> None:
    tb = load_testbed(MOCK_TB)
    snap = take_snapshot(tb, features=["interface", "platform"], change_id="CHG9")
    src = snap.save(tmp_path / "pre")
    before = (src / "manifest.json").read_text(encoding="utf-8")
    again = reparse(src)
    assert again.features == snap.features
    assert again.source_snapshot == snap.snapshot_id and again.snapshot_id != snap.snapshot_id
    assert again.change_id == "CHG9" and again.status is CaptureStatus.SUCCESS
    assert (src / "manifest.json").read_text(encoding="utf-8") == before

    # recover from a PARSE_ERROR: corrupt the saved parse result, reparse from raw
    broken = Snapshot.load(src)
    broken.features["R1"].pop("interface")
    broken.captures["R1"].features["interface"].status = CaptureStatus.PARSE_ERROR
    fixed = reparse(broken)
    assert fixed.captures["R1"].features["interface"].status is CaptureStatus.SUCCESS
    assert fixed.features["R1"]["interface"] == snap.features["R1"]["interface"]


def test_reparse_without_raw_is_missing_data() -> None:
    snap = take_snapshot(load_testbed(MOCK_TB), features=["platform"])
    snap.raw.clear()
    snap.captures["SW1"].connect_status = CaptureStatus.TIMEOUT
    out = reparse(snap)
    assert out.captures["R1"].features["platform"].status is CaptureStatus.MISSING_DATA
    assert out.captures["SW1"].status is CaptureStatus.TIMEOUT
    assert out.exit_code() is ExitCode.COLLECTION_FAILED


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def test_cli_pre_post_compare_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    base = ["-o", str(tmp_path), "--change", "CHG1", "-f", "interface", "platform"]
    assert main(["pre", "-t", MOCK_TB, *base]) == 0
    out = capsys.readouterr().out
    assert "NETFISH PRE SNAPSHOT" in out and "SUCCESS" in out
    act = tmp_path / "CHG1"
    assert (act / "Pre_Checks" / "manifest.json").is_file()
    assert (act / "Logs" / "pre.log").is_file()

    # a second PRE without --overwrite/--timestamp is refused before connecting
    assert main(["pre", "-t", MOCK_TB, *base]) == 2
    assert "already" in capsys.readouterr().err

    assert main(["post", "-t", MOCK_TB_AFTER, *base, "--compare"]) == 1  # changes
    out = capsys.readouterr().out
    assert "Loopback0.enabled" in out and "Overall status: CHANGE" in out
    diffs = list((act / "Diffs").glob("compare_*.json"))
    assert len(diffs) == 1 and json.loads(diffs[0].read_text("utf-8"))["status"] == "CHANGE"
    assert (act / "Logs" / "comparison.log").is_file()
    manifest = json.loads((act / "Post_Checks" / "manifest.json").read_text("utf-8"))
    assert manifest["change_id"] == "CHG1" and manifest["label"] == "post"

    assert main(["compare", "--change", "CHG1", "-o", str(tmp_path), "--json",
                 str(tmp_path / "c.json")]) == 1
    assert json.loads((tmp_path / "c.json").read_text("utf-8"))["changed"] is True
    # a snapshot compared with itself is refused, even with --force (0.3.0)
    assert main(["compare", "--pre", str(act / "Pre_Checks"),
                 "--post", str(act / "Pre_Checks")]) == 2
    assert main(["compare", "--pre", str(act / "Pre_Checks"),
                 "--post", str(act / "Pre_Checks"), "--force"]) == 2
    assert main(["compare", "--pre", str(act / "Pre_Checks")]) == 2


def test_cli_post_compare_without_pre_fails_early(tmp_path: Path,
                                                  capsys: pytest.CaptureFixture[str]) -> None:
    rc = main(["post", "-t", MOCK_TB, "-o", str(tmp_path), "--change", "X", "--compare"])
    assert rc == 4
    assert "no Pre_Checks snapshot" in capsys.readouterr().err
    assert not (tmp_path / "X" / "Post_Checks").exists()


def test_cli_input_errors(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    o = ["-o", str(tmp_path)]
    assert main(["pre", *o]) == 2  # no device source
    assert main(["pre", "-t", MOCK_TB, "-ho", "192.0.2.1", *o]) == 2
    assert main(["pre", "-t", MOCK_TB, "-u", "x", *o]) == 2
    assert main(["pre", "-ho", "192.0.2.1", "--platform", "iosxe", *o, "--dry-run"]) == 2
    assert main(["pre", "-t", MOCK_TB, "-c", "reload", *o]) == 2
    assert main(["pre", "-t", MOCK_TB, "-f", "nope", *o]) == 2
    assert main(["pre", "-t", MOCK_TB, "--change", "../x", *o]) == 2
    assert main(["pre", "-t", MOCK_TB, "-d", "R9", *o]) == 2
    err = capsys.readouterr().err
    assert "exactly one of" in err and "read-only" in err and "invalid change ID" in err


def test_cli_dry_run_does_not_connect(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    hosts = tmp_path / "hosts.csv"
    hosts.write_text("hostname,ip,platform\nCORE-SW01,192.0.2.10,iosxe\n"
                     "DC-NX01,192.0.2.12,nxos\n", encoding="utf-8")
    rc = main(["pre", "-hf", str(hosts), "-u", "admin", "--dry-run", "-o", str(tmp_path)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "DC-NX01" in out and "nxos" in out and "[dry-run]" in out
    assert not (tmp_path / "Pre_Checks").exists()


class FakeNetmiko:
    """Netmiko stand-in: answers with the R1 lab outputs; 192.0.2.66 rejects logins."""

    seen: ClassVar[list[dict[str, Any]]] = []
    kwargs: ClassVar[list[dict[str, Any]]] = []

    def __init__(self, **params: Any) -> None:
        FakeNetmiko.seen.append(params)
        if params["host"] == "192.0.2.66":
            raise type("NetmikoAuthenticationException", (Exception,), {})("auth failed")
        self.alive = True

    def is_alive(self) -> bool:
        return self.alive

    def send_command(self, cmd: str, **kw: Any) -> str:
        FakeNetmiko.kwargs.append(kw)
        name = cmd.replace(" ", "_") + ".txt"
        return (LAB_DIR / "mocks" / "R1" / name).read_text(encoding="utf-8")

    def disconnect(self) -> None:
        self.alive = False


@pytest.fixture
def fake_netmiko(monkeypatch: pytest.MonkeyPatch) -> type[FakeNetmiko]:
    mod = types.ModuleType("netmiko")
    mod.ConnectHandler = FakeNetmiko  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "netmiko", mod)
    FakeNetmiko.seen = []
    FakeNetmiko.kwargs = []
    return FakeNetmiko


def test_cli_inventory_flow_with_env_password(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                              fake_netmiko: type[FakeNetmiko],
                                              capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("NETFISH_PASSWORD", SECRET)
    hosts = tmp_path / "hosts.txt"
    hosts.write_text("R1 192.0.2.1\nBAD 192.0.2.66\n", encoding="utf-8")
    rc = main(["pre", "-hf", str(hosts), "-u", "admin", "--platform", "iosxe",
               "--change", "CHG7", "-o", str(tmp_path), "--retries", "3",
               "--conn-timeout", "5", "--timeout", "60", "-w", "2"])
    assert rc == 3  # BAD rejected the credentials
    assert len([p for p in fake_netmiko.seen if p["host"] == "192.0.2.66"]) == 1  # no retry
    params = next(p for p in fake_netmiko.seen if p["host"] == "192.0.2.1")
    assert params["conn_timeout"] == 5 and "read_timeout_override" not in params
    assert fake_netmiko.kwargs and all(k == {"read_timeout": 60} for k in fake_netmiko.kwargs)
    assert params["password"] == SECRET
    act = tmp_path / "CHG7"
    snap = Snapshot.load(act / "Pre_Checks")
    assert snap.captures["BAD"].status is CaptureStatus.AUTHENTICATION_ERROR
    assert snap.captures["R1"].status is CaptureStatus.SUCCESS
    for f in act.rglob("*"):  # the password is never written anywhere
        if f.is_file():
            assert SECRET not in f.read_text(encoding="utf-8", errors="replace"), f
    assert SECRET not in capsys.readouterr().out


def test_cli_password_flag_warns(tmp_path: Path, fake_netmiko: type[FakeNetmiko],
                                 capsys: pytest.CaptureFixture[str]) -> None:
    rc = main(["pre", "-ho", "192.0.2.1", "-u", "admin", "-p", SECRET, "--platform", "iosxe",
               "-o", str(tmp_path), "-f", "interface"])
    assert rc == 0
    assert "visible in shell history" in capsys.readouterr().err


def test_connection_retries_with_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    import netfish.snapshot as snapmod

    sleeps: list[float] = []
    monkeypatch.setattr(snapmod.time, "sleep", sleeps.append)
    tb = load_testbed({"devices": {
        "R1": {"os": "iosxe", "connections": {"cli": {"protocol": "mock",
                                                      "settings": {"fail_timeout": True}}}},
        "R2": {"os": "iosxe", "connections": {"cli": {"protocol": "mock",
                                                      "settings": {"fail_auth": True}}}}}})
    snap = take_snapshot(tb, features=["interface"], retries=3, backoff=0.5, workers=1)
    assert snap.captures["R1"].status is CaptureStatus.TIMEOUT
    assert snap.captures["R2"].status is CaptureStatus.AUTHENTICATION_ERROR
    assert sleeps == [0.5, 1.0, 2.0]  # R1 only: authentication errors are not retried
    with pytest.raises(ValueError):
        take_snapshot(tb, retries=-1)


def test_cli_reparse(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    src = tmp_path / "Pre"
    assert main(["learn", "-t", MOCK_TB, "-f", "interface", "-o", str(src)]) == 0
    assert main(["reparse", "-s", str(src), "-o", str(tmp_path / "new")]) == 0
    assert "Reparsed snapshot saved" in capsys.readouterr().out
    assert Snapshot.load(tmp_path / "new").source_snapshot == Snapshot.load(src).snapshot_id
    assert main(["reparse", "-s", str(src), "-o", str(src)]) == 2
    assert main(["reparse", "-s", str(src), "-o", str(tmp_path / "new")]) == 2
    assert main(["reparse", "-s", str(src)]) == 0
    assert len(list(tmp_path.glob("Pre_reparsed_*"))) == 1

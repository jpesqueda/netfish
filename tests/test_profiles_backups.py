"""Phase 2b (0.2.0): activity profiles, configuration backups and listing commands."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from netfish import compare, load_testbed, take_snapshot
from netfish.cli import main
from netfish.exceptions import NetfishError
from netfish.profiles import BACKUP_COMMANDS, Profile, ProfileError, list_profiles, load_profile
from netfish.snapshot import Snapshot
from netfish.status import CaptureStatus, ResultStatus

from .conftest import LAB_DIR

R1_DIR = str(LAB_DIR / "mocks" / "R1")
CONFIG = ("Building configuration...\n\nCurrent configuration : 120 bytes\n"
          "! Last configuration change at 10:00:00 UTC Mon Dec 7 2026\n"
          "hostname R1\ninterface Loopback0\n ip address 10.255.0.1 255.255.255.255\n")


def tb(r1_outputs: dict[str, str] | None = None, nx_outputs: dict[str, str] | None = None,
       **r1_settings: Any) -> Any:
    devices: dict[str, Any] = {
        "R1": {"os": "iosxe", "connections": {"cli": {"protocol": "mock", "settings": {
            "outputs_dir": R1_DIR, "outputs": r1_outputs or {}, **r1_settings}}}},
    }
    if nx_outputs is not None:
        devices["NX1"] = {"os": "nxos", "connections": {"cli": {"protocol": "mock", "settings": {
            "outputs": nx_outputs}}}}
    return load_testbed({"devices": devices})


# --------------------------------------------------------------------------- #
# Profiles
# --------------------------------------------------------------------------- #
def test_builtin_profiles_are_valid_and_read_only() -> None:
    profiles = {p.name: p for p in list_profiles()}
    expected = {"full", "upgrade", "reload", "routing", "switching", "interface", "vlan", "bgp",
                "ospf", "tacacs", "aaa", "datacenter", "vpc", "vxlan", "health", "config",
                "custom", "enterprise", "topology"}
    assert expected == set(profiles)
    for prof in profiles.values():
        assert prof.description
        assert all(not c.lower().startswith(("conf", "reload", "write", "copy", "clear"))
                   for c in prof.all_commands())
    assert profiles["upgrade"].backup and profiles["vpc"].platforms == ["nxos"]


def test_profile_commands_for_platform() -> None:
    prof = Profile.model_validate({
        "name": "t", "commands": {"*": ["show version"], "iosxe": [
            "show version", {"command": "show boot", "optional": True}]}})
    cmds = prof.commands_for("IOSXE")
    assert [(c.command, c.optional, c.compare) for c in cmds] == [
        ("show version", False, False), ("show boot", True, False)]
    over = Profile.model_validate({"name": "o", "commands": {
        "*": ["show clock"], "nxos": [{"command": "show clock", "compare": True}]}})
    assert over.commands_for("nxos")[0].compare and not over.commands_for("ios")[0].compare
    assert [c.command for c in prof.commands_for("nxos")] == ["show version"]
    assert Profile.model_validate({"name": "x", "commands": ["show clock"]}).all_commands() == [
        "show clock"]


@pytest.mark.parametrize(("body", "match"), [
    ("name: x\nfeatures: [nope]\n", "unknown feature 'nope'"),
    ("name: x\nplatforms: [vrp]\n", "unknown platform 'vrp'"),
    ("name: x\ncommands: {vrp: [show version]}\n", "unknown platform 'vrp' in commands"),
    ("name: x\ncommands: [reload]\n", "not read-only"),
    ("name: x\ncommands: [{command: show x, bogus: 1}]\n", "Extra inputs"),
    ("name: x\ncommands: 3\n", "list or a mapping"),
    ("name: x\ncommands: {iosxe: show x}\n", "must be a list"),
    ("name: x\nunknown_key: 1\n", "Extra inputs"),
    ("- a\n", "must be a YAML mapping"),
    ("name: [\n", "invalid YAML"),
])
def test_invalid_profiles(tmp_path: Path, body: str, match: str) -> None:
    f = tmp_path / "p.yaml"
    f.write_text(body, encoding="utf-8")
    with pytest.raises(ProfileError, match=match):
        load_profile(f)


def test_load_profile_errors(tmp_path: Path) -> None:
    with pytest.raises(ProfileError, match="unknown profile 'nope'"):
        load_profile("nope")
    with pytest.raises(ProfileError, match="not found"):
        load_profile(tmp_path / "missing.yaml")
    assert issubclass(ProfileError, NetfishError)
    assert load_profile("UPGRADE").name == "upgrade"


def test_profile_snapshot_skips_unsupported_and_optional() -> None:
    nxos = LAB_DIR.parent.parent / "tests" / "learn_fixtures" / "nxos"
    nx_out = {"show clock": "1",
              "show version": (nxos / "version.txt").read_text(encoding="utf-8"),
              "show interface brief": (nxos / "interface_brief.txt").read_text(encoding="utf-8"),
              "show ip interface brief vrf all":
                  (nxos / "ip_interface_brief.txt").read_text(encoding="utf-8")}
    prof = Profile.model_validate({
        "name": "t", "features": ["interface", "platform", "pool"],
        "commands": {"*": ["show clock"],
                     "iosxe": [{"command": "show bogus", "optional": True},
                               {"command": "show clock", "compare": True}],
                     "nxos": ["show version"]}})
    snap = take_snapshot(tb(nx_outputs=nx_out), profile=prof)
    r1, nx = snap.captures["R1"], snap.captures["NX1"]
    assert set(r1.features) == {"interface", "platform"} and r1.status is CaptureStatus.SUCCESS
    assert any("show bogus" in s for s in r1.skipped) and "show bogus" not in r1.commands
    assert any("feature pool: not supported on iosxe" in s for s in r1.skipped)
    assert set(nx.features) == {"interface", "platform"} and nx.status is CaptureStatus.SUCCESS
    assert any("feature pool: not supported on nxos" in s for s in nx.skipped)
    assert set(nx.commands) == {"show clock", "show version"}
    assert snap.profile == "t" and snap.evidence_only == ["show bogus", "show version"]
    assert snap.exit_code() == 0


def test_profile_platform_filter_and_by_name() -> None:
    snap = take_snapshot(tb(), profile="vpc", commands=["show clock"])
    rec = snap.captures["R1"]
    assert list(rec.commands) == ["show clock"]
    assert rec.skipped == ["profile vpc: platform 'iosxe' not in nxos"]


def test_evidence_only_commands_are_not_diffed() -> None:
    prof = Profile.model_validate({"name": "t", "commands": ["show clock"]})
    pre = take_snapshot(tb({"show clock": "10:00"}), profile=prof)
    post = take_snapshot(tb({"show clock": "10:05"}), profile=prof)
    report = compare(pre, post)
    assert report.command_diffs == {} and report.issues[0].scope == "snapshot"
    assert pre.commands["R1"]["show clock"] == "10:00"  # still saved as evidence


# --------------------------------------------------------------------------- #
# Backups
# --------------------------------------------------------------------------- #
def test_backup_saved_and_compared(tmp_path: Path) -> None:
    pre = take_snapshot(tb({"show running-config": CONFIG}), features=["interface"],
                        backup=True)
    changed = CONFIG.replace("10:00:00", "11:00:00").replace(
        "255.255.255.255\n", "255.255.255.255\n description new\n")
    post = take_snapshot(tb({"show running-config": changed}), features=["interface"],
                         backup=True)
    assert pre.captures["R1"].backup is not None and pre.captures["R1"].backup.ok
    path = pre.save(tmp_path / "pre")
    assert (path / "R1" / "backup" / "running-config.txt").read_text("utf-8") == CONFIG
    loaded = Snapshot.load(path)
    assert loaded.backups["R1"] == CONFIG
    assert loaded.captures["R1"].backup is not None
    report = compare(loaded, post)
    (change,) = report.config_diffs["R1"].changes  # timestamp line ignored
    assert change.kind == "added" and change.after == " description new"
    assert report.status is ResultStatus.CHANGE
    assert "R1 / running-config: 1 line(s) changed" in str(report)
    assert report.to_dict()["config"]["R1"]["summary"]["added"] == 1
    assert not compare(pre, pre).config_diffs["R1"]


def test_backup_failure_and_missing_side() -> None:
    ok = take_snapshot(tb({"show running-config": CONFIG}), features=["interface"], backup=True)
    failed = take_snapshot(tb(), features=["interface"], backup=True)
    rec = failed.captures["R1"]
    assert rec.backup is not None and rec.backup.status is CaptureStatus.COMMAND_ERROR
    assert "backup" in failed.errors["R1"] and failed.exit_code() == 4
    report = compare(ok, failed)
    assert [(i.scope, i.side) for i in report.issues] == [("backup", "post")]
    none = take_snapshot(tb(), features=["interface"])
    assert [(i.scope, i.side, i.status) for i in compare(ok, none).issues] == [
        ("backup", "post", CaptureStatus.MISSING_DATA)]


def test_backup_unknown_platform_is_skipped_and_unreachable_is_failed() -> None:
    t = load_testbed({"devices": {
        "F5": {"os": "f5", "connections": {"cli": {"protocol": "mock", "settings": {}}}},
        "DOWN": {"os": "iosxe", "connections": {"cli": {"protocol": "mock",
                                                        "settings": {"fail_connect": True}}}}}})
    snap = take_snapshot(t, backup=True)
    assert snap.captures["F5"].backup is None
    assert any("backup" in s for s in snap.captures["F5"].skipped)
    assert snap.captures["DOWN"].backup is not None
    assert snap.captures["DOWN"].backup.status is CaptureStatus.CONNECTION_ERROR
    assert "iosxe" in BACKUP_COMMANDS and "f5" not in BACKUP_COMMANDS


def test_timeouts_reach_backends_that_support_them() -> None:
    from netfish.connectors.mock import MockBackend

    seen: list[tuple[str, dict[str, Any]]] = []
    original = MockBackend.send_command

    def spy(self: MockBackend, command: str, **kw: Any) -> str:
        seen.append((command, kw))
        return original(self, command, **kw)

    MockBackend.timeout_kwarg = "read_timeout"
    MockBackend.send_command = spy  # type: ignore[method-assign]
    try:
        t = tb({"show running-config": CONFIG})
        take_snapshot(t, features=["interface"], commands=["show clock"], backup=True,
                      command_timeout=30, backup_timeout=600)
        assert t["R1"].command_kwargs == {}  # restored afterwards
    finally:
        MockBackend.timeout_kwarg = None
        MockBackend.send_command = original  # type: ignore[method-assign]
    assert dict(seen) == {"show ip interface brief": {"read_timeout": 30},
                          "show clock": {"read_timeout": 30},
                          "show running-config": {"read_timeout": 600}}


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def write_tb(path: Path, outputs: dict[str, str]) -> str:
    import yaml

    path.write_text(yaml.safe_dump({"devices": {"R1": {"os": "iosxe", "connections": {"cli": {
        "protocol": "mock", "settings": {"outputs_dir": R1_DIR, "outputs": outputs}}}}}}),
        encoding="utf-8")
    return str(path)


def test_cli_profile_and_backup_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    pre_tb = write_tb(tmp_path / "pre.yaml", {"show running-config": CONFIG})
    post_tb = write_tb(tmp_path / "post.yaml",
                       {"show running-config": CONFIG + "ntp server 192.0.2.123\n"})
    prof = tmp_path / "chg.yaml"
    prof.write_text("name: chg\nfeatures: [interface]\ncommands: [show clock]\n", "utf-8")
    o = ["-o", str(tmp_path), "--change", "CHG5", "--profile", str(prof)]
    assert main(["pre", "-t", pre_tb, *o, "-b"]) == 0
    out = capsys.readouterr().out
    assert "chg" in out and "yes" in out
    rc = main(["post", "-t", post_tb, *o, "-b", "--compare"])
    assert rc == 1
    out = capsys.readouterr().out
    assert "+ line" in out and "ntp server 192.0.2.123" in out
    manifest = json.loads((tmp_path / "CHG5" / "Post_Checks" / "manifest.json").read_text())
    assert manifest["profile"] == "chg"
    assert main(["pre", "-t", pre_tb, "-o", str(tmp_path), "--profile", "nope"]) == 2


def test_cli_profile_file(tmp_path: Path) -> None:
    f = tmp_path / "mine.yaml"
    f.write_text("name: mine\nfeatures: [platform]\ncommands: [show clock]\n", encoding="utf-8")
    t = write_tb(tmp_path / "tb.yaml", {})
    assert main(["pre", "-t", t, "-o", str(tmp_path), "--profile", str(f)]) == 0
    snap = Snapshot.load(tmp_path / "Pre_Checks")
    assert set(snap.features["R1"]) == {"platform"} and snap.profile == "mine"


def test_cli_listing_commands(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["profiles", "list"]) == 0
    assert "upgrade" in capsys.readouterr().out
    assert main(["profiles", "show", "vpc"]) == 0
    assert "show vpc" in capsys.readouterr().out
    assert main(["profiles", "show", "nope"]) == 2
    assert main(["features", "list"]) == 0
    assert "interface" in capsys.readouterr().out
    assert main(["parsers", "list"]) == 0
    assert "show version" in capsys.readouterr().out

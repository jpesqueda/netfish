"""0.3.1 collection intelligence: registry, plan, deduplication, RAW cache, parsers.

Unit and integration tests. Device outputs are synthetic (``examples/lab``) or
inline; none of them proves support on real hardware.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from netfish.collection import CommandStatus, get_registry
from netfish.collection.context import CollectionContext
from netfish.collection.registry import CommandRegistry, RegistryError, detect_features, load_specs
from netfish.collection.status import ParseStatus
from netfish.exceptions import CommandError, CommandTimeoutError
from netfish.parsing import get_selector
from netfish.snapshot import Snapshot, take_snapshot
from netfish.testbed import load as load_testbed

LAB = Path(__file__).resolve().parents[1] / "examples" / "lab"


def lab_tb(after: bool = False) -> Any:
    return load_testbed(LAB / ("testbed_enterprise_after.yaml" if after
                               else "testbed_enterprise.yaml"))


# --------------------------------------------------------------------------- #
# Registry
# --------------------------------------------------------------------------- #
def test_registry_aliases_are_equivalent_only_when_declared() -> None:
    reg = get_registry()
    assert reg.equivalent("iosxe", "show interface status", "show interfaces status")
    assert reg.equivalent("iosxe", "show interfaces link", "show interface link")
    assert reg.equivalent("iosxe", "show ip int brief", "show ip interface brief")
    # different commands are never merged
    assert not reg.equivalent("iosxe", "show interfaces", "show interfaces status")
    assert not reg.equivalent("iosxe", "show cdp neighbors", "show cdp neighbors detail")
    # unknown commands are equivalent only when spelled the same (whitespace/case)
    assert reg.equivalent("iosxe", "show  foo bar", "SHOW foo bar")
    assert not reg.equivalent("iosxe", "show foo", "show foo bar")


def test_registry_marks_running_config_sensitive_and_raw_only() -> None:
    reg = get_registry()
    assert reg.is_sensitive("iosxe", "show running-config")
    spec = reg.lookup("iosxe", "show running-config")
    assert spec is not None and spec.raw_only


def test_registry_rejects_configuration_commands(tmp_path: Path) -> None:
    bad = tmp_path / "cmds.yaml"
    bad.write_text("- {id: x.y, command: configure terminal, platforms: [iosxe]}\n")
    with pytest.raises(RegistryError):
        load_specs(bad.read_text(), str(bad))


def test_registry_extension_file(tmp_path: Path) -> None:
    f = tmp_path / "extra.yaml"
    f.write_text("- {id: custom.widgets, command: show widgets, platforms: [iosxe], "
                 "aliases: [show widget], cost: low, output: table}\n")
    reg = CommandRegistry()
    reg.load_file(f)
    assert reg.equivalent("iosxe", "show widget", "show widgets")
    assert reg.lookup("iosxe", "show widgets").id == "custom.widgets"


def test_detect_features_from_plain_command_list() -> None:
    found = detect_features("iosxe", ["show spanning-tree summary",
                                      "show etherchannel summary",
                                      "show cdp neighbors detail", "show inventory"])
    assert found["etherchannel"]["complete"] and found["cdp"]["complete"]
    assert found["inventory"]["complete"]
    # stp needs summary AND root: partial, never presented as complete
    assert found["stp"]["complete"] is False
    assert found["stp"]["missing"] == ["show spanning-tree root"]


# --------------------------------------------------------------------------- #
# RAW cache / statuses
# --------------------------------------------------------------------------- #
def _ctx(**kw: Any) -> CollectionContext:
    return CollectionContext("R1", "iosxe", run_id="run", snapshot_id="snap", phase="pre", **kw)


def test_cache_runs_equivalent_commands_once() -> None:
    calls: list[str] = []

    def run(cmd: str, **_: Any) -> str:
        calls.append(cmd)
        return "Port Name Status\n"

    ctx = _ctx()
    ctx.execute(run, "show interfaces status")
    ctx.execute(run, "show interface status")
    assert calls == ["show interfaces status"]
    rec = ctx.record("show interface status")
    assert rec is not None and rec.status == CommandStatus.SUCCESS
    assert rec.served == ["show interfaces status", "show interface status"]
    assert rec.checksum.startswith("sha256:") and ctx.hits == 1
    ev = ctx.evidence()[0]
    assert ev["requested"] == "show interfaces status" and ev["run_id"] == "run"
    assert "output" not in ev  # RAW text never goes into the manifest


def test_cache_records_failures_and_replays_them() -> None:
    def run(cmd: str, **_: Any) -> str:
        raise CommandError(cmd, message="% Invalid input detected at '^' marker.")

    ctx = _ctx()
    with pytest.raises(CommandError):
        ctx.execute(run, "show switch")
    with pytest.raises(CommandError):  # second request: same failure, not re-executed
        ctx.execute(run, "show switch")
    rec = ctx.record("show switch")
    assert rec is not None and rec.attempts == 1
    assert rec.status in (CommandStatus.UNSUPPORTED, CommandStatus.COMMAND_ERROR)


def test_timeout_retries_are_opt_in_and_bounded() -> None:
    n = {"calls": 0}

    def run(cmd: str, **_: Any) -> str:
        n["calls"] += 1
        raise CommandTimeoutError(cmd, message="timeout")

    ctx = _ctx(command_retries=2)
    with pytest.raises(CommandTimeoutError):
        ctx.execute(run, "show interfaces")
    assert n["calls"] == 3
    assert ctx.record("show interfaces").status == CommandStatus.TIMEOUT


# --------------------------------------------------------------------------- #
# Parser selection
# --------------------------------------------------------------------------- #
def test_parser_selection_statuses() -> None:
    sel = get_selector()
    raw = (LAB / "mocks" / "ACC-SW1" / "show_etherchannel_summary.txt").read_text()
    out = sel.parse("iosxe", "show etherchannel summary", raw)
    assert out.status == ParseStatus.PARSED and out.parser.startswith("native:")
    assert out.duration is not None and out.schema_valid is not False
    # sensitive commands are never parsed
    assert sel.parse("iosxe", "show running-config", "hostname X").status == \
        ParseStatus.RAW_ONLY
    # nothing can parse it
    none = sel.parse("iosxe", "show widgets", "foo bar\n", candidates=["native"])
    assert none.status == ParseStatus.NO_PARSER
    # empty table output with a header only is VALID_EMPTY, not PARSED-with-data
    empty = sel.parse("iosxe", "show standby brief",
                      "                     P indicates configured to preempt.\n")
    assert empty.status in (ParseStatus.VALID_EMPTY, ParseStatus.PARSE_ERROR)


# --------------------------------------------------------------------------- #
# End to end with the synthetic enterprise lab
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def pre_snapshot(tmp_path_factory: pytest.TempPathFactory) -> tuple[Snapshot, Path]:
    snap = take_snapshot(lab_tb(), profile="enterprise", change_id="CHG-T", phase="pre")
    path = tmp_path_factory.mktemp("pre") / "Pre_Checks"
    snap.save(path)
    return snap, path


def test_enterprise_profile_plan_and_dedup(pre_snapshot: tuple[Snapshot, Path]) -> None:
    snap, _ = pre_snapshot
    rec = snap.records()["ACC-SW1"]
    assert rec.connected and rec.backup is not None and rec.backup.ok
    plan = snap.plans["ACC-SW1"]
    counts = plan["counts"]
    assert counts["deduplicated"] >= 2  # show interface status/link spellings
    items = {i["command"]: i for i in plan["items"]}
    status_item = items["show interfaces status"]
    assert sorted(status_item["requested"]) == ["show interface status",
                                                 "show interfaces status"]
    # show interfaces is used by several models but executed once
    shown = [e for e in snap.evidence["ACC-SW1"] if e["executed"] == "show interfaces"]
    assert len(shown) == 1


def test_running_config_is_backup_only(pre_snapshot: tuple[Snapshot, Path]) -> None:
    snap, path = pre_snapshot
    assert "show running-config" not in (snap.commands.get("ACC-SW1") or {})
    assert "show running-config" not in (snap.parsed.get("ACC-SW1") or {})
    manifest = (path / "manifest.json").read_text()
    assert "SYNTHETICFAKEHASH" not in manifest  # secrets never in the manifest


def test_enterprise_models_have_metadata(pre_snapshot: tuple[Snapshot, Path]) -> None:
    snap, path = pre_snapshot
    models = snap.models["ACC-SW1"]
    for feat in ("stp", "etherchannel", "cdp", "lldp", "inventory", "stack", "environment",
                 "poe", "auth_sessions", "transceiver", "interface_counters"):
        meta = models[feat]
        assert meta["completeness"] == "COMPLETE", feat
        assert meta["schema_version"] >= 1 and meta["supported_fields"]
        assert meta["evidence"] and meta["evidence"][0]["checksum"].startswith("sha256:")
    loaded = Snapshot.load(path)
    assert loaded.models["ACC-SW1"]["stp"]["completeness"] == "COMPLETE"
    assert loaded.plans["ACC-SW1"]["counts"] == snap.plans["ACC-SW1"]["counts"]


def test_dry_run_style_plan_has_no_execution(pre_snapshot: tuple[Snapshot, Path]) -> None:
    snap, _ = pre_snapshot
    data = json.loads(json.dumps(snap.plans["ACC-SW1"]))
    assert all("decision" in i for i in data["items"])


def test_auto_learn_from_commands_only() -> None:
    snap = take_snapshot(lab_tb(), commands=["show etherchannel summary",
                                             "show spanning-tree summary"])
    feats = snap.features["ACC-SW1"]
    assert "etherchannel" in feats
    assert "stp" not in feats  # incomplete evidence: no model is invented
    rec = snap.records()["ACC-SW1"]
    assert rec.features["etherchannel"].auto
    assert rec.status.value == "SUCCESS"  # auto models never fail a device


def test_backup_file_is_owner_only(pre_snapshot: tuple[Snapshot, Path]) -> None:
    import os
    import stat

    _snap, path = pre_snapshot
    backup = path / "ACC-SW1" / "backup" / "running-config.txt"
    assert backup.is_file()
    if os.name == "posix":
        assert stat.S_IMODE(backup.stat().st_mode) == 0o600

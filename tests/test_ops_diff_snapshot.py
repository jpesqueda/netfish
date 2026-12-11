from __future__ import annotations

import json

import pytest

from netfish import FeatureNotSupportedError, compare, diff, load_testbed, take_snapshot
from netfish.ops import get_feature, list_features
from netfish.snapshot import Snapshot, text_diff

from .conftest import LAB_DIR


def test_learn_interface_iosxe(lab_testbed) -> None:  # type: ignore[no-untyped-def]
    intf = lab_testbed["R1"].connect().learn("interface")
    assert intf.info["GigabitEthernet1"] == {
        "enabled": True, "oper_status": "up", "line_protocol": "up", "ipv4": "10.0.0.1"}
    assert intf.info["GigabitEthernet2"]["enabled"] is False
    assert intf.info["GigabitEthernet2"]["ipv4"] is None
    assert intf.learned_at


def test_learn_interface_and_platform_eos(lab_testbed) -> None:  # type: ignore[no-untyped-def]
    sw = lab_testbed["SW1"].connect()
    assert sw.learn("interface").info["Vlan10"]["enabled"] is False
    plat = sw.learn("platform").info
    assert plat["os"] == "EOS" and plat["version"] == "4.21.1F"


def test_learn_offline_and_roundtrip(tmp_path) -> None:  # type: ignore[no-untyped-def]
    raw = (LAB_DIR / "mocks/R1/show_version.txt").read_text()
    Platform = get_feature("platform")
    plat = Platform(None, os="iosxe").learn(outputs={"show version": raw})
    assert plat.info["model"] == "CSR1000V" and plat.info["memory_kb"] == 2071829
    path = plat.save(tmp_path / "p.json")
    again = Platform.from_dict(json.loads(path.read_text()))
    assert not plat.diff(again)


def test_feature_errors(lab_testbed) -> None:  # type: ignore[no-untyped-def]
    assert {"interface", "platform", "pool"} <= set(list_features())
    with pytest.raises(FeatureNotSupportedError):
        lab_testbed["R1"].learn("nope")
    with pytest.raises(FeatureNotSupportedError, match="f5"):
        lab_testbed["R1"].connect().learn("pool")


def test_diff_rules() -> None:
    before = {"a": 1, "b": {"x": 1, "uptime": "1h"}, "gone": True, "Gi0/0.10": {"ip": "1.1.1.1"}}
    after = {"a": 2, "b": {"x": 1, "uptime": "2h"}, "new": [1], "Gi0/0.10": {"ip": "1.1.1.2"}}
    d = diff(before, after)
    kinds = {(c.kind, c.path_str) for c in d}
    assert kinds == {("modified", "a"), ("modified", "b.uptime"), ("removed", "gone"),
                     ("added", "new"), ("modified", "Gi0/0.10.ip")}
    assert not diff(before, before)
    d2 = diff(before, after, exclude=["uptime", "a", "gone", "new", "Gi0*"])
    assert not d2, str(d2)
    assert "~ a: 1 -> 2" in str(d)
    assert d.to_dict()["summary"] == {"added": 1, "removed": 1, "modified": 3}


def test_text_diff_ignores_patterns() -> None:
    d = text_diff("a\nuptime 1\nb\n", "a\nuptime 2\nc\n", ignore=["uptime*"])
    assert [(c.kind, c.before or c.after) for c in d] == [("removed", "b"), ("added", "c")]


def test_snapshot_compare_end_to_end(tmp_path) -> None:  # type: ignore[no-untyped-def]
    before = take_snapshot(load_testbed(LAB_DIR / "testbed_mock.yaml"),
                           features=["interface", "platform"], commands=["show clock"])
    after = take_snapshot(load_testbed(LAB_DIR / "testbed_mock_after.yaml"),
                          features=["interface", "platform"], commands=["show clock"])
    before.save(tmp_path / "a")
    after.save(tmp_path / "b")
    loaded = Snapshot.load(tmp_path / "a")
    assert loaded.features == before.features
    assert loaded.commands["R1"]["show clock"].startswith("csr1000v-1#")

    report = compare(tmp_path / "a", tmp_path / "b")
    assert report
    r1 = report.diffs["R1"]
    assert {c.path_str for c in r1["interface"]} == {
        "GigabitEthernet3.line_protocol", "Loopback0.enabled", "Loopback0.oper_status",
        "Loopback0.line_protocol"}
    assert not r1["platform"]            # uptime se excluye por defecto
    assert not report.diffs["SW1"]["platform"]
    assert {c.path_str for c in report.diffs["SW1"]["interface"]} == {"Ethernet2.line_protocol"}
    assert not report.command_diffs["R1"]["show clock"]
    assert json.dumps(report.to_dict())
    assert "R1 / interface: 4 change(s)" in str(report)
    # SW1 has no recorded "show clock": 0.1.0 compared "" with "" and said "no changes";
    # 0.2.0 reports it as an issue and the result cannot be PASS.
    assert [(i.device, i.name, i.side, i.status.value) for i in report.issues] == [
        ("SW1", "show clock", "both", "COMMAND_ERROR")]
    assert report.status.value == "PARTIAL" and report.exit_code == 4


def test_snapshot_records_errors() -> None:
    tb = load_testbed(LAB_DIR / "testbed_mock.yaml")
    tb["SW1"].connections["cli"].settings["fail_connect"] = True
    snap = take_snapshot(tb, features=["platform"], commands=["show nada"])
    assert "connect" in snap.errors["SW1"]
    assert "show nada" in snap.errors["R1"]
    assert snap.features["R1"]["platform"]["hostname"] == "csr1000v-1"

"""Support levels, 0.4/0.5 contracts and profile aliases."""

from __future__ import annotations

import json

import pytest

from netfish.cli import main
from netfish.profiles import Profile
from netfish.status import ExitCode
from netfish.support import SupportLevel, support_matrix
from netfish.topology import Endpoint, Link, LinkKind, Node, Topology
from netfish.vendors import adapters, get_adapter


def test_support_matrix_is_evidence_based() -> None:
    m = {s.platform: s for s in support_matrix()}
    assert m["iosxe"].highest is SupportLevel.ASSURANCE
    # identification and a driver mapping are not parsing or learning
    for plat in ("iosxr", "junos", "fortios", "panos", "asa"):
        assert SupportLevel.CONNECT in m[plat].levels
        assert SupportLevel.PARSE not in m[plat].levels
        assert SupportLevel.LEARN not in m[plat].levels
        assert "pattern only" in m[plat].levels[SupportLevel.DISCOVERY]
    assert SupportLevel.LEARN in m["f5"].levels and "pool" in m["f5"].levels[SupportLevel.LEARN]
    assert all(ev for s in m.values() for ev in s.levels.values())


def test_support_cli(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["support"]) == 0
    assert "ASSURANCE" in capsys.readouterr().out
    assert main(["support", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert {d["platform"] for d in data} >= {"iosxe", "nxos", "eos", "f5"}


@pytest.mark.parametrize("cmd", [["topology", "--snapshot", "x"], ["drift"],
                                 ["topology", "compare", "--pre", "a", "--post", "b"]])
def test_planned_commands_say_so(cmd: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    assert main(cmd) == ExitCode.INVALID_INPUT
    assert "planned for netfish 0.4.0" in capsys.readouterr().err


def test_topology_contract_serializes() -> None:
    t = Topology(nodes={"A": Node("A", "iosxe", sources=("cdp",))},
                 links=[Link(Endpoint("A", "Gi1"), Endpoint("B", "Gi2"), LinkKind.PHYSICAL,
                             confirmed=False, inferred_from="CDP on A only",
                             sources=("cdp",))])
    d = t.to_dict()
    assert d["links"][0]["confirmed"] is False and d["links"][0]["inferred_from"]
    assert d["nodes"][0]["sources"] == ["cdp"]


def test_vendor_adapters_mirror_existing_tables() -> None:
    a = get_adapter("iosxe")
    assert a.netmiko_drivers[0] == "cisco_xe" and "show version" in a.discovery_commands
    assert "show switch" in a.capability_commands and "interface" in a.features
    assert a.backup_command == "show running-config"
    assert set(adapters()) >= {"ios", "nxos", "eos", "f5", "junos"}
    with pytest.raises(KeyError):
        get_adapter("nope")


def test_profile_required_features_alias() -> None:
    p = Profile.model_validate({"name": "x", "required_features": ["platform", "interface"],
                                "optional_features": ["bgp"]})
    assert p.features == ["platform", "interface"] and p.optional_features == ["bgp"]

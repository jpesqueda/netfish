"""Features ``routing``, ``bgp``, ``ospf``, ``vlan``, ``arp`` y ``acl``."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from netfish import ParserEngine, compare, load_testbed, take_snapshot
from netfish.genie_compat import genie_available, genie_parse
from netfish.ops import get_feature, list_features
from netfish.ops._normalize import bgp_state, mac, ospf_state

from .conftest import FIXTURES_DIR, LAB_DIR

NEW = ["routing", "bgp", "ospf", "vlan", "arp", "acl"]
NXOS_DIR = Path(__file__).parent / "learn_fixtures" / "nxos"
needs_genie = pytest.mark.skipif(not genie_available(), reason="genie no instalado")


def test_registered() -> None:
    assert set(NEW) <= set(list_features())


def test_normalizers() -> None:
    assert mac("52:54:00:AB:CD:EF") == mac("5254-00ab-cdef") == "5254.00ab.cdef"
    assert mac("Incomplete") is None
    assert ospf_state("FULL/DR") == ("full", "dr")
    assert ospf_state("FULL/  -") == ("full", None)
    assert ospf_state("2WAY/DROTHER") == ("2way", "drother")
    assert bgp_state("3") == ("established", 3)
    assert bgp_state("Estab") == ("established", None)
    assert bgp_state("Idle (Admin)") == ("idle (admin)", None)


def test_learn_iosxe(lab_testbed) -> None:  # type: ignore[no-untyped-def]
    r1 = lab_testbed["R1"].connect()
    routes = r1.learn("routing").info["default"]["routes"]
    assert routes["10.20.0.0/24"] == {
        "protocol": "ospf", "preference": 110, "metric": 3,
        "next_hops": [{"address": "10.0.0.2", "interface": "GigabitEthernet1"},
                      {"address": "10.0.0.3", "interface": "GigabitEthernet1"}]}
    assert routes["2.2.2.2/32"]["next_hops"][0]["address"] == "10.0.0.2"  # máscara heredada
    assert routes["1.1.1.1/32"] == {"protocol": "connected",
                                    "next_hops": [{"interface": "Loopback0"}]}

    bgp = r1.learn("bgp").info
    assert bgp["local_as"] == 65001 and bgp["router_id"] == "1.1.1.1"
    nbrs = bgp["vrf"]["default"]["neighbors"]
    assert nbrs["10.0.0.2"] == {"remote_as": 65002, "state": "established",
                                "prefixes_received": 3, "up_down": "01:45:10"}
    assert nbrs["10.0.0.4"]["state"] == "idle (admin)"

    ospf = r1.learn("ospf").info["default"]["interfaces"]
    assert ospf["GigabitEthernet1"]["neighbors"]["3.3.3.3"]["role"] == "bdr"
    assert "role" not in ospf["GigabitEthernet2"]["neighbors"]["4.4.4.4"]

    vlans = r1.learn("vlan").info
    assert vlans["1"]["interfaces"][-2:] == ["Gi1/0/5", "Gi1/0/6"]  # línea de continuación
    assert vlans["30"] == {"name": "MGMT", "state": "act/lshut", "interfaces": []}

    arp = r1.learn("arp").info
    assert arp["10.0.0.1"]["type"] == "static"
    assert arp["10.0.0.3"] == {"type": "incomplete"}

    acl = r1.learn("acl").info
    assert acl["10"]["type"] == "standard"
    assert acl["MGMT-IN"]["aces"]["10"] == {
        "action": "permit", "entry": "permit tcp 10.0.0.0 0.0.0.255 any eq 22", "matches": 12}


def test_learn_eos(lab_testbed) -> None:  # type: ignore[no-untyped-def]
    sw = lab_testbed["SW1"].connect()
    routes = sw.learn("routing").info["default"]["routes"]
    assert [h["interface"] for h in routes["172.16.0.0/16"]["next_hops"]] == [
        "Ethernet1", "Ethernet2"]
    assert routes["172.16.0.0/16"]["protocol"] == "bgp"
    bgp = sw.learn("bgp").info
    assert bgp["local_as"] == 65010
    assert bgp["vrf"]["default"]["neighbors"]["10.0.0.2"]["prefixes_received"] == 3
    assert bgp["vrf"]["default"]["neighbors"]["10.0.0.5"]["state"] == "active"
    ospf = sw.learn("ospf").info["default"]["interfaces"]
    assert ospf["Ethernet2"]["neighbors"]["3.3.3.3"] == {
        "state": "full", "address": "10.1.0.2", "priority": 0}
    assert sw.learn("vlan").info["20"]["state"] == "suspended"
    arp = sw.learn("arp").info
    assert arp["10.10.10.5"] == {"mac": "5254.0011.2233", "interface": "Vlan10",
                                 "port": "Ethernet3", "type": "dynamic"}
    assert arp["10.0.0.9"]["type"] == "static"
    acl = sw.learn("acl").info
    assert acl["MGMT-STD"]["aces"]["10"]["matches"] == 5
    assert acl["MGMT-IN"]["aces"]["10"]["entry"] == "permit tcp 10.0.0.0/24 any eq ssh"


def test_same_model_across_vendors(lab_testbed) -> None:  # type: ignore[no-untyped-def]
    """IOS-XE y EOS producen las mismas claves por entrada."""
    r1 = lab_testbed["R1"].connect()
    sw = lab_testbed["SW1"].connect()
    a = r1.learn("bgp").info["vrf"]["default"]["neighbors"]["10.0.0.2"]
    b = sw.learn("bgp").info["vrf"]["default"]["neighbors"]["10.0.0.2"]
    assert set(a) == set(b)
    a = r1.learn("routing").info["default"]["routes"]["2.2.2.2/32"]
    b = sw.learn("routing").info["default"]["routes"]["2.2.2.2/32"]
    assert set(a) == set(b)
    assert set(r1.learn("vlan").info["10"]) == set(sw.learn("vlan").info["10"])


def test_snapshot_compare_routing(tmp_path) -> None:  # type: ignore[no-untyped-def]
    before = take_snapshot(load_testbed(LAB_DIR / "testbed_mock.yaml"), features=NEW)
    after = take_snapshot(load_testbed(LAB_DIR / "testbed_mock_after.yaml"), features=NEW)
    assert not before.errors and not after.errors
    before.save(tmp_path / "a")
    after.save(tmp_path / "b")
    report = compare(tmp_path / "a", tmp_path / "b")
    r1 = report.diffs["R1"]
    assert {c.path_str for c in r1["bgp"]} == {
        "vrf.default.neighbors.10.0.0.2.state",
        "vrf.default.neighbors.10.0.0.2.prefixes_received"}  # up_down se ignora
    assert {c.path_str for c in r1["routing"]} == {"default.routes.172.16.0.0/16"}
    assert {c.path_str for c in r1["ospf"]} == {
        "default.interfaces.GigabitEthernet1.neighbors.3.3.3.3"}
    assert {c.path_str for c in r1["acl"]} == {"MGMT-IN.aces.25"}  # contadores se ignoran
    assert not r1["vlan"] and not r1["arp"]
    sw1 = report.diffs["SW1"]
    assert {c.path_str for c in sw1["vlan"]} == {"20.state", "30"}
    assert {c.path_str for c in sw1["arp"]} == {"10.10.10.5.mac", "10.10.10.5.port"}
    assert {c.path_str for c in sw1["bgp"]} == {
        "vrf.default.neighbors.10.0.0.5.state",
        "vrf.default.neighbors.10.0.0.5.prefixes_received"}
    assert not sw1["routing"] and not sw1["ospf"] and not sw1["acl"]


@needs_genie
@pytest.mark.parametrize(
    "command",
    ["show ip route", "show ip bgp summary", "show ip ospf neighbor", "show ip arp"],
)
def test_iosxe_native_matches_genie(command: str) -> None:
    """Los parsers nativos de IOS-XE devuelven un subconjunto exacto de Genie."""
    folder = FIXTURES_DIR / "iosxe" / command.replace(" ", "_") / "golden_01"
    raw = (folder / "input.txt").read_text(encoding="utf-8")
    native = ParserEngine().discover().parse("iosxe", command, raw)
    genie = json.loads(json.dumps(genie_parse("iosxe", command, raw)))

    def check(a: object, b: object, path: str = "") -> None:
        if isinstance(a, dict):
            assert isinstance(b, dict), path
            for k, v in a.items():
                assert k in b, f"{path}.{k} no está en Genie"
                check(v, b[k], f"{path}.{k}")
        else:
            assert a == b, path

    check(native, genie)


@needs_genie
def test_learn_nxos_with_genie() -> None:
    files = {"routing": "route", "bgp": "bgp", "ospf": "ospf", "vlan": "vlan",
             "arp": "arp", "acl": "acl"}
    info = {}
    for feature, name in files.items():
        cls = get_feature(feature)
        cmd = cls.commands_for("nxos")[0]
        raw = (NXOS_DIR / f"{name}.txt").read_text(encoding="utf-8")
        info[feature] = cls(None, os="nxos").learn(outputs={cmd: raw}).info

    routes = info["routing"]
    assert set(routes) == {"default", "MGMT"}
    assert routes["default"]["routes"]["10.0.0.0/24"] == {
        "protocol": "connected", "next_hops": [{"interface": "Ethernet1/1"}]}
    assert len(routes["default"]["routes"]["2.2.2.2/32"]["next_hops"]) == 2
    nbrs = info["bgp"]["vrf"]["default"]["neighbors"]
    assert nbrs["10.0.0.2"]["state"] == "established"
    assert nbrs["10.0.0.2"]["prefixes_received"] == 3
    assert info["bgp"]["local_as"] == 65001
    assert info["ospf"]["default"]["interfaces"]["Ethernet1/1"]["neighbors"]["2.2.2.2"][
        "role"] == "dr"
    assert info["vlan"]["10"]["interfaces"] == ["Ethernet1/10", "Port-channel10"]
    assert info["arp"]["192.168.1.1"]["mac"] == "0050.5600.0001"
    assert info["acl"]["MGMT-IN"]["aces"]["10"]["entry"] == "permit tcp 10.0.0.0/24 any eq 22"


def test_nxos_works_without_genie(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """0.2.0: NX-OS features use native parsers; Genie is optional."""
    import netfish.genie_compat as gc

    monkeypatch.setattr(gc, "genie_available", lambda: False)
    raw = (NXOS_DIR / "bgp.txt").read_text(encoding="utf-8")
    feat = get_feature("bgp")(None, os="nxos").learn(
        outputs={"show bgp vrf all all summary": raw})
    assert feat.info["vrf"]["default"]["neighbors"]["10.0.0.2"]["state"] == "established"
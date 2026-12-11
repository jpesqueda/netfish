"""Phase 3 (0.2.0): native NX-OS parsers, so NX-OS features work without Genie."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from netfish.engine import get_engine
from netfish.exceptions import EmptyOutputError
from netfish.genie_compat import genie_available, genie_parse
from netfish.ops import get_feature
from netfish.parsers.nxos._common import intf_name

FX = Path(__file__).parent / "learn_fixtures" / "nxos"
CASES: dict[str, dict[str, str]] = {
    "acl": {"show access-lists": "acl.txt"},
    "arp": {"show ip arp vrf all": "arp.txt"},
    "bgp": {"show bgp vrf all all summary": "bgp.txt"},
    "ospf": {"show ip ospf neighbors vrf all": "ospf.txt"},
    "vlan": {"show vlan": "vlan.txt"},
    "routing": {"show ip route vrf all": "route.txt"},
    "interface": {"show interface brief": "interface_brief.txt",
                  "show ip interface brief vrf all": "ip_interface_brief.txt"},
    "platform": {"show version": "version.txt"},
}


def outputs(feature: str) -> dict[str, str]:
    return {cmd: (FX / name).read_text(encoding="utf-8") for cmd, name in CASES[feature].items()}


def learn(feature: str) -> dict[str, Any]:
    feat = get_feature(feature)(os="nxos").learn(outputs=outputs(feature))
    assert feat.errors == {}
    return feat.info


def native(command: str, text: str) -> dict[str, Any]:
    return get_engine().parse("nxos", command, text)


def test_every_nxos_feature_command_has_a_native_parser() -> None:
    for feature in CASES:
        for cmd in get_feature(feature).commands["nxos"]:
            assert get_engine().lookup("nxos", cmd)[0].__module__.startswith(
                "netfish.parsers.nxos"), cmd


def test_features_from_native_parsers() -> None:
    assert learn("bgp") == {"router_id": "1.1.1.1", "local_as": 65001, "vrf": {"default": {
        "neighbors": {
            "10.0.0.2": {"remote_as": 65002, "state": "established", "prefixes_received": 3,
                         "up_down": "01:45:10"},
            "10.0.0.3": {"remote_as": 65003, "state": "idle", "up_down": "00:10:00"}}}}}
    assert learn("ospf")["default"]["interfaces"]["Ethernet1/2"]["neighbors"] == {
        "3.3.3.3": {"state": "full", "address": "10.0.0.3", "priority": 1}}
    assert learn("arp")["192.168.1.1"] == {"mac": "0050.5600.0001", "interface": "mgmt0",
                                           "type": "dynamic"}
    assert learn("vlan") == {
        "1": {"name": "default", "state": "active", "interfaces": ["Ethernet1/3", "Ethernet1/4"]},
        "10": {"name": "USERS", "state": "active",
               "interfaces": ["Ethernet1/10", "Port-channel10"]},
        "20": {"name": "VOICE", "state": "suspend", "interfaces": []}}
    assert learn("acl")["copp-system-p-acl-bgp"]["aces"]["10"]["entry"] == \
        "permit tcp any gt 1023 any eq bgp"
    routes = learn("routing")
    assert routes["default"]["routes"]["2.2.2.2/32"] == {
        "protocol": "ospf", "preference": 110, "metric": 41, "next_hops": [
            {"address": "10.0.0.2", "interface": "Ethernet1/1"},
            {"address": "10.0.0.3", "interface": "Ethernet1/2"}]}
    assert routes["default"]["routes"]["10.0.0.0/24"] == {
        "protocol": "connected", "next_hops": [{"interface": "Ethernet1/1"}]}
    assert set(routes) == {"default", "MGMT"}
    intf = learn("interface")
    assert intf["Ethernet1/5"] == {"enabled": False, "oper_status": "down",
                                   "line_protocol": "down", "ipv4": None}
    assert intf["Ethernet1/4"]["enabled"] is True and intf["Ethernet1/4"]["oper_status"] == "down"
    assert intf["loopback0"]["ipv4"] == "1.1.1.1" and intf["mgmt0"]["ipv4"] == "192.168.1.10"
    assert intf["Vlan1"]["enabled"] is False and intf["Vlan10"]["ipv4"] == "10.10.10.1"
    assert len(intf) == 11
    assert learn("platform") == {
        "os": "NX-OS", "version": "9.3(8)", "model": "Nexus9000 C93180YC-EX",
        "serial": "FDO21120U8N", "hostname": "N9K-1", "image": "bootflash:///nxos.9.3.8.bin",
        "uptime": "120 day(s), 3 hour(s), 25 minute(s), 10 second(s)", "memory_kb": 24569968}


@pytest.mark.skipif(not genie_available(), reason="genie not installed")
@pytest.mark.parametrize("feature", ["arp", "bgp", "ospf", "routing"])
def test_native_equals_genie(feature: str) -> None:
    """Same text, same normalized model, with or without Genie."""
    cls = get_feature(feature)
    genie = cls(os="nxos").build({c: genie_parse("nxos", c, t)
                                  for c, t in outputs(feature).items()})
    assert learn(feature) == genie


def test_parser_edge_cases() -> None:
    assert intf_name("Eth1/1") == "Ethernet1/1" and intf_name("po10") == "Port-channel10"
    assert intf_name("Lo0") == "loopback0" and intf_name("weird") == "weird"
    assert intf_name("Foo1") == "Foo1"
    # single-VRF route output without a header, with a VRF-leaked next hop and a tag
    out = native("show ip route", "10.9.0.0/16, ubest/mbest: 1/0\n"
                                  "    *via 10.0.0.2%CUST, [200/0], 1d, bgp-65001, internal, "
                                  "tag 65010\n")
    r = out["vrf"]["default"]["address_family"]["ipv4"]["routes"]["10.9.0.0/16"]
    assert r["tag"] == 65010 and r["process_id"] == "65001"
    assert r["next_hop"]["next_hop_list"]["1"]["next_hop_vrf"] == "CUST"
    # asdot AS numbers stay text; IPv6 unicast family keeps its own key
    bgp = native("show bgp vrf all all summary",
                 "BGP summary information for VRF default, address family IPv6 Unicast\n"
                 "BGP router identifier 1.1.1.1, local AS number 1.100\n"
                 "2001:db8::2     4 1.200      10      10        5    0    0 00:01:00 Active\n")
    af = bgp["vrf"]["default"]["neighbor"]["2001:db8::2"]["address_family"]["ipv6 unicast"]
    assert af["as"] == "1.200" and af["local_as"] == "1.100" and af["state"] == "active"
    # VLAN ports continued on the next line; shut VLAN
    vlan = native("show vlan", "VLAN Name   Status    Ports\n---- ------ --------- -----\n"
                               "30   DATA                             act/lshut Eth1/1, Eth1/2\n"
                               "                                                Eth1/3\n")
    assert vlan["vlans"]["30"]["interfaces"] == ["Ethernet1/1", "Ethernet1/2", "Ethernet1/3"]
    assert vlan["vlans"]["30"]["shutdown"] is True
    # ACL hit counters and remarks
    acl = native("show ip access-lists", "IP access list A\n  5 remark mgmt\n"
                                         "  10 permit udp any any eq snmp [match=1203]\n")
    assert acl["acl"]["A"]["aces"] == {"10": {"action": "permit",
                                              "entry": "permit udp any any eq snmp",
                                              "matches": 1203}}
    # older NX-OS show version
    ver = native("show version", "Cisco Nexus Operating System (NX-OS) Software\n"
                                 "  system:    version 7.0(3)I7(9)\n"
                                 "  system image file is:    bootflash:///nxos.7.0.3.I7.9.bin\n")
    assert ver["version"]["version"] == "7.0(3)I7(9)"
    # an L2-only switch has no L3 interfaces: valid and empty, not a failure
    assert native("show ip interface brief vrf all",
                  'IP Interface Status for VRF "default"(1)\n'
                  "Interface            IP Address      Interface Status\n") == {
        "vrf": {"default": {"interface": {}}}}
    for cmd, text in (("show version", "IOS-XE garbage"), ("show ip arp", "nothing"),
                      ("show vlan", ""), ("show interface brief", "x"),
                      ("show ip ospf neighbors", "x"), ("show bgp vrf all all summary", "x"),
                      ("show ip route", "x"), ("show access-lists", "x")):
        with pytest.raises(EmptyOutputError):
            native(cmd, text)
    assert native("show ip interface brief", "garbage") == {}

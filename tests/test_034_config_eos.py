# ruff: noqa: E501
"""Release regression tests: config backups, secrets, hierarchy and EOS fabrics."""
from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from netfish.assurance.commands import CommandPolicy, CommandRule, compare_commands
from netfish.config_tree import compare_config
from netfish.parsing import get_selector
from netfish.reports.html import render_html
from netfish.reports.model import build_report
from netfish.snapshot import DeviceCapture, ItemCapture, Snapshot, compare
from netfish.status import CaptureStatus
from netfish.topology import layout
from netfish.topology.build import build_topology
from netfish.topology.exporters import export

PRE = """hostname LEAF1
username admin privilege 15 role network-admin secret sha512 FAKE_SECRET_A
interface Ethernet1
 description uplink
 channel-group 10 mode active
!
router bgp 65000
 address-family ipv4
  neighbor 192.0.2.1 activate
 address-family evpn
  neighbor 192.0.2.2 activate
!
ip access-list WEB
 10 permit tcp any any eq 443
 20 deny ip any any
end
"""


def backup(value: str, status: CaptureStatus = CaptureStatus.SUCCESS) -> Snapshot:
    return Snapshot(backups={"LEAF1": value}, captures={
        "LEAF1": DeviceCapture(name="LEAF1", os="eos", backup=ItemCapture(status=status))})


def test_config_backup_detection_and_report():
    post = PRE.replace(" channel-group 10 mode active\n", "")
    pre, after = backup(PRE), backup(post)
    [result] = compare_commands(pre, after).results
    assert result.method == "CONFIG" and result.status.value == "WARNING"
    assert result.config[0]["key"] == "interface Ethernet1"
    assert result.config[0]["removed"] == ["channel-group 10 mode active"]
    comparison = compare(pre, after, verify=False)
    report = build_report(after, pre=pre, comparison=comparison)
    assert "FAKE_SECRET_A" not in json.dumps(report)
    assert "Configuration" in render_html(report)
    assert "channel-group 10 mode active" in render_html(report)
    assert not compare_commands(pre, pre).results[0].changed


def test_config_secret_changes_and_hierarchy():
    post = PRE.replace("FAKE_SECRET_A", "FAKE_SECRET_B")
    [result] = compare_commands(backup(PRE), backup(post)).results
    assert result.status.value == "WARNING"
    assert "FAKE_SECRET" not in json.dumps(result.to_dict())
    assert result.config[0]["removed"] == result.config[0]["added"]
    other = PRE.replace("neighbor 192.0.2.1 activate", "neighbor 192.0.2.2 activate").replace(
        "address-family evpn\n  neighbor 192.0.2.2", "address-family evpn\n  neighbor 192.0.2.1")
    assert any(d.key == "router bgp 65000" for d in compare_config(PRE, other))
    swapped = PRE.replace(" 10 permit tcp any any eq 443\n 20 deny ip any any",
                          " 20 deny ip any any\n 10 permit tcp any any eq 443")
    assert any(d.reordered for d in compare_config(PRE, swapped))
    reordered = PRE.replace(" description uplink\n channel-group 10 mode active",
                            " channel-group 10 mode active\n description uplink")
    assert not compare_config(PRE, reordered)


def test_config_missing_and_policy():
    pre = backup(PRE)
    post = backup(PRE.replace(" channel-group 10 mode active\n", ""))
    rule = CommandRule(command="show running-config", object="interface Ethernet1",
                       field="configuration", when="modified", expected=True,
                       status="CHANGE", reason="approved")
    assert compare_commands(pre, post, policy=CommandPolicy(rules=[rule])).results[0].status.value == "EXPECTED"
    rule.expected, rule.status = False, "FAIL"
    assert compare_commands(pre, post, policy=CommandPolicy(rules=[rule])).results[0].status.value == "FAIL"
    for missing in (backup(""), backup(PRE, CaptureStatus.TIMEOUT)):
        assert compare_commands(pre, missing).results[0].status.value == "UNVERIFIED"


def lldp(local: int, remote: str, remote_port: int) -> str:
    return (f"Interface Ethernet{local} detected 1 LLDP neighbors:\n"
            f'Neighbor 0011.2233.4455/"Ethernet{remote_port}", age 10 seconds\n'
            ' - Chassis ID type: MAC address (4)\n'
            f' - Port ID type: Interface name (5)\n Port ID: "Ethernet{remote_port}"\n'
            f' - System Name: "{remote}"\n'
            ' - System Capabilities: Bridge, Router\n Enabled Capabilities: Bridge, Router\n')


def test_eos_fabric_from_raw_snapshot():
    spines, leaves = ["SPINE1", "SPINE2"], ["LEAF1", "LEAF2", "LEAF3"]
    raws = {name: [] for name in spines + leaves}
    # Exact, reciprocal physical interfaces.
    for i, spine in enumerate(spines, 1):
        for j, leaf in enumerate(leaves, 1):
            raws[spine].append(lldp(j, leaf, i))
            raws[leaf].append(lldp(i, spine, j))
    cmd = "show lldp neighbors detail"
    snap = Snapshot(commands={n: {cmd: "\n".join(r)} for n, r in raws.items()},
                    captures={n: DeviceCapture(name=n, os="eos", commands={cmd: ItemCapture()})
                              for n in raws})
    topo = build_topology(snap)
    assert len(topo.nodes) == 5
    assert len(topo.physical_links()) == 6
    assert all(link.status.value == "CONFIRMED" for link in topo.physical_links())
    assert all(topo.nodes[n].role == "spine" for n in spines)
    assert all(topo.nodes[n].role == "leaf" for n in leaves)
    assert layout.compute(topo, "spine-leaf") == "spine-leaf"
    assert max(topo.nodes[n].position["y"] for n in spines) < min(topo.nodes[n].position["y"] for n in leaves)
    with TemporaryDirectory() as temp:
        export(topo, ["html", "vsdx", "drawio", "json"], Path(temp))
        assert {p.suffix for p in Path(temp).iterdir()} >= {".html", ".vsdx", ".drawio", ".json"}


EOS = {
    "show lldp neighbors detail": lldp(1, "SPINE1", 2),
    "show lldp neighbors": "Port Neighbor Device ID Neighbor Port ID TTL\nEt1 SPINE1 Et2 120",
    "show interfaces status": "Port Name Status Vlan Duplex Speed Type\nEt1 Uplink connected routed full 100G 100GBASE-SR4",
    "show interfaces description": "Interface Status Protocol Description\nEt1 up up Spine1",
    "show interfaces counters errors": "Port FCS Align Symbol Rx Runts Giants Tx\nEt1 0 0 0 0 0 0 0",
    "show mlag": "MLAG Configuration:\ndomain-id : DC\nlocal-interface : Vlan4094\npeer-address : 192.0.2.2\npeer-link : Port-Channel10\nMLAG Status:\nstate : Active\npeer-link status : Up",
    "show mlag interfaces": "mlag desc state local remote status\n10 server active-full Po10 Po10 up/up",
    "show port-channel summary": "Flags: D - Down\nGroup Port-Channel Protocol Ports\n10 Po10(U) LACP(a) Et1(PG+) Et2(PG+)",
    "show vxlan vtep": "VTEP IP Address\n192.0.2.1\nTotal number of remote VTEPs: 1",
    "show vxlan vni": "VNI to VLAN Mapping\nVNI VLAN Source Interface\n10010 10 static Vxlan1",
    "show vrf": "VRF RD Protocols State Interfaces\nMGMT 65000:1 ipv4 up Ma1",
    "show mac address-table": "Mac Address Table\nVlan Mac Address Type Ports Moves Last Move\n10 0011.2233.4455 DYNAMIC Et1 1 00:05:10 ago",
}


def command_snap(command: str, output: str) -> Snapshot:
    p = get_selector().parse("eos", command, output, candidates=["native"])
    assert p.status.has_data, (command, p.to_dict())
    return Snapshot(commands={"LEAF1": {command: output}},
                    captures={"LEAF1": DeviceCapture(name="LEAF1", os="eos",
                                                    commands={command: ItemCapture()})},
                    parsed={"LEAF1": {command: p.data}},
                    parsing={"LEAF1": {command: p.to_dict()}})


def test_eos_native_parsers_and_deltas():
    for cmd, raw in EOS.items():
        snap = command_snap(cmd, raw)
        [r] = compare_commands(snap, snap).results
        assert r.status.value == "PASS", (cmd, r.to_dict())
        assert r.method == "STRUCTURED", cmd
    for cmd, before, after, status in (
        ("show lldp neighbors detail", "age 10", "age 20", "PASS"),
        ("show lldp neighbors", "120", "119", "PASS"),
        ("show interfaces counters errors", "Et1 0", "Et1 4", "WARNING"),
        ("show mlag", "state : Active", "state : Inactive", "WARNING"),
        ("show mlag interfaces", "active-full", "active-partial", "WARNING"),
        ("show mac address-table", "00:05:10", "00:06:10", "PASS"),
    ):
        raw = EOS[cmd]
        [r] = compare_commands(command_snap(cmd, raw),
                               command_snap(cmd, raw.replace(before, after))).results
        assert r.status.value == status, (cmd, r.to_dict())

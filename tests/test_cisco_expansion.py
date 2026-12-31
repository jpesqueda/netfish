# ruff: noqa: E501
"""Regression fixtures for the Catalyst/Nexus native parser expansion."""
from netfish.assurance.commands import compare_commands
from netfish.parsing import get_selector
from netfish.snapshot import DeviceCapture, ItemCapture, Snapshot

NEXUS = {
    "show vpc": "vPC domain id : 1\nPeer status : peer adjacency formed ok\n"
    "vPC Peer-link status\nid Port Status Active vlans\n1 Po10 up 10,20\n"
    "vPC status\nId Port Status Consistency Reason Active vlans\n10 Po20 up success success 10,20",
    "show port-channel summary": "Flags: D - Down\n"
    "Group Port-Channel Type Protocol Member Ports\n10 Po10(SU) Eth LACP Eth1/1(P) Eth1/2(P)",
    "show nve peers": "Interface Peer-IP State LearnType Uptime Router-Mac\n"
    "nve1 192.0.2.1 Up CP 00:03:22 0011.2233.4455",
    "show nve vni": "Interface VNI Multicast-group State Mode Type [BD/VRF]\n"
    "nve1 10010 UnicastBGP Up CP L2 [10]",
    "show fex": "FEX FEX FEX FEX FEX\nNumber Description State Model Serial\n"
    "101 FEX0101  Online N2K-C2248TP-1GE FOC123",
    "show interface status": "Port Name Status Vlan Duplex Speed Type\n"
    "Eth1/1 Uplink connected trunk full 10G 10Gbase-SR",
    "show mac address-table": "Legend:\n* - primary entry\n"
    "VLAN MAC Address Type age Secure NTFY Ports\n* 10 0011.2233.4455 dynamic 0 F F Eth1/1",
}
CATALYST = {
    "show clock": "12:00:03.111 UTC Tue Dec 29 2026",
    "show mac address-table": "Mac Address Table\nVlan Mac Address Type Ports\n"
    "10 0011.2233.4455 DYNAMIC Gi0/1\nTotal Mac Addresses for this criterion: 1",
    "show ip ospf interface brief": "Interface PID Area IP Address/Mask Cost State Nbrs F/C\n"
    "Gi0/1 10 0 192.0.2.1/30 1 P2P 1/1",
    "show spanning-tree inconsistentports": "Name Interface Inconsistency\n"
    "Number of inconsistent ports (segments) in the system : 0",
    "show spanning-tree": "VLAN0010\nSpanning tree enabled protocol rstp\n"
    "Root ID Priority 24586\nAddress 0011.2233.4455\nThis bridge is the root\n"
    "Bridge ID Priority 24586\nAddress 0011.2233.4455\n"
    "Interface Role Sts Cost Prio.Nbr Type\nGi0/1 Desg FWD 4 128.1 P2p",
    "show spanning-tree detail": "VLAN0010 is executing the rstp compatible Spanning Tree protocol\n"
    "Number of topology changes 2 last change occurred 00:05:10 ago\n"
    "Port 1 (GigabitEthernet0/1) of VLAN0010 is designated forwarding\n"
    "Number of transitions to forwarding state: 1\nBPDU: sent 100, received 10",
    "show vrf": "Name Default RD Protocols Interfaces\nMGMT 65000:1 ipv4 Gi0/1",
    "show cdp neighbors": "Device ID Local Intrfce Holdtme Capability Platform Port ID\n"
    "SW2 Gig 0/1 140 R S I C9300 Gig 0/2\nTotal cdp entries displayed : 1",
    "show lldp neighbors": "Device ID Local Intf Hold-time Capability Port ID\n"
    "SW2 Gi0/1 120 B,R Gi0/2\nTotal entries displayed: 1",
    "show ip route summary": "IP routing table name is default (0x0)\n"
    "IP routing table maximum-paths is 4\nRoute Source Networks Subnets Replicates Overhead Memory (bytes)\n"
    "ospf 10 1 2 0 20 100",
    "show redundancy states": "my state = 13 -ACTIVE\npeer state = 8 -STANDBY HOT\n"
    "Operating Redundancy Mode = sso",
    "show module": "Mod Ports Card Type Model Serial No.\n1 48 Ethernet Module  C9400-LC-48U FOC123",
}


def _comparison(platform, command, pre, post):
    def snap(output):
        p = get_selector().parse(platform, command, output, candidates=["native"])
        assert p.status.has_data, (command, p.to_dict())
        return Snapshot(commands={"SW": {command: output}},
                        captures={"SW": DeviceCapture(name="SW", os=platform,
                                                       commands={command: ItemCapture()})},
                        parsed={"SW": {command: p.data}}, parsing={"SW": {command: p.to_dict()}})
    return compare_commands(snap(pre), snap(post)).results[0]


def test_native_cisco_and_nexus():
    for platform, fixtures in (("ios", CATALYST), ("nxos", NEXUS)):
        for cmd, raw in fixtures.items():
            p = get_selector().parse(platform, cmd, raw, candidates=["native"])
            assert p.status.has_data, (cmd, p.to_dict())
            assert p.parser.startswith("native:"), p.to_dict()
            assert _comparison(platform, cmd, raw, raw).status.value == "PASS", cmd


def test_telemetry_and_real_changes():
    for plat, cmd, old, new, state_old, state_new in (
        ("nxos", "show nve peers", "00:03:22", "00:04:22", " Up ", " Down "),
        ("nxos", "show mac address-table", "dynamic 0", "dynamic 5", "Eth1/1", "Eth1/2"),
        ("ios", "show cdp neighbors", "140", "141", "Gig 0/2", "Gig 0/3"),
        ("ios", "show lldp neighbors", "120", "119", "Gi0/2", "Gi0/3"),
        ("ios", "show spanning-tree detail", "sent 100", "sent 110", "forwarding", "blocking"),
        ("ios", "show ip route summary", "20 100", "30 110", "1 2 0", "1 1 0"),
    ):
        raw = (NEXUS if plat == "nxos" else CATALYST)[cmd]
        result = _comparison(plat, cmd, raw, raw.replace(old, new))
        assert result.status.value == "PASS", (cmd, result)
        result = _comparison(plat, cmd, raw, raw.replace(state_old, state_new))
        assert result.status.value in {"CHANGE", "WARNING", "FAIL"}, (cmd, result)


def test_malformed_rows_not_silently_accepted():
    for cmd in ("show nve peers", "show nve vni", "show fex", "show port-channel summary"):
        raw = NEXUS[cmd] + "\nUNRECOGNIZED ROW"
        p = get_selector().parse("nxos", cmd, raw, candidates=["native"])
        assert not p.status.has_data, (cmd, p.to_dict())

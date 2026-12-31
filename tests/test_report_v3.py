# ruff: noqa: E501
"""Regression tests for operational telemetry, labels and enterprise report."""
from __future__ import annotations

import base64
import hashlib

from netfish.rawnorm import normalize_raw_pair
from netfish.reports.enterprise import enterprise_data
from netfish.reports.enterprise_assets import JS, XLSX_JS
from netfish.reports.html import render_html

LACP = "Channel group: 30\nGi0/2 543 518 0 0 0 0 0\nGi0/3 543 519 0 0 0 0 0"
LACP_POST = "Channel group: 30\nGi0/2 547 522 0 0 0 0 0\nGi0/3 547 522 0 0 0 0 0"
ETHER = """Group: 30
Port: Gi0/2
Port state = Up Mstr Assoc In-Bndl
Partner's information:
Gi0/2 SA 32768 5075.9b00.8000 22s 0x0 0x1E 0x201 0x3D
Age of the port in the current state: 0d:04h:06m:56s"""
ETHER_POST = ETHER.replace("22s", "3s").replace("06m:56s", "08m:38s")


def test_normal_lacp_and_errors():
    left, right, telemetry = normalize_raw_pair(LACP, LACP_POST, command="show lacp counters", platform="ios")
    assert left == right and all(t["status"] == "INFO" for t in telemetry)
    for post in [LACP_POST.replace("547 522 0 0 0 0 0", "547 522 0 0 0 0 2"),
                 LACP_POST.replace("547 522", "3 4"), LACP_POST.splitlines()[0]]:
        a, b, _ = normalize_raw_pair(LACP, post, command="show lacp counters", platform="ios")
        assert a != b


def test_etherchannel_age_vs_state():
    a, b, _ = normalize_raw_pair(ETHER, ETHER_POST, command="show etherchannel detail", platform="ios")
    assert a == b
    for post in [ETHER_POST.replace("Up Mstr", "Down Mstr"),
                 ETHER_POST.replace("04h:08m", "00h:00m")]:
        a, b, _ = normalize_raw_pair(ETHER, post, command="show etherchannel detail", platform="ios")
        assert a != b


def test_enterprise_report_5000_commands():
    results = [{"device": f"SW{i:03}", "command": f"show {j}", "status": "PASS",
                "pre_raw": "<script>alert(1)</script>", "post_raw": "OK"}
               for i in range(100) for j in range(50)]
    report = {"snapshots": {"pre": {"label": "PRE"}, "post": {"label": "POST"}},
              "status": "PASS", "comparison": {}, "command_comparison": {"results": results}}
    assert len(enterprise_data(report)["results"]) == 5000
    html = render_html(report)
    assert html.count("<script>") == 1
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    digest = base64.b64encode(hashlib.sha256((XLSX_JS + "\n" + JS).encode()).digest()).decode()
    assert "sha256-" + digest in html
    assert "Command Matrix" in html and "Export Excel (.xlsx)" in html
    assert "Findings only" in html and "PRE / GOLDEN" in html


def test_command_assurance_and_legacy_agree():
    from netfish.snapshot import DeviceCapture, ItemCapture, Snapshot, compare
    cmd = "show lacp counters"
    def snap(raw):
        return Snapshot(commands={"SW1": {cmd: raw}},
                        captures={"SW1": DeviceCapture(name="SW1", os="ios", commands={cmd: ItemCapture()})})
    pre, post = snap(LACP), snap(LACP_POST)
    result = compare(pre, post, verify=False)
    assert not result.command_diffs["SW1"][cmd]
    assert result.command_assurance.results[0].status.value == "PASS"
    assert result.command_assurance.results[0].telemetry
    assert post.commands["SW1"][cmd] == LACP_POST
    bad = compare(pre, snap(LACP_POST.replace("547 522 0 0 0 0 0", "547 522 0 0 0 0 3")), verify=False)
    assert bad.command_diffs["SW1"][cmd]
    assert bad.command_assurance.results[0].status.value == "CHANGE"


def test_skipped_plan_does_not_override_captured_cdp():
    from netfish.assurance.commands import compare_commands
    from netfish.parsing import get_selector
    from netfish.snapshot import DeviceCapture, ItemCapture, Snapshot

    cmd = "show cdp neighbors detail"
    raw = ("Device ID: Switch3.lab.local\n"
           "Platform: Cisco, Capabilities: Router Switch IGMP\n"
           "Interface: GigabitEthernet0/3, Port ID (outgoing port): GigabitEthernet2/1\n"
           "Holdtime : 134 sec\n"
           "Native VLAN: 999\n")

    def snap(output):
        parsed = get_selector().parse("ios", cmd, output)
        assert parsed.status.has_data
        return Snapshot(
            commands={"SW10": {cmd: output}},
            captures={"SW10": DeviceCapture(name="SW10", os="ios",
                                            commands={cmd: ItemCapture()})},
            plans={"SW10": {"items": [{"command": cmd, "status": "SKIPPED"}]}},
            parsing={"SW10": {cmd: parsed.to_dict()}},
            parsed={"SW10": {cmd: parsed.data}})

    pre = snap(raw)
    post = snap(raw.replace("134 sec", "140 sec"))
    [result] = compare_commands(pre, post).results
    assert result.execution == {"pre": "SUCCESS", "post": "SUCCESS"}
    assert result.method == "STRUCTURED"
    assert result.status.value == "PASS"
    assert result.validation_status == "VERIFIED"
    assert any("collection plan SKIPPED" in w for w in result.warnings)
    assert pre.plans["SW10"]["items"][0]["status"] == "SKIPPED"

    [changed] = compare_commands(pre, snap(raw.replace("999", "100"))).results
    assert changed.status.value == "CHANGE"


def test_skipped_plan_raw_and_missing_evidence():
    from netfish.assurance.commands import compare_commands
    from netfish.snapshot import DeviceCapture, ItemCapture, Snapshot
    from netfish.status import CaptureStatus

    cmd = "show lacp counters"

    def snap(raw, status=CaptureStatus.SUCCESS, plan_status="SKIPPED"):
        return Snapshot(
            commands={"SW1": {cmd: raw}} if raw is not None else {},
            captures={"SW1": DeviceCapture(name="SW1", os="ios",
                                           commands={cmd: ItemCapture(status=status)})},
            plans={"SW1": {"items": [{"command": cmd, "status": plan_status}]}})

    [ok] = compare_commands(snap(LACP), snap(LACP_POST)).results
    assert ok.status.value == "PASS"
    assert ok.method == "RAW"
    for failed in (snap(None), snap(None, CaptureStatus.TIMEOUT, "SUCCESS"),
                   snap(LACP_POST, CaptureStatus.TIMEOUT, "SUCCESS")):
        [missing] = compare_commands(snap(LACP), failed).results
        assert missing.status.value == "UNVERIFIED"
        assert missing.method == "NONE"
    [unsupported] = compare_commands(
        snap(None, CaptureStatus.COMMAND_NOT_SUPPORTED),
        snap(None, CaptureStatus.COMMAND_NOT_SUPPORTED)).results
    assert unsupported.status.value == "NOT_APPLICABLE"


def _comparison(command, before, after, *, parsed=True):
    from netfish.parsing import get_selector
    from netfish.snapshot import DeviceCapture, ItemCapture, Snapshot, compare

    def snap(output):
        p = get_selector().parse("ios", command, output) if parsed else None
        return Snapshot(
            commands={"SW1": {command: output}},
            captures={"SW1": DeviceCapture(name="SW1", os="ios",
                                           commands={command: ItemCapture()})},
            parsing={"SW1": {command: p.to_dict()}} if p else {},
            parsed={"SW1": {command: p.data}} if p else {})
    pre, post = snap(before), snap(after)
    pair = compare(pre, post, verify=False)
    assert pre.commands["SW1"][command] == before
    assert post.commands["SW1"][command] == after
    return pair, pair.command_assurance.results[0]


def test_interface_gauges_and_error_counters():
    pre = """Port-channel40 is up, line protocol is up
  MTU 1500 bytes
  5 minute input rate 500 bits/sec, 4 packets/sec
  5 minute output rate 700 bits/sec, 3 packets/sec
  20 packets input, 1000 bytes, 0 no buffer
  0 input errors, 0 CRC, 0 frame, 0 overrun, 0 ignored"""
    post = pre.replace("500 bits/sec, 4", "400 bits/sec, 3").replace("700 bits/sec, 3", "800 bits/sec, 5")
    pair, c = _comparison("show interfaces", pre, post)
    assert c.status.value == "PASS" and c.method == "STRUCTURED"
    assert not pair.command_diffs["SW1"]["show interfaces"]
    assert c.counts["dynamic"] == 4
    assert not c.changed and any(f.field == "rates.in_pps" and f.significance == "dynamic"
                                 for obj in c.objects for f in obj.fields)
    _, error = _comparison("show interfaces", pre, post.replace("0 CRC", "15 CRC"))
    assert error.status.value == "WARNING"
    _, down = _comparison("show interfaces", pre, post.replace("is up, line protocol is up", "is down, line protocol is down"))
    assert down.status.value == "WARNING"
    _, reset = _comparison("show interfaces", pre, post.replace("20 packets input", "2 packets input"))
    assert reset.status.value == "WARNING"


def test_route_update_timer_and_next_hop():
    pre = """Gateway of last resort is not set

O        10.10.10.0/24 [110/2] via 10.0.0.5, 03:49:10, Port-channel14
                     [110/2] via 10.0.0.9, 03:49:10, Port-channel13"""
    post = pre.replace("03:49:10", "03:50:52")
    pair, c = _comparison("show ip route", pre, post)
    assert c.method == "STRUCTURED" and c.status.value == "PASS", c.to_dict()
    assert not pair.command_diffs["SW1"]["show ip route"]
    assert c.counts["dynamic"] == 2
    for change in (post.replace("10.0.0.5", "10.0.0.6"),
                   post.replace("[110/2]", "[110/3]"),
                   post.rsplit("\n", 1)[0]):
        _, bad = _comparison("show ip route", pre, change)
        assert bad.status.value != "PASS"


OSPF = """OSPF Router with ID (10.255.0.1) (Process ID 10)

                Router Link States (Area 0)

Link ID         ADV Router      Age         Seq#       Checksum Link count
10.255.0.1      10.255.0.1      1710        0x8000000F 0x00257B 8
10.255.0.2      10.255.0.2      1795        0x8000000D 0x00B1C5 8

                Net Link States (Area 0)

Link ID         ADV Router      Age         Seq#       Checksum
172.16.0.1      10.255.0.1      793         0x80000007 0x005606
"""


def test_ospf_summary_stable_keys_and_changes():
    from netfish.parsing.ospf_summary import parse_ospf_summary

    post = OSPF.replace("1710", "1812").replace("1795", "1897").replace("793", "895")
    pair, c = _comparison("show ip ospf database", OSPF, post, parsed=False)
    assert c.status.value == "PASS" and c.schema == "ospf.database.summary.v1"
    assert c.counts["dynamic"] == 3 and c.counts["added"] == c.counts["removed"] == 0
    assert not pair.command_diffs["SW1"]["show ip ospf database"]
    assert len(parse_ospf_summary(OSPF)) == 3
    for altered in (post.replace("0x00257B", "0x00257C"),
                    post.replace("0x8000000F", "0x80000010"),
                    post.replace("0x00257B 8", "0x00257B 9"),
                    post.replace("1812", "3600"),
                    post.replace("172.16.0.1", "172.16.0.2"),
                    post.rsplit("\n", 2)[0]):
        _, bad = _comparison("show ip ospf database", OSPF, altered, parsed=False)
        assert bad.status.value == "CHANGE", bad.to_dict()
    _, unknown = _comparison("show ip ospf database", OSPF, post + "Unknown LSA field\n", parsed=False)
    assert unknown.method == "RAW" and unknown.validation_status == "UNVERIFIED"
    # Row order within the same LSA section is not a change.
    seq = post.splitlines()
    seq[5], seq[6] = seq[6], seq[5]
    _, reordered = _comparison("show ip ospf database", OSPF, "\n".join(seq), parsed=False)
    assert reordered.status.value == "PASS"


def test_ip_protocols_last_update_is_telemetry():
    pre = """Routing Protocol is "ospf 10"
  Routing Information Sources:
    Gateway         Distance      Last Update
    10.255.0.254         110      03:48:16
    10.255.0.4           110      03:49:10
  Distance: (default is 110)"""
    post = pre.replace("03:48:16", "03:49:58").replace("03:49:10", "03:50:52")
    pair, c = _comparison("show ip protocols", pre, post, parsed=False)
    assert c.status.value == "PASS" and c.method == "RAW"
    assert len(c.telemetry) == 2
    assert not pair.command_diffs["SW1"]["show ip protocols"]
    for change in (post.replace("254         110", "254         120"),
                   post.replace("10.255.0.4", "10.255.0.5"),
                   post.replace("default is 110", "default is 90")):
        _, bad = _comparison("show ip protocols", pre, change, parsed=False)
        assert bad.status.value == "CHANGE"


def test_etherchannel_last_bundle_and_partner_spacing():
    pre = ETHER + "\nPort-channel: Po30 (Primary Aggregator)\nTime since last port bundled: 0d:04h:06m:56s Gi0/3"
    post = ETHER_POST.replace(" 3s ", "  3s ") + "\nPort-channel: Po30 (Primary Aggregator)\nTime since last port bundled: 0d:04h:08m:37s Gi0/3"
    pair, c = _comparison("show etherchannel detail", pre, post, parsed=False)
    assert c.status.value == "PASS" and not pair.command_diffs["SW1"]["show etherchannel detail"]
    assert any(t["field"] == "time since last port bundled" for t in c.telemetry)
    for change in (post.replace("08m:37s", "00m:01s"),
                   post.replace("08m:37s Gi0/3", "08m:37s Gi0/2"),
                   post.replace("0x201", "0x202")):
        _, bad = _comparison("show etherchannel detail", pre, change, parsed=False)
        assert bad.status.value == "CHANGE"



def test_native_operational_parsers_and_diffs():
    from netfish.assurance.commands import compare_commands
    from netfish.parsing import get_selector
    from netfish.snapshot import DeviceCapture, ItemCapture, Snapshot

    ether = ETHER + """
Port-channel: Po30 (Primary Aggregator)
Age of the Port-channel = 0d:04h:08m:00s
Ports in the Port-channel:
Index Load Port EC state No of bits
0 00 Gi0/2 Active 0
Time since last port bundled: 0d:04h:06m:56s Gi0/2
Time since last port Un-bundled: 0d:04h:06m:58s Gi0/2
"""
    cmd = "show etherchannel detail"

    def snap(command, raw):
        parsed = get_selector().parse("ios", command, raw)
        assert parsed.status.has_data, parsed.to_dict()
        return Snapshot(commands={"SW": {command: raw}},
                        captures={"SW": DeviceCapture(name="SW", os="ios",
                                                       commands={command: ItemCapture()})},
                        parsing={"SW": {command: parsed.to_dict()}},
                        parsed={"SW": {command: parsed.data}})

    def compare(command, before, after):
        [result] = compare_commands(snap(command, before), snap(command, after)).results
        assert result.method == "STRUCTURED"
        return result.status.value

    normal = ether.replace("22s", "3s").replace("04h:06m", "04h:08m")
    assert compare(cmd, ether, normal) == "PASS"
    a, b, t = normalize_raw_pair(ether, normal, command=cmd, platform="ios")
    assert a == b and any("un-bundled" in row["field"] for row in t)
    reset = normal.replace("Un-bundled: 0d:04h:08m:58s", "Un-bundled: 0d:00h:00m:03s")
    assert compare(cmd, ether, reset) == "WARNING"
    assert compare(cmd, ether, normal.replace("Gi0/2 Active", "Gi0/2 Down")) == "WARNING"
    assert compare(cmd, ether, normal.replace("5075.9b00.8000", "5075.9b00.9000")) == "CHANGE"
    assert compare(cmd, ether, normal.replace("Un-bundled: 0d:04h:08m:58s Gi0/2",
                                              "Un-bundled: 0d:04h:08m:58s Gi0/3")) == "CHANGE"
    assert compare("show lacp counters", LACP, LACP_POST) == "PASS"
    assert compare("show lacp counters", LACP,
                   LACP_POST.replace("547 522 0 0 0 0 0", "547 522 0 0 0 0 2")) == "WARNING"
    assert compare("show lacp counters", LACP, LACP_POST.replace("547 522", "3 4")) == "WARNING"
    protocols = ('*** IP Routing is NSF aware ***\nRouting Protocol is "ospf 10"\n'
                 '  Routing Information Sources:\n    Gateway Distance Last Update\n'
                 '    10.0.0.1 110 00:10:00\n  Distance: (default is 110)')
    assert compare("show ip protocols", protocols,
                   protocols.replace("00:10:00", "00:12:00")) == "PASS"
    assert compare("show ip protocols", protocols,
                   protocols.replace("110 00:10:00", "120 00:12:00")) == "CHANGE"
    blocked = ("Name Blocked Interfaces List\n-----------------\n"
               "VLAN0010 Gi0/1, Po30\nNumber of blocked ports (segments) in the system : 2")
    empty = blocked.replace("VLAN0010 Gi0/1, Po30\n", "").replace(" : 2", " : 0")
    assert compare("show spanning-tree blockedports", blocked, empty) == "CHANGE"
    assert compare("show spanning-tree blockedports", empty, empty) == "PASS"
    bad = get_selector().parse("ios", "show spanning-tree blockedports",
                               blocked.replace(" : 2", " : 3"), candidates=["native"])
    assert not bad.status.has_data

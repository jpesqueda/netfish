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

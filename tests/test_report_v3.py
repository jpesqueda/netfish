# ruff: noqa: E501
"""Regression tests for operational telemetry, labels and enterprise report."""
from __future__ import annotations

import hashlib
import base64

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
    from netfish.snapshot import Snapshot, DeviceCapture, ItemCapture, compare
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

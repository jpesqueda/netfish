"""Phase 5 (0.2.0): JSON / HTML / Excel / JUnit reports."""

from __future__ import annotations

import base64
import builtins
import dataclasses
import hashlib
import json
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import pytest

from netfish.cli import main
from netfish.exceptions import NetfishError
from netfish.reports import build_report, write_reports
from netfish.reports.excel import safe_cell
from netfish.reports.html import render_legacy_html as render_html
from netfish.reports.junit import render_junit
from netfish.snapshot import DeviceCapture, ItemCapture, Snapshot
from netfish.status import CaptureStatus
from netfish.validation import load_expected, validate

from .conftest import LAB_DIR

MOCK_TB = str(LAB_DIR / "testbed_mock.yaml")
MOCK_TB_AFTER = str(LAB_DIR / "testbed_mock_after.yaml")
EVIL = "<script>alert(1)</script>"


def snap(intf: dict[str, Any], *, config: str | None = None,
         down: bool = False) -> Snapshot:
    rec = DeviceCapture(name="R1", os="iosxe", features={"interface": ItemCapture()})
    s = Snapshot(features={"R1": {"interface": intf}}, captures={"R1": rec}, change_id="CHG1")
    if config is not None:
        s.backups["R1"] = config
        rec.backup = ItemCapture()
    if down:
        s.captures["R2"] = DeviceCapture(name="R2", os="nxos", error="refused",
                                         connect_status=CaptureStatus.CONNECTION_ERROR)
    return s


PRE = snap({"Gi1": {"oper_status": "up", "description": "uplink"}},
           config="hostname R1\nenable secret 9 $9$oldhash\n")
POST = snap({"Gi1": {"oper_status": "down", "description": EVIL},
             "=HYPERLINK(\"http://x\")": {"oper_status": "up"}},
            config="hostname R1\nenable secret 9 $9$newhash\nusername a password 0 Cl3ar!\n")


def test_build_report_statuses() -> None:
    same = build_report(dataclasses.replace(PRE, snapshot_id="copy"), pre=PRE)
    assert same["status"] == "PASS" and same["exit_code"] == 0
    rep = build_report(POST, pre=PRE)
    assert rep["status"] == "WARNING" and rep["exit_code"] == 1
    assert rep["change_id"] == "CHG1" and rep["title"] == "Change CHG1"
    kinds = {(c["scope"], c["path"]) for c in rep["comparison"]["changes"]}
    assert ("feature", "Gi1.oper_status") in kinds and ("config", "line 2") in kinds
    post_only = build_report(POST)
    assert post_only["comparison"] is None and post_only["status"] == "PASS"
    assert build_report(snap({}), title="T")["title"] == "T"


def test_validation_drives_the_status_but_never_hides_collection_failures() -> None:
    _, exps = load_expected({"expected_changes": {"R1": {"interface": {
        "Gi1": {"oper_status": {"before": "up", "after": "down"}}}}}})
    pre = snap({"Gi1": {"oper_status": "up"}})
    post = snap({"Gi1": {"oper_status": "down"}})
    val = validate(post, pre=pre, expected=exps).to_dict()
    rep = build_report(post, pre=pre, validation=val)
    assert rep["status"] == "EXPECTED" and rep["exit_code"] == 0
    assert rep["comparison"]["status"] == "CHANGE"  # raw comparison still shown
    broken = snap({"Gi1": {"oper_status": "down"}}, down=True)
    rep = build_report(broken, pre=pre, validation=val)
    assert rep["status"] == "ERROR" and rep["exit_code"] == 3
    r2 = next(d for d in rep["devices"] if d["device"] == "R2")
    assert r2["post_status"] == "CONNECTION_ERROR" and r2["pre_status"] == "NOT COLLECTED"


def test_secrets_are_masked_in_every_format(tmp_path: Path) -> None:
    rep = build_report(POST, pre=PRE)
    files = write_reports(rep, tmp_path, ["json", "html", "junit", "xlsx"], stem="r")
    assert [f.name for f in files] == ["r.json", "r.html", "r.junit.xml", "r.xlsx"]
    import zipfile
    blobs = [f.read_bytes() for f in files[:3]]
    with zipfile.ZipFile(files[3]) as z:
        blobs += [z.read(n) for n in z.namelist()]
    for blob in blobs:
        assert b"newhash" not in blob and b"oldhash" not in blob and b"Cl3ar!" not in blob


def test_html_is_self_contained_and_escaped() -> None:
    html = render_html(build_report(POST, pre=PRE))
    assert html.startswith("<!DOCTYPE html>")
    # only the report's own script, allowed by hash; device data is always escaped
    assert html.count("<script") == 1 and "<script>alert(1)" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "Content-Security-Policy" in html and "default-src 'none'" in html
    from netfish.reports.html import _JS, SCRIPT_HASH

    digest = base64.b64encode(hashlib.sha256(_JS.encode()).digest()).decode()
    assert f"sha256-{digest}" == SCRIPT_HASH and f"script-src '{SCRIPT_HASH}'" in html
    assert "unsafe-eval" not in html and "eval(" not in _JS and " on" + "click=" not in html
    assert " src=" not in html and " href=" not in html and "@import" not in html
    assert "none</td>" in html  # empty "Not compared" table


def test_junit() -> None:
    _, exps = load_expected({"expected_changes": {"R1": {"interface": {
        "Gi1": {"oper_status": {"after": "down"}}, "Gi9": {"mtu": {"after": 1}}}}}})
    pre = snap({"Gi1": {"oper_status": "up"}})
    post = snap({"Gi1": {"oper_status": "down", "description": "bad\x01char"}}, down=True)
    val = validate(post, pre=pre, expected=exps).to_dict()
    root = ET.fromstring(render_junit(build_report(post, pre=pre, validation=val)))
    assert root.get("tests") == str(sum(int(s.get("tests", 0)) for s in root))
    suites = {s.get("name"): s for s in root}
    # Gi9 expected change did not happen + unexpected description change
    assert suites["R1"].get("failures") == "2"
    assert suites["R2"].find("testcase/error") is not None
    # comparison-only report: changes are failures, missing items are errors
    root = ET.fromstring(render_junit(build_report(post, pre=pre)))
    r1 = {s.get("name"): s for s in root}["R1"]
    assert r1.get("failures") == "1" and "bad?char" in ET.tostring(r1, "unicode")
    # R2: missing from PRE, and unreachable in POST
    assert {s.get("name"): s for s in root}["R2"].get("errors") == "2"


@pytest.mark.parametrize(("value", "expected"), [
    ("=1+1", "'=1+1"), ("+cmd", "'+cmd"), ("-2", "'-2"), ("@SUM(A1)", "'@SUM(A1)"),
    ("\tx", "'\tx"), ("ok", "ok"), (5, 5), (None, None), (True, True), ("a\x07b", "a?b"),
])
def test_safe_cell(value: Any, expected: Any) -> None:
    assert safe_cell(value) == expected


def test_excel_has_no_formulas(tmp_path: Path) -> None:
    import openpyxl

    _, exps = load_expected({"expected_changes": {"R1": {"interface": {
        "Gi1": {"oper_status": {"after": "down"}}}}}})
    val = validate(POST, pre=PRE, expected=exps).to_dict()
    [path] = write_reports(build_report(POST, pre=PRE, validation=val), tmp_path, ["xlsx"])
    wb = openpyxl.load_workbook(path)
    assert wb.sheetnames[:5] == ["Summary", "Devices", "Validation", "Changes", "Not compared"]
    assert "Assurance" in wb.sheetnames
    cells = [c for ws in wb for row in ws.iter_rows() for c in row]
    assert all(c.data_type != "f" for c in cells)
    assert any(c.value == "'=HYPERLINK(\"http://x\")" for c in cells)


def test_write_reports_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rep = build_report(PRE)
    with pytest.raises(NetfishError, match="unknown report format"):
        write_reports(rep, tmp_path, ["pdf"])
    real = builtins.__import__

    def no_openpyxl(name: str, *a: Any, **kw: Any) -> Any:
        if name == "openpyxl":
            raise ImportError(name)
        return real(name, *a, **kw)

    monkeypatch.setattr(builtins, "__import__", no_openpyxl)
    with pytest.raises(NetfishError, match=r"netfish\[excel\]"):
        write_reports(rep, tmp_path / "x", ["html", "xlsx"])
    assert not (tmp_path / "x").exists()  # nothing half-written
    assert main(["report", "-s", str(tmp_path), "-F", "xlsx"]) == 2


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def test_cli_report(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rules = tmp_path / "rules.yaml"
    rules.write_text("rules: [{name: v, feature: platform, field: version, operator: exists}]",
                     encoding="utf-8")
    base = ["-o", str(tmp_path), "--change", "CHG1", "-f", "interface", "platform"]
    assert main(["pre", "-t", MOCK_TB, *base]) == 0
    assert main(["post", "-t", MOCK_TB_AFTER, *base, "-r", str(rules),
                 "--report", "html,junit"]) == 1
    out = capsys.readouterr().out
    reports = tmp_path / "CHG1" / "Reports"
    assert "Report status: CHANGE" in out
    assert len(list(reports.glob("*.html"))) == 1 and len(list(reports.glob("*.junit.xml"))) == 1

    assert main(["report", "--change", "CHG1", "-o", str(tmp_path), "-F", "json",
                 "--dest", str(tmp_path / "r")]) == 1
    [js] = (tmp_path / "r").glob("*.json")
    data = json.loads(js.read_text("utf-8"))
    assert data["validation"]["status"] == "CHANGE"

    # a new POST without validation: the old validation is not attached to it
    assert main(["post", "-t", MOCK_TB_AFTER, *base, "--overwrite"]) == 0
    capsys.readouterr()
    assert main(["report", "--change", "CHG1", "-o", str(tmp_path), "-F", "json",
                 "--dest", str(tmp_path / "r2")]) == 1
    assert "no validation of this POST" in capsys.readouterr().out
    [js] = (tmp_path / "r2").glob("*.json")
    assert json.loads(js.read_text("utf-8"))["validation"] is None
    [old] = (tmp_path / "CHG1" / "Validations").glob("*.json")
    act = tmp_path / "CHG1"
    assert main(["report", "-s", str(act / "Post_Checks"), "--validation", str(old),
                 "--dest", str(tmp_path / "r3")]) == 2
    assert "another POST snapshot" in capsys.readouterr().err

    # POST only, explicit snapshot, default destination is the current directory
    assert main(["report", "-s", str(act / "Post_Checks"), "--pre", str(act / "Pre_Checks"),
                 "--dest", str(tmp_path / "r4"), "-F", "html", "--title", "My change"]) == 1
    [html] = (tmp_path / "r4").glob("*.html")
    assert "<title>My change</title>" in html.read_text("utf-8")


def test_cli_report_errors(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["report"]) == 2
    assert main(["report", "-s", str(tmp_path), "-F", "pdf"]) == 2
    assert "invalid report format" in capsys.readouterr().err
    assert main(["report", "-s", str(tmp_path), "-F", ","]) == 2
    bad = tmp_path / "bad.json"
    bad.write_text("[]", encoding="utf-8")
    base = ["-o", str(tmp_path), "--change", "C", "-f", "platform"]
    assert main(["pre", "-t", MOCK_TB, *base]) == 0
    act = tmp_path / "C" / "Pre_Checks"
    assert main(["report", "-s", str(act), "--validation", str(bad)]) == 2
    bad.write_text("{", encoding="utf-8")
    assert main(["report", "-s", str(act), "--validation", str(bad)]) == 2
    assert main(["post", "-t", MOCK_TB, *base, "--report", "doc"]) == 2


def test_report_tree_and_diff_views() -> None:
    pre = dataclasses.replace(PRE, commands={"R1": {"show clock": "10:00\nline same\n"}})
    post = dataclasses.replace(POST, commands={"R1": {"show clock": "10:05\nline same\n"}})
    pre.captures["R1"].commands["show clock"] = ItemCapture()
    post.captures["R1"].commands["show clock"] = ItemCapture()
    rep = build_report(post, pre=pre)
    [dev] = rep["tree"]
    assert dev["device"] == "R1" and dev["status"] in ("CHANGE", "FAIL")
    [feat] = dev["features"]
    assert feat["name"] == "interface" and feat["status"] == "CHANGE"
    assert {o["name"] for o in feat["objects"]} >= {"Gi1"}
    [cmd] = dev["commands"]
    assert cmd["side_by_side"] == [["replace", "10:00", "10:05"],
                                   ["equal", "line same", "line same"]]
    assert "-10:00" in cmd["unified"] and "+10:05" in cmd["unified"]
    assert dev["config"]["status"] == "CHANGE"
    # counts by kind are kept apart
    assert rep["summary"]["devices"]["total"] == 1
    assert rep["summary"]["changes"]["total"] == len(rep["comparison"]["changes"])
    html = render_html(rep)
    assert 'class="dev"' in html and "RAW Commands" in html and "PRE SNAPSHOT" in html
    assert 'id="nf-search"' in html and 'id="nf-status"' in html and "Expand all" in html
    assert "prefers-color-scheme:dark" in html and "data-theme=dark" in html
    assert "Executive summary" in html and "Network health (POST)" in html
    # secrets in raw/config never reach the page
    assert "Cl3ar!" not in html and "newhash" not in html


def test_html_never_shows_a_better_status_than_the_model() -> None:
    from netfish.reports.html import badge

    rep = build_report(dataclasses.replace(POST, captures={**POST.captures, "R2": DeviceCapture(
        name="R2", os="nxos", error="refused", connect_status=CaptureStatus.CONNECTION_ERROR)}),
        pre=PRE)
    assert rep["status"] == "ERROR"
    html = render_html(rep)
    assert badge("ERROR", big=True) in html
    r2 = next(d for d in rep["tree"] if d["device"] == "R2")
    assert r2["status"] == "ERROR"


def test_expected_changes_are_marked() -> None:
    from netfish.validation import Expectation, validate

    exp = [Expectation(device="R1", feature="interface", path=("Gi1", "oper_status"),
                       kind="modified", before="up", after="down")]
    vr = validate(POST, pre=PRE, expected=exp)
    rep = build_report(POST, pre=PRE, validation=vr.to_dict())
    feat = rep["tree"][0]["features"][0]
    gi1 = next(o for o in feat["objects"] if o["name"] == "Gi1")
    assert any(c["expected"] and c["path"] == "Gi1.oper_status" for c in gi1["changes"])
    assert 'class="expected"' in render_html(rep)


def test_assurance_sections_filters_and_escaping() -> None:
    rep = build_report(POST, pre=PRE)
    assert rep["assurance_status"] in ("FAIL", "WARNING", "CHANGE", "UNVERIFIED")
    a = rep["assurance"]
    assert any(f["feature"] == "interface" for f in a["features"])
    html = render_html(rep)
    for title in ("Network assurance", "Device identity", "Collection summary",
                  "Validation summary", "Interfaces", "STP", "EtherChannel", "Counter deltas",
                  "Health checks", "Configuration changes", "RAW evidence", "Parser coverage",
                  "Unsupported commands", "Unverified results"):
        assert title in html, title
    for fid in ("af-device", "af-section", "af-result", "af-severity", "af-changed"):
        assert f'id="{fid}"' in html
    assert EVIL not in html and "&lt;script&gt;" in html
    assert "Cl3ar!" not in html  # secrets of the running configuration are masked
    junit = render_junit(rep).decode()
    assert "assurance.R1" in junit


def test_semantic_status_never_reports_pass_without_evidence() -> None:
    # the PRE has the interface model, the POST could not collect it: never PASS
    pre = snap({"Gi1": {"oper_status": "up"}})
    post = snap({})
    post.features["R1"] = {}
    post.captures["R1"].features["interface"] = ItemCapture(status=CaptureStatus.MISSING_DATA)
    rep = build_report(post, pre=pre)
    assert rep["assurance_status"] == "UNVERIFIED"
    assert rep["status"] != "PASS" and rep["exit_code"] == 4

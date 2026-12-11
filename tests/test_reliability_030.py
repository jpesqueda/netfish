"""0.3.0 phase 1 (0.2.1 fixes): false positives, coverage, compatibility, integrity, secrets."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any

import pytest

from netfish.assurance.compat import (
    SnapshotCompatibilityError,
    check_compatibility,
    device_identity,
)
from netfish.assurance.integrity import KEY_ENV, verify_files
from netfish.cli import main
from netfish.exceptions import SnapshotIntegrityError
from netfish.redaction import Sanitizer, redact, scrub
from netfish.reports import build_report
from netfish.snapshot import DeviceCapture, ItemCapture, Snapshot, compare, take_snapshot
from netfish.status import CaptureStatus, ExitCode, ResultStatus, classify_cli_error
from netfish.validation import Reason, load_rules, validate

from .conftest import LAB_DIR
from .test_core_reliability import mock_tb, ok_settings

R = ResultStatus
S = CaptureStatus
MOCK_TB = str(LAB_DIR / "testbed_mock.yaml")
MOCK_TB_AFTER = str(LAB_DIR / "testbed_mock_after.yaml")


def snap(features: dict[str, dict[str, Any]], *, os: str = "iosxe", **kw: Any) -> Snapshot:
    captures = {}
    for dev, feats in features.items():
        rec = DeviceCapture(name=dev, os=os)
        for f in feats:
            rec.features[f] = ItemCapture()
        captures[dev] = rec
    return Snapshot(features=features, captures=captures, **kw)


INTF = {"interface": {"Gi1": {"oper_status": "up", "mtu": 1500}}}


# --------------------------------------------------------------------------- #
# NF-005 CLI error detection
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(("output", "status"), [
    ("% Authorization failed.", S.AUTHORIZATION_ERROR),
    ("% Command authorization failed.", S.AUTHORIZATION_ERROR),
    ("Command not authorized", S.AUTHORIZATION_ERROR),
    ("Permission denied", S.AUTHORIZATION_ERROR),
    ("Access denied", S.AUTHORIZATION_ERROR),
    ("     ^\n% Invalid input detected at '^' marker.", S.COMMAND_NOT_SUPPORTED),
    ("% Unknown command", S.COMMAND_NOT_SUPPORTED),
    ("Unknown command: 'show foo'", S.COMMAND_NOT_SUPPORTED),
    ("syntax error, expecting <command>.", S.COMMAND_NOT_SUPPORTED),
    ("% Incomplete command.", S.COMMAND_ERROR),
    ("% Ambiguous command:  \"show i\"", S.COMMAND_ERROR),
    ("% Insufficient privilege", S.PRIVILEGE_ERROR),
])
def test_classify_cli_error(output: str, status: S) -> None:
    assert classify_cli_error(output) is status


def test_cli_error_inside_legitimate_output_is_not_an_error() -> None:
    logs = ("Syslog logging: enabled\nTrap logging: level informational\n"
            "Log Buffer (8192 bytes):\n"
            "*Dec 1 10:00: %PARSER-5-CFGLOG: % Authorization failed for user bob\n"
            "Permission denied for line 3\n")
    assert classify_cli_error(logs) is None
    config = "Building configuration...\n!\nbanner motd ^C\nAccess denied\n^C\n"
    assert classify_cli_error(config) is None
    assert classify_cli_error("") is None


def test_authorization_error_on_optional_command_is_never_skipped() -> None:
    from netfish.profiles import Profile

    prof = Profile(name="p", commands={"iosxe": [
        {"command": "show vpc brief", "optional": True},
        {"command": "show secret", "optional": True}]})
    tb = mock_tb(R1=ok_settings(outputs={"show vpc brief": "% Invalid input detected",
                                         "show secret": "% Authorization failed."}))
    s = take_snapshot(tb, profile=prof)
    rec = s.captures["R1"]
    assert "show vpc brief" not in rec.commands  # unsupported optional: skipped
    assert any("show vpc brief" in x for x in rec.skipped)
    assert rec.commands["show secret"].status is S.AUTHORIZATION_ERROR
    assert s.exit_code() is ExitCode.INCOMPLETE


# --------------------------------------------------------------------------- #
# NF-001 / NF-002 false positives and coverage
# --------------------------------------------------------------------------- #
def rules(*items: dict[str, Any]) -> Any:
    return load_rules({"rules": list(items)})


UP = {"name": "up", "feature": "interface", "select": "*", "field": "oper_status",
      "operator": "equals", "value": "up"}


def test_all_rules_skipped_is_partial_not_pass() -> None:
    rs = rules({**UP, "optional": True, "devices": ["NOPE*"]})
    report = validate(snap({"R1": INTF}), rules=rs)
    assert {r.status for r in report.results} <= {R.SKIP, R.PARTIAL}
    assert report.status is R.PARTIAL
    assert report.exit_code is ExitCode.INCOMPLETE
    assert any(r.reason == Reason.INSUFFICIENT_COVERAGE for r in report.results)


def test_empty_rule_set_and_no_checks_are_partial() -> None:
    assert validate(snap({"R1": INTF}), rules=rules()).status is R.PARTIAL
    assert validate(snap({})).exit_code is ExitCode.INCOMPLETE


def test_required_rule_with_no_matching_device_is_reported() -> None:
    rs = rules(UP, {**UP, "name": "core only", "devices": ["CORE*"]},
               {**UP, "name": "nxos only", "platforms": ["nxos"]})
    report = validate(snap({"R1": INTF}), rules=rs)
    by_name = {r.check: r for r in report.results}
    assert by_name["up"].status is R.PASS
    assert by_name["core only"].status is R.PARTIAL
    assert by_name["core only"].reason == Reason.DEVICE_NOT_FOUND
    assert by_name["nxos only"].reason == Reason.PLATFORM_NOT_MATCHED
    assert report.status is R.PARTIAL
    cov = report.coverage
    assert cov is not None
    assert (cov.total, cov.required, cov.executed, cov.unmatched) == (3, 3, 1, 2)
    assert cov.required_coverage == pytest.approx(100 / 3)


def test_optional_rule_not_matched_is_skip_and_does_not_lower_coverage() -> None:
    rs = rules(UP, {**UP, "name": "opt", "devices": ["X*"], "optional": True})
    report = validate(snap({"R1": INTF}), rules=rs)
    assert report.status is R.SKIP and report.exit_code is ExitCode.OK  # one rule verified
    assert report.coverage is not None and report.coverage.required_coverage == 100.0
    assert report.coverage.skipped == 0 and report.coverage.unmatched == 1


def test_coverage_buckets_and_rendering() -> None:
    data = {"R1": {"interface": {"Gi1": {"oper_status": "down", "mtu": 1500}}}}
    rs = rules(UP,  # failed
               {**UP, "name": "mtu", "field": "mtu", "operator": "equals", "value": 1500},  # passed
               {**UP, "name": "missing", "field": "speed"},  # missing data
               {**UP, "name": "bgp", "feature": "bgp"},  # feature not collected
               {**UP, "name": "opt", "field": "speed", "optional": True})  # skipped
    report = validate(snap(data), rules=rs)
    cov = report.coverage
    assert cov is not None
    d = cov.to_dict()
    assert (d["passed"], d["failed"], d["missing_data"], d["skipped"]) == (1, 1, 2, 1)
    assert d["executed"] == 2 and d["required_rules"] == 4
    assert d["required_coverage"] == 50.0
    assert d["reasons"][Reason.REQUIRED_DATA_MISSING] == 2
    assert d["reasons"][Reason.FEATURE_NOT_COLLECTED] == 1
    assert report.status is R.FAIL
    text = str(report)
    assert "VALIDATION COVERAGE" in text and "Required coverage    : 50.00%" in text
    assert report.to_dict()["coverage"]["total_rules"] == 5


def test_min_coverage() -> None:
    rs = rules(UP, {**UP, "name": "speed", "field": "speed"})
    data = snap({"R1": INTF})
    assert validate(data, rules=rs).status is R.PARTIAL  # speed missing
    rs2 = rules(UP, {**UP, "name": "speed", "field": "speed", "optional": True})
    assert validate(data, rules=rs2, min_coverage=100).exit_code is ExitCode.OK
    rs3 = rules(UP, {**UP, "name": "x", "devices": ["NONE"]})
    rep = validate(data, rules=rs3, min_coverage=40)
    assert rep.coverage is not None and rep.coverage.required_coverage == 50.0
    assert not any(r.source == "coverage" for r in rep.results)
    rep = validate(data, rules=rs3, min_coverage=60)
    assert any(r.reason == Reason.INSUFFICIENT_COVERAGE for r in rep.results)


def test_unchanged_on_field_missing_on_both_sides_is_not_pass() -> None:
    rs = rules({"name": "speed same", "feature": "interface", "select": "*",
                "field": "speed", "operator": "unchanged"})
    pre = snap({"R1": INTF})
    post = dataclasses.replace(snap({"R1": INTF}), snapshot_id="other")
    report = validate(post, pre=pre, rules=rs)
    rule_results = [r for r in report.results if r.source == "rule"]
    assert rule_results[0].status is R.PARTIAL
    assert rule_results[0].reason == Reason.REQUIRED_DATA_MISSING


# --------------------------------------------------------------------------- #
# NF-003 compatibility
# --------------------------------------------------------------------------- #
def pair(**post_kw: Any) -> tuple[Snapshot, Snapshot]:
    pre = snap({"R1": INTF}, change_id="CHG1", taken_at="2026-12-01T10:00:00+00:00")
    post = snap({"R1": INTF}, **{"change_id": "CHG1",
                                 "taken_at": "2026-12-01T11:00:00+00:00", **post_kw})
    return pre, post


def test_compatible_pair_passes() -> None:
    pre, post = pair()
    assert check_compatibility(pre, post).ok
    assert compare(pre, post, policy="activity").status is R.PASS


@pytest.mark.parametrize(("post_kw", "code"), [
    ({"change_id": "CHG2"}, "different_change_id"),
    ({"taken_at": "2026-12-01T09:00:00+00:00"}, "post_older"),
    ({"profile": "upgrade"}, "different_profile"),
])
def test_activity_policy_blocks(post_kw: dict[str, Any], code: str) -> None:
    pre, post = pair(**post_kw)
    if code == "different_profile":
        pre.profile = "health"
    rep = check_compatibility(pre, post)
    assert not rep.ok and rep.blocking[0].code == code
    with pytest.raises(SnapshotCompatibilityError, match="--force"):
        compare(pre, post, policy="activity")
    forced = compare(pre, post, policy="activity", force=True, force_reason="CAB approved")
    assert forced.compatibility is not None and forced.compatibility["forced"]
    assert any(w.startswith("FORCED:") for w in forced.warnings)
    assert any("CAB approved" in w for w in forced.warnings)


def test_golden_and_drift_policies_allow_other_change_ids() -> None:
    pre, post = pair(change_id="CHG9")
    assert check_compatibility(pre, post, policy="golden").ok
    assert check_compatibility(pre, post, policy="drift").ok
    with pytest.raises(ValueError):
        check_compatibility(pre, post, policy="nope")  # type: ignore[arg-type]


def test_same_snapshot_cannot_be_forced() -> None:
    pre, _ = pair()
    rep = check_compatibility(pre, pre, force=True)
    assert not rep.ok
    with pytest.raises(SnapshotCompatibilityError, match="cannot be forced"):
        rep.raise_if_blocked()
    assert compare(pre, pre).status is R.PARTIAL  # API without policy: never PASS


def test_platform_and_identity_changes() -> None:
    pre, post = pair()
    post.captures["R1"].os = "nxos"
    assert check_compatibility(pre, post).blocking[0].code == "platform_changed"
    assert check_compatibility(pre, post, policy="drift").ok
    pre, post = pair()
    pre.features["R1"]["platform"] = {"serial": "FOC111", "version": "17.9"}
    post.features["R1"]["platform"] = {"serial": "foc111", "version": "17.12"}
    assert check_compatibility(pre, post).ok  # an upgrade keeps the identity
    post.identities["R1"] = {"serial_number": "FOC999"}
    assert device_identity(post, "R1") == "FOC999"
    rep = check_compatibility(pre, post)
    assert rep.blocking[0].code == "identity_changed"
    assert check_compatibility(pre, post, policy="golden").ok  # warn only


def test_cli_compare_force(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    a = snap({"R1": INTF}, change_id="CHG1").save(tmp_path / "a")
    b = snap({"R1": INTF}, change_id="CHG2").save(tmp_path / "b")
    assert main(["compare", "--pre", str(a), "--post", str(b)]) == ExitCode.INVALID_INPUT
    assert "different change IDs" in capsys.readouterr().err
    assert main(["compare", "--pre", str(a), "--post", str(b), "--force-reason", "x"]) == 2
    assert main(["compare", "--pre", str(a), "--post", str(b), "--force", "--force-reason",
                 "rollback test", "--json", str(tmp_path / "c.json")]) == 0
    data = json.loads((tmp_path / "c.json").read_text("utf-8"))
    assert data["compatibility"]["force_reason"] == "rollback test"


# --------------------------------------------------------------------------- #
# NF-004 integrity
# --------------------------------------------------------------------------- #
def saved(tmp_path: Path, name: str = "s") -> Path:
    s = take_snapshot(mock_tb(R1=ok_settings()), features=["interface"],
                      commands=["show clock"])
    return s.save(tmp_path / name)


def edit_manifest(root: Path, fn: Any) -> None:
    m = json.loads((root / "manifest.json").read_text("utf-8"))
    fn(m)
    (root / "manifest.json").write_text(json.dumps(m), "utf-8")


def test_layout_file_not_covered_by_checksums(tmp_path: Path) -> None:
    root = saved(tmp_path)
    edit_manifest(root, lambda m: m["files"].pop("R1/commands/show_clock.txt"))
    with pytest.raises(SnapshotIntegrityError, match="not covered by the checksum table"):
        Snapshot.load(root)


def test_captured_feature_without_file_and_bad_metadata(tmp_path: Path) -> None:
    root = saved(tmp_path)

    def drop(m: dict[str, Any]) -> None:
        m["layout"]["R1"]["features"].pop("interface")
        m["snapshot_id"] = "not-a-uuid"
    edit_manifest(root, drop)
    with pytest.raises(SnapshotIntegrityError) as exc:
        Snapshot.load(root)
    assert "data file is not in the layout" in str(exc.value)
    assert "not a UUID" in str(exc.value)
    edit_manifest(root, lambda m: m.pop("captures"))
    with pytest.raises(SnapshotIntegrityError, match="required key 'captures'"):
        Snapshot.load(root)


def test_unexpected_files_strict(tmp_path: Path) -> None:
    root = saved(tmp_path)
    (root / "R1" / "extra.txt").write_text("planted", "utf-8")
    assert Snapshot.load(root).integrity.warnings  # type: ignore[union-attr]
    with pytest.raises(SnapshotIntegrityError, match="unexpected files"):
        Snapshot.load(root, strict_integrity=True)
    with pytest.raises(SnapshotIntegrityError, match="unexpected files"):
        compare(root, root, strict_integrity=True)


def test_hmac_signature(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    unsigned = saved(tmp_path, "unsigned")
    monkeypatch.setenv(KEY_ENV, "k3y")
    signed = saved(tmp_path, "signed")
    m = json.loads((signed / "manifest.json").read_text("utf-8"))
    assert m["signature"]["alg"] == "HMAC-SHA256"
    assert Snapshot.load(signed).integrity.signed  # type: ignore[union-attr]
    Snapshot.load(unsigned)  # unsigned + key: accepted unless strict
    with pytest.raises(SnapshotIntegrityError, match="not signed"):
        Snapshot.load(unsigned, strict_integrity=True)
    # rewriting checksums *and* the manifest is caught only by the signature
    edit_manifest(signed, lambda m: m.__setitem__("change_id", "forged"))
    with pytest.raises(SnapshotIntegrityError, match="signature does not match"):
        Snapshot.load(signed)
    monkeypatch.setenv(KEY_ENV, "other")
    with pytest.raises(SnapshotIntegrityError, match="signature"):
        Snapshot.load(signed)
    monkeypatch.delenv(KEY_ENV)
    rep = verify_files(signed, json.loads((signed / "manifest.json").read_text("utf-8")))
    assert any("not verified" in w for w in rep.warnings)
    edit_manifest(signed, lambda m: m.__setitem__("signature", "junk"))
    with pytest.raises(SnapshotIntegrityError, match="malformed"):
        Snapshot.load(signed)


def test_strict_integrity_rejects_v1(tmp_path: Path) -> None:
    from .test_core_reliability import write_v1_snapshot

    root = write_v1_snapshot(tmp_path / "v1", interface={}, errors={})
    Snapshot.load(root)
    with pytest.raises(SnapshotIntegrityError, match="schema v1"):
        Snapshot.load(root, strict_integrity=True)


# --------------------------------------------------------------------------- #
# NF-006 secrets
# --------------------------------------------------------------------------- #
CONFIG = """enable secret 9 $9$abcdef
username admin privilege 15 secret 5 $1$hash
tacacs server ISE
 key Tac4csKey
radius-server host 10.1.1.1 key 7 0822455D0A16
key chain OSPF
 key 1
  key-string 7 121A0C041104
snmp-server community c0mmun1ty RO
snmp-server user u g v3 auth sha AuthP4ss priv aes 128 PrivP4ss
crypto isakmp key IkeK3y address 0.0.0.0
router bgp 65000
 neighbor 192.0.2.2 password BgpK3y
interface Gi1
 ip ospf message-digest-key 1 md5 7 00112233
 description key users
-----BEGIN EC PRIVATE KEY-----
MHcCAQEEIBase64
-----END EC PRIVATE KEY-----
X-Auth: token=abcd1234
"""


def test_redaction_covers_common_secrets() -> None:
    out = redact(CONFIG)
    for secret in ("$9$abcdef", "$1$hash", "Tac4csKey", "0822455D0A16", "121A0C041104",
                   "c0mmun1ty", "AuthP4ss", "PrivP4ss", "IkeK3y", "BgpK3y", "00112233",
                   "MHcCAQEEIBase64", "abcd1234"):
        assert secret not in out, secret
    # structure is kept: key chain ids and descriptions are not secrets
    assert " key 1\n" in out and "key chain OSPF" in out and "description key users" in out
    assert "message-digest-key 1 md5 7 ***" in out


def test_sanitizer_is_stable_and_keeps_masks() -> None:
    s = Sanitizer(hostnames=["CORE-SW01"], serials=["FOC1234X0AB"])
    out = s.text("CORE-SW01 192.0.2.10/255.255.255.0 0.0.0.255 aabb.cc00.0100 "
                 "SN: FOC1234X0AB core-sw01 192.0.2.10 2001:db8::1")
    assert "CORE-SW01" not in out and "core-sw01" not in out and "192.0.2.10" not in out
    assert out.count("IPV4-0001") == 2 and out.count("HOST-0001") == 2
    assert "255.255.255.0" in out and "0.0.0.255" in out
    assert "FOC1234X0AB" not in out and "SERIAL-0001" in out and "SERIAL-0002" not in out
    assert "MAC-0001" in out and "IPV6-0001" in out
    assert scrub({"CORE-SW01": "x"}, "sanitized", s) == {"HOST-0001": "x"}
    with pytest.raises(ValueError):
        scrub("x", "original")  # type: ignore[arg-type]


def test_report_sanitized_does_not_touch_the_snapshot(tmp_path: Path) -> None:
    post = snap({"CORE-SW01": {"platform": {"serial": "FOC1234X0AB", "hostname": "CORE-SW01",
                                            "mgmt": "192.0.2.10"}}})
    post.backups["CORE-SW01"] = CONFIG
    root = post.save(tmp_path / "post")
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    loaded = Snapshot.load(root)
    rep = build_report(loaded, redaction="sanitized")
    text = json.dumps(rep)
    assert "CORE-SW01" not in text and "FOC1234X0AB" not in text and "192.0.2.10" not in text
    assert rep["redaction"] == "sanitized"
    assert {p: p.read_bytes() for p in root.rglob("*") if p.is_file()} == before
    assert main(["report", "--snapshot", str(root), "-F", "json", "--dest",
                 str(tmp_path / "r"), "--sanitize"]) in (0, 4)
    out = next((tmp_path / "r").glob("*.json")).read_text("utf-8")
    assert "CORE-SW01" not in out


def test_cli_validate_reports_coverage(tmp_path: Path, capsys: pytest.CaptureFixture[str]
                                       ) -> None:
    import yaml

    base = ["-o", str(tmp_path), "--change", "CHG1"]
    assert main(["pre", "-t", MOCK_TB, *base]) == 0
    assert main(["post", "-t", MOCK_TB_AFTER, *base]) == 0
    rules_file = tmp_path / "rules.yaml"
    rules_file.write_text(yaml.safe_dump({"rules": [
        {"name": "nobody", "feature": "interface", "operator": "exists",
         "devices": ["NOPE"], "optional": True}]}), "utf-8")
    capsys.readouterr()
    code = main(["validate", "--change", "CHG1", "-o", str(tmp_path), "-r", str(rules_file),
                 "--json", str(tmp_path / "v.json")])
    assert code == ExitCode.INCOMPLETE
    out = capsys.readouterr().out
    assert "VALIDATION COVERAGE" in out
    data = json.loads((tmp_path / "v.json").read_text("utf-8"))
    assert data["coverage"]["executed"] == 0 and data["status"] == "PARTIAL"
    assert main(["report", "--change", "CHG1", "-o", str(tmp_path), "-F", "json,junit"]) == 4

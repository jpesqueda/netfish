"""Phase 4 (0.2.0): YAML validation rules and expected changes."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from netfish.cli import main
from netfish.snapshot import DeviceCapture, ItemCapture, Snapshot, compare
from netfish.status import CaptureStatus, ExitCode, ResultStatus
from netfish.validation import (
    OPERATORS,
    CheckResult,
    ValidationConfigError,
    ValidationReport,
    classify_changes,
    evaluate_rules,
    load_expected,
    load_rules,
    validate,
)
from netfish.validation.engine import expand, get_path
from netfish.validation.operators import MISSING, Params
from netfish.validation.schema import parse_path

from .conftest import LAB_DIR

R = ResultStatus
MOCK_TB = str(LAB_DIR / "testbed_mock.yaml")
MOCK_TB_AFTER = str(LAB_DIR / "testbed_mock_after.yaml")


def snap(features: dict[str, dict[str, Any]], *, os: str = "iosxe",
         failed: dict[str, CaptureStatus] | None = None,
         down: dict[str, CaptureStatus] | None = None) -> Snapshot:
    """A snapshot with explicit capture records."""
    captures: dict[str, DeviceCapture] = {}
    for dev, feats in features.items():
        rec = DeviceCapture(name=dev, os=os)
        for f in feats:
            rec.features[f] = ItemCapture()
        captures[dev] = rec
    for key, status in (failed or {}).items():
        dev, feat = key.split(":")
        captures[dev].features[feat] = ItemCapture(status=status, error="boom")
    for dev, status in (down or {}).items():
        captures[dev] = DeviceCapture(name=dev, os=os, connect_status=status, error="down")
    return Snapshot(features=features, captures=captures)


INTF_PRE = {"Gi1": {"oper_status": "up", "in_errors": 10, "mtu": 1500},
            "Gi2": {"oper_status": "up", "in_errors": 5, "mtu": 1500},
            "Gi3": {"oper_status": "down", "in_errors": 0, "mtu": 9000}}


def intf(**changes: dict[str, Any]) -> dict[str, Any]:
    data = {k: dict(v) for k, v in INTF_PRE.items()}
    for name, fields in changes.items():
        data.setdefault(name, {}).update(fields)
    return data


# --------------------------------------------------------------------------- #
# Operators
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(("op", "pre", "post", "params", "ok"), [
    ("equals", None, "up", Params("up"), True),
    ("equals", None, 1500, Params("1500"), True),
    ("equals", None, "down", Params("up"), False),
    ("equals", None, {"a": 1}, Params("{'a': 1}"), False),
    ("not_equals", None, "down", Params("up"), True),
    ("greater_than", None, 10, Params(5), True),
    ("greater_than", None, "5%", Params(5), False),
    ("less_than", None, 3, Params(5), True),
    ("greater_or_equal", None, 5, Params(5), True),
    ("less_or_equal", None, 6, Params(5), False),
    ("less_than", None, "n/a", Params(5), False),
    ("less_than", None, True, Params(5), False),
    ("contains", None, "Cisco IOS XE", Params("XE"), True),
    ("contains", None, {"10": {}, "20": {}}, Params(20), True),
    ("contains", None, [1, 2], Params("2"), True),
    ("contains", None, 42, Params("4"), False),
    ("not_contains", None, ["a"], Params("b"), True),
    ("not_contains", None, MISSING, Params("b"), True),
    ("not_contains", None, "abc", Params("b"), False),
    ("exists", None, 0, Params(), True),
    ("exists", None, MISSING, Params(), False),
    ("not_exists", None, None, Params(), True),
    ("regex", None, "17.3.4a", Params(r"^17\.3\."), True),
    ("regex", None, MISSING, Params("x"), False),
    ("unchanged", "up", "up", Params(), True),
    ("unchanged", "up", MISSING, Params(), False),
    ("added", {"a": 1}, {"a": 1, "b": 2}, Params(), True),
    ("added", {"a": 1}, {"a": 1}, Params(), False),
    ("added", ["a"], ["a", "b"], Params(["b", "c"]), False),
    ("added", MISSING, ["b"], Params("b"), True),
    ("added", 1, ["b"], Params(), False),
    ("removed", ["a", "b"], ["a"], Params("b"), True),
    ("removed", ["a"], ["a"], Params(), False),
    ("removed", ["a"], [], Params(["a", "z"]), False),
    ("removed", "x", [], Params(), False),
    ("subset", None, ["10", "20"], Params(["10", "20", "30"]), True),
    ("subset", ["10"], ["10", "99"], Params(), False),
    ("subset", None, 5, Params([1]), False),
    ("superset", None, {"10": 1, "20": 2}, Params(["10"]), True),
    ("superset", ["10", "20"], ["10"], Params(), False),
    ("increased", 1, 2, Params(), True),
    ("increased", 2, 2, Params(), False),
    ("decreased", 3, 2, Params(), True),
    ("decreased", "x", 2, Params(), False),
    ("delta", 100, 150, Params(min=0, max=100), True),
    ("delta", 100, 250, Params(max=100), False),
    ("delta", "x", 1, Params(max=1), False),
    ("percentage_delta", 100, 110, Params(min=-5, max=5), False),
    ("percentage_delta", 100, 103, Params(min=-5, max=5), True),
    ("percentage_delta", 0, 0, Params(max=1), True),
    ("percentage_delta", 0, 5, Params(max=1000), False),
    ("percentage_delta", None, 5, Params(max=1), False),
])
def test_operators(op: str, pre: Any, post: Any, params: Params, ok: bool) -> None:
    assert OPERATORS[op].func(pre, post, params).ok is ok


def test_operator_table_is_complete_and_closed() -> None:
    assert set(OPERATORS) == {
        "equals", "not_equals", "greater_than", "less_than", "greater_or_equal",
        "less_or_equal", "contains", "not_contains", "exists", "not_exists", "regex",
        "unchanged", "added", "removed", "increased", "decreased", "delta",
        "percentage_delta", "subset", "superset"}


def test_counter_reset_and_rollover() -> None:
    delta = OPERATORS["delta"].func
    reset = delta(1000, 10, Params(max=100, counter=True))
    assert reset.ok and reset.warning and "reset" in reset.message
    rollover = delta(2**32 - 10, 5, Params(max=100, counter=True, counter_bits=32))
    assert rollover.ok and not rollover.warning and "rollover" in rollover.message
    plain = delta(1000, 10, Params(max=100))
    assert plain.ok and not plain.warning  # negative delta within an open lower bound
    assert not delta(1000, 10, Params(min=0, max=100)).ok
    assert OPERATORS["increased"].func(2**32 - 1, 3,
                                       Params(counter=True, counter_bits=32)).ok


def test_equals_message_shows_expected() -> None:
    out = OPERATORS["equals"].func(None, "16.9", Params("17.3"))
    assert out.message == "got '16.9', expected '17.3'"


# --------------------------------------------------------------------------- #
# Paths
# --------------------------------------------------------------------------- #
def test_paths() -> None:
    data = {"vrf": {"default": {"nbr": {"10.0.0.1": {"state": "Established"}}}},
            "list": [{"a": 1}], 1: "int-key"}
    assert parse_path("a.b") == ("a", "b") and parse_path(["a.b", 3]) == ("a.b", "3")
    assert parse_path(None) == () and parse_path("") == ()
    assert get_path(data, ["list", "0", "a"]) == 1
    assert get_path(data, ["1"]) == "int-key"
    assert get_path(data, ["list", "5"]) is MISSING
    assert get_path(data, ["nope"]) is MISSING
    assert get_path("scalar", ["x"]) is MISSING
    assert expand(data, ["vrf", "*", "nbr", "*"]) == [("vrf", "default", "nbr", "10.0.0.1")]
    assert expand(data, ["list", "*"]) == [("list", "0")]
    assert expand(data, ["vrf", "mgmt"]) == []
    assert expand("x", ["*"]) == []
    assert expand(data, []) == [()]


# --------------------------------------------------------------------------- #
# Rule files
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(("body", "match"), [
    ("- a", "must be a YAML mapping"),
    ("version: 1\nrules: [{name: x, feature: interface, operator: eval}]", "unknown operator"),
    ("rules: [{name: x, feature: interface, operator: equals}]", "needs 'value'"),
    ("rules: [{name: x, feature: interface, operator: delta}]", "needs 'min'"),
    ("rules: [{name: x, feature: interface, operator: regex, value: '('}]", "invalid regex"),
    ("rules: [{name: x, feature: nope, operator: exists}]", "unknown feature"),
    ("policy: {critical: {nope: ['*']}}", "unknown feature"),
    ("rules: [{name: x, feature: interface, operator: exists, code: 'rm'}]",
     "Extra inputs"),
    ("version: 2", "version"),
    ("rules: [\n", "invalid YAML"),
])
def test_invalid_rules(tmp_path: Path, body: str, match: str) -> None:
    p = tmp_path / "rules.yaml"
    p.write_text(body, encoding="utf-8")
    with pytest.raises(ValidationConfigError, match=match):
        load_rules(p)


def test_load_rules_and_missing_file(tmp_path: Path) -> None:
    rs = load_rules({"rules": [{"name": "v", "feature": "platform", "field": "version",
                                "operator": "regex", "value": "^17", "platforms": ["IOSXE"]}],
                     "policy": {"unexpected_changes": "warning",
                                "critical": {"interface": ["*.oper_status"]}}})
    assert rs.rules[0].platforms == ["iosxe"] and rs.rules[0].field == ("version",)
    assert rs.policy.critical == {"interface": [("*", "oper_status")]}
    with pytest.raises(ValidationConfigError, match="file not found"):
        load_rules(tmp_path / "missing.yaml")


# --------------------------------------------------------------------------- #
# Rule evaluation
# --------------------------------------------------------------------------- #
def rules(*items: dict[str, Any], **policy: Any) -> Any:
    return load_rules({"rules": list(items), "policy": policy})


def by(results: list[CheckResult]) -> dict[str, ResultStatus]:
    return {r.path or r.message: r.status for r in results}


def test_rule_on_post_only() -> None:
    post = snap({"R1": {"interface": intf(Gi3={"mtu": 1500})}})
    rs = rules({"name": "mtu", "feature": "interface", "select": "*", "field": "mtu",
                "operator": "equals", "value": 1500})
    assert by(evaluate_rules(rs, post)) == {
        "Gi1.mtu": R.PASS, "Gi2.mtu": R.PASS, "Gi3.mtu": R.PASS}
    post = snap({"R1": {"interface": intf()}})
    assert by(evaluate_rules(rs, post))["Gi3.mtu"] is R.FAIL


def test_rule_where_filters_on_pre_and_detects_disappearance() -> None:
    pre = snap({"R1": {"interface": intf()}})
    post = snap({"R1": {"interface": {k: v for k, v in intf(Gi2={"oper_status": "down"}).items()
                                      if k != "Gi1"}}})
    rs = rules({"name": "stay up", "feature": "interface", "select": "*",
                "where": {"oper_status": "UP"}, "field": "oper_status",
                "operator": "unchanged"})
    res = by(evaluate_rules(rs, post, pre))
    # Gi3 was down in PRE: not selected. Gi1 vanished: FAIL, not silently skipped.
    assert res == {"Gi1.oper_status": R.FAIL, "Gi2.oper_status": R.FAIL}


def test_rule_severity_counter_and_optional() -> None:
    pre = snap({"R1": {"interface": intf()}})
    post = snap({"R1": {"interface": intf(Gi1={"in_errors": 500}, Gi2={"in_errors": 1})}})
    rs = rules({"name": "errors", "feature": "interface", "select": "*", "field": "in_errors",
                "operator": "delta", "max": 100, "counter": True, "severity": "warning"},
               {"name": "no match", "feature": "interface", "select": "Port*",
                "operator": "exists", "optional": True},
               {"name": "no match strict", "feature": "interface", "select": "Port*",
                "operator": "exists"})
    out = evaluate_rules(rs, post, pre)
    res = {(r.check, r.path): r.status for r in out}
    assert res[("errors", "Gi1.in_errors")] is R.WARNING   # over the threshold
    assert res[("errors", "Gi2.in_errors")] is R.WARNING   # counter reset
    assert res[("errors", "Gi3.in_errors")] is R.PASS
    assert res[("no match", "")] is R.SKIP
    assert res[("no match strict", "")] is R.PARTIAL


def test_rule_never_passes_on_missing_data() -> None:
    rs = rules({"name": "u", "feature": "interface", "select": "*", "field": "oper_status",
                "operator": "unchanged"},
               {"name": "p", "feature": "platform", "field": "version", "operator": "exists"})
    post = snap({"R1": {"interface": intf()}, "R2": {"interface": intf()},
                 "R3": {"interface": intf()}},
                failed={"R2:interface": CaptureStatus.PARSE_ERROR},
                down={"R3": CaptureStatus.AUTHENTICATION_ERROR})
    # no PRE for an operator that needs one
    res = {(r.device, r.check): r for r in evaluate_rules(rs, post)}
    assert res[("R1", "u")].status is R.PARTIAL and "needs a PRE" in res[("R1", "u")].message
    assert res[("R2", "u")].status is R.PARTIAL and "PARSE_ERROR" in res[("R2", "u")].message
    assert res[("R3", "u")].status is R.ERROR
    assert res[("R1", "p")].status is R.PARTIAL and "not collected" in res[("R1", "p")].message

    pre = snap({"R1": {"interface": intf()}}, failed={"R1:interface": CaptureStatus.TIMEOUT})
    res = {(r.device, r.check): r for r in evaluate_rules(rs, post, pre)}
    assert res[("R1", "u")].status is R.PARTIAL and "PRE" in res[("R1", "u")].message
    assert res[("R2", "u")].status is R.PARTIAL


def test_rule_unsupported_skipped_device_and_platform_filters() -> None:
    post = snap({"R1": {}, "N1": {"interface": intf()}})
    post.captures["R1"].skipped.append("feature platform: not supported on iosxe")
    post.captures["N1"].os = "nxos"
    post.captures["N1"].features["platform"] = ItemCapture(
        status=CaptureStatus.UNSUPPORTED, error="no parser")
    rs = rules({"name": "plat", "feature": "platform", "operator": "exists"},
               {"name": "ios only", "feature": "interface", "operator": "exists",
                "platforms": ["iosxe"]})
    res = {(r.device, r.check): r.status for r in evaluate_rules(rs, post)}
    assert res == {("N1", "plat"): R.UNSUPPORTED, ("R1", "plat"): R.SKIP,
                   ("R1", "ios only"): R.PARTIAL}
    rs = rules({"name": "n only", "feature": "interface", "operator": "exists",
                "devices": ["N*"]})
    assert [(r.device, r.status) for r in evaluate_rules(rs, post)] == [("N1", R.PASS)]


# --------------------------------------------------------------------------- #
# Expected changes
# --------------------------------------------------------------------------- #
EXPECTED = {
    "change_id": "CHG1",
    "expected_changes": {
        "R1": {
            "interface": {"Gi2": {"oper_status": {"before": "up", "after": "down"}},
                          "added": ["Gi9"]},
            "config": {"added": ["interface Gi9", " description new"],
                       "removed": "ntp server 192.0.2.1"},
        },
    },
}


def test_load_expected_flattens(tmp_path: Path) -> None:
    p = tmp_path / "exp.yaml"
    p.write_text(yaml.safe_dump(EXPECTED), encoding="utf-8")
    model, exps = load_expected(p)
    assert model.change_id == "CHG1"
    kinds = {(e.feature, e.kind, e.path, e.keys) for e in exps}
    assert ("interface", "modified", ("Gi2", "oper_status"), ()) in kinds
    assert ("interface", "added", (), ("Gi9",)) in kinds
    assert ("config", "removed", (), ("ntp server 192.0.2.1",)) in kinds
    descr = [e.describe() for e in exps]
    assert "Gi2.oper_status: 'up' -> 'down'" in descr and "<root>: added ['Gi9']" in descr


@pytest.mark.parametrize(("data", "match"), [
    ({"expected_changes": {"R1": {"interface": {"Gi1": {"enabled": False}}}}},
     "before: ..., after"),
    ({"expected_changes": {"R1": ["x"]}}, "invalid expected changes"),
    ({"expected_changes": {"R1": {"interface": "x"}}}, "expected a mapping"),
    ({"bogus": 1}, "Extra inputs"),
])
def test_invalid_expected(data: dict[str, Any], match: str) -> None:
    with pytest.raises(ValidationConfigError, match=match):
        load_expected(data)


def test_expected_file_must_be_mapping(tmp_path: Path) -> None:
    p = tmp_path / "exp.yaml"
    p.write_text("- R1", encoding="utf-8")
    with pytest.raises(ValidationConfigError, match="YAML mapping"):
        load_expected(p)


def test_classify_expected_unexpected_and_missing() -> None:
    pre = snap({"R1": {"interface": intf()}})
    post = snap({"R1": {"interface": intf(Gi2={"oper_status": "down"}, Gi9={"mtu": 1500},
                                          Gi3={"mtu": 1400})}})
    _, exps = load_expected({"expected_changes": {"R1": {"interface": {
        "Gi2": {"oper_status": {"before": "up", "after": "down"}},
        "Gi9": {"added": ["x"]},  # never happens
        "added": ["Gi9"]}}}})
    out = classify_changes(compare(pre, post), exps)
    res = {(r.check, r.path, r.message): r.status for r in out}
    assert res[("expected change", "Gi2.oper_status", "'up' -> 'down'")] is R.EXPECTED
    assert res[("expected change", "Gi9", "added as expected")] is R.EXPECTED
    assert res[("unexpected change", "Gi3.mtu", "modified: 9000 -> 1400")] is R.CHANGE
    missing = [r for r in out if r.message == "expected change did not happen"]
    assert len(missing) == 1 and missing[0].path == "Gi9"


def test_expected_change_with_wrong_value_fails() -> None:
    pre = snap({"R1": {"interface": intf()}})
    post = snap({"R1": {"interface": intf(Gi2={"oper_status": "admin-down"})}})
    _, exps = load_expected({"expected_changes": {"R1": {"interface": {
        "Gi2": {"oper_status": {"before": "down", "after": "down"}}}}}})
    [r] = classify_changes(compare(pre, post), exps)
    assert r.status is R.FAIL
    assert "before was 'up'" in r.message and "changed to 'admin-down'" in r.message


def test_policy_and_critical_paths() -> None:
    pre = snap({"R1": {"interface": intf()}})
    post = snap({"R1": {"interface": intf(Gi1={"oper_status": "down", "mtu": 9000})}})
    comp = compare(pre, post)
    for policy, other in (("change", R.CHANGE), ("warning", R.WARNING), ("fail", R.FAIL)):
        rs = rules(unexpected_changes=policy, critical={"interface": ["*.oper_status"]})
        res = {r.path: r for r in classify_changes(comp, (), rs.policy)}
        assert res["Gi1.oper_status"].status is R.FAIL
        assert "critical" in res["Gi1.oper_status"].message
        assert res["Gi1.mtu"].status is other


def test_cannot_verify_expectations_without_data() -> None:
    pre = snap({"R1": {"interface": intf()}, "R2": {"interface": intf()}})
    post = snap({"R1": {"interface": intf()}, "R2": {"interface": intf()}},
                down={"R2": CaptureStatus.CONNECTION_ERROR})
    _, exps = load_expected({"expected_changes": {
        "R1": {"platform": {"version": {"after": "17"}},
               "config": {"added": ["x"]}},
        "R2": {"interface": {"Gi1": {"mtu": {"after": 9000}}}}}})
    out = classify_changes(compare(pre, post), exps)
    res = {(r.device, r.feature, r.check): r for r in out}
    assert res[("R1", "platform", "expected change")].status is R.PARTIAL
    assert "no configuration backup" in res[("R1", "config", "expected change")].message
    assert res[("R2", "interface", "expected change")].status is R.PARTIAL
    assert res[("R2", "*", "collection")].status is R.ERROR


def test_config_expectations() -> None:
    pre = snap({"R1": {"interface": intf()}})
    post = snap({"R1": {"interface": intf()}})
    pre.backups["R1"] = "hostname R1\nntp server 192.0.2.1\n"
    post.backups["R1"] = "hostname R1\ninterface Gi9\n description new\nlogging host x\n"
    for s in (pre, post):
        s.captures["R1"].backup = ItemCapture()
    _, exps = load_expected(EXPECTED)
    out = [r for r in classify_changes(compare(pre, post), exps) if r.feature == "config"]
    res = {(r.post, r.status) for r in out}
    assert ("interface Gi9", R.EXPECTED) in res and ("description new", R.EXPECTED) in res
    assert ("ntp server 192.0.2.1", R.EXPECTED) in res
    assert ("logging host x", R.CHANGE) in res
    same = compare(pre, pre)
    assert [r.status for r in classify_changes(same) if r.feature == "config"] == [R.PASS]


# --------------------------------------------------------------------------- #
# validate() and the report
# --------------------------------------------------------------------------- #
def test_validate_downgrades_rules_covered_by_expected_changes() -> None:
    pre = snap({"R1": {"interface": intf()}})
    post = snap({"R1": {"interface": intf(Gi2={"oper_status": "down"})}})
    rs = rules({"name": "stay up", "feature": "interface", "select": "*",
                "where": {"oper_status": "up"}, "field": "oper_status",
                "operator": "unchanged"})
    _, exps = load_expected({"expected_changes": {"R1": {"interface": {
        "Gi2": {"oper_status": {"before": "up", "after": "down"}}}}}})
    rep = validate(post, pre=pre, rules=rs, expected=exps)
    covered = [r for r in rep.results if r.check == "stay up" and r.path == "Gi2.oper_status"]
    assert covered[0].status is R.EXPECTED and "covered" in covered[0].message
    assert rep.status is R.EXPECTED and rep.exit_code is ExitCode.OK
    # without the expectation the same POST fails
    rep = validate(post, pre=pre, rules=rs)
    assert rep.status is R.FAIL and rep.exit_code is ExitCode.FAILED


def test_validate_without_pre_and_report_rendering() -> None:
    post = snap({"R1": {"platform": {"version": "17.3.4a"}}})
    _, exps = load_expected({"expected_changes": {"R1": {"platform": {
        "version": {"after": "17.3.4a"}}}}})
    rep = validate(post, expected=exps)
    assert rep.status is R.PARTIAL and rep.exit_code is ExitCode.INCOMPLETE
    assert "cannot verify without a PRE" in str(rep)
    empty = validate(post)
    assert empty.status is R.PARTIAL and empty.exit_code is ExitCode.INCOMPLETE
    assert "no checks" in str(empty)

    rep = ValidationReport([CheckResult("R1", "x", "c", R.WARNING, pre=MISSING)])
    assert rep.exit_code is ExitCode.OK
    rep.strict = True
    assert rep.exit_code is ExitCode.FAILED
    data = rep.to_dict()
    assert data["status"] == "WARNING" and data["results"][0]["pre"] is None
    json.dumps(data)
    assert ValidationReport([CheckResult("R1", "x", "c", R.ERROR),
                             CheckResult("R1", "y", "c", R.FAIL)]).exit_code \
        is ExitCode.COLLECTION_FAILED
    assert rep.by_status(R.WARNING) == rep.results


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
RULES_YAML = """
version: 1
policy:
  critical:
    interface: ["*.oper_status"]
rules:
  - name: Interfaces that were up stay up
    feature: interface
    select: "*"
    where: {oper_status: up}
    field: oper_status
    operator: unchanged
"""

EXPECTED_YAML = """
change_id: CHG1
expected_changes:
  R1:
    interface:
      Loopback0:
        enabled: {before: true, after: false}
        oper_status: {before: up, after: down}
        line_protocol: {before: up, after: down}
      GigabitEthernet3:
        line_protocol: {before: down, after: up}
  SW1:
    interface:
      Ethernet2:
        line_protocol: {before: down, after: up}
"""


def test_cli_post_validate_and_validate_command(tmp_path: Path,
                                                capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "rules.yaml").write_text(RULES_YAML, encoding="utf-8")
    (tmp_path / "expected.yaml").write_text(EXPECTED_YAML, encoding="utf-8")
    base = ["-o", str(tmp_path), "--change", "CHG1", "-f", "interface", "platform"]
    assert main(["pre", "-t", MOCK_TB, *base]) == 0
    rc = main(["post", "-t", MOCK_TB_AFTER, *base, "--validate",
               "--rules", str(tmp_path / "rules.yaml"),
               "--expected", str(tmp_path / "expected.yaml")])
    out = capsys.readouterr().out
    assert "NETFISH ACTIVITY VALIDATION" in out
    assert rc == 0, out  # every change was declared
    act = tmp_path / "CHG1"
    files = list((act / "Validations").glob("validation_*.json"))
    assert len(files) == 1
    data = json.loads(files[0].read_text("utf-8"))
    assert data["status"] == "EXPECTED" and data["exit_code"] == 0
    assert (act / "Logs" / "validation.log").is_file()

    # without expectations the critical oper_status change on Loopback0 fails
    rc = main(["validate", "--change", "CHG1", "-o", str(tmp_path),
               "-r", str(tmp_path / "rules.yaml"), "--json", str(tmp_path / "v.json")])
    assert rc == 1
    assert "FAIL" in capsys.readouterr().out
    assert json.loads((tmp_path / "v.json").read_text("utf-8"))["status"] == "FAIL"

    # explicit snapshots; POST-only validation of an operator that needs PRE is PARTIAL
    rc = main(["validate", "-s", str(act / "Post_Checks"),
               "-r", str(tmp_path / "rules.yaml")])
    assert rc == 4
    rc = main(["validate", "-s", str(act / "Post_Checks"), "--pre", str(act / "Pre_Checks"),
               "-e", str(tmp_path / "expected.yaml")])
    assert rc == 0


def test_cli_validate_errors(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text("rules: [{name: x, feature: interface, operator: eval}]", encoding="utf-8")
    assert main(["validate", "--change", "CHG1", "-o", str(tmp_path), "-r", str(bad)]) == 2
    assert "unknown operator" in capsys.readouterr().err
    # nothing to validate against
    assert main(["validate", "--change", "CHG1", "-o", str(tmp_path)]) == 2
    # no POST snapshot yet: incomplete data, same as post --compare without a PRE
    ok = tmp_path / "ok.yaml"
    ok.write_text("rules: []", encoding="utf-8")
    assert main(["validate", "--change", "NOPE", "-o", str(tmp_path), "-r", str(ok)]) == 4
    assert "no Post_Checks snapshot" in capsys.readouterr().err
    # --rules on post implies --validate: a bad file stops it before connecting
    assert main(["pre", "-t", MOCK_TB, "-o", str(tmp_path), "--change", "C2"]) == 0
    assert main(["post", "-t", "does-not-exist.yaml", "-o", str(tmp_path), "--change", "C2",
                 "-r", str(bad)]) == 2
    assert "unknown operator" in capsys.readouterr().err
    assert not (tmp_path / "C2" / "Post_Checks").exists()
    assert main(["post", "-t", MOCK_TB, "-o", str(tmp_path), "--change", "C2",
                 "--validate"]) == 2


def test_missing_field_is_partial_not_fail() -> None:
    pre = snap({"R1": {"interface": intf()}})
    post = snap({"R1": {"interface": intf(Gi9={"oper_status": "up"})}})
    rs = rules({"name": "err", "feature": "interface", "select": "*", "field": "in_errors",
                "operator": "delta", "max": 10},
               {"name": "speed", "feature": "interface", "select": "*", "field": "speed",
                "operator": "greater_than", "value": 1, "optional": True},
               {"name": "no speed", "feature": "interface", "select": "*", "field": "speed",
                "operator": "not_exists"})
    res = {(r.check, r.path): r for r in evaluate_rules(rs, post, pre)}
    gi9 = res[("err", "Gi9.in_errors")]
    assert gi9.status is R.PARTIAL and "not present in POST" in gi9.message
    assert res[("err", "Gi1.in_errors")].status is R.PASS
    assert res[("speed", "Gi1.speed")].status is R.SKIP
    assert res[("no speed", "Gi1.speed")].status is R.PASS
    post = snap({"R1": {"interface": intf(Gi9={"in_errors": 1})}})
    res = {(r.check, r.path): r for r in evaluate_rules(rs, post, pre)}
    assert "not present in PRE" in res[("err", "Gi9.in_errors")].message


def test_shipped_examples_validate_the_mock_lab(tmp_path: Path) -> None:
    ex = LAB_DIR.parent / "change"
    load_rules(ex / "rules.yaml")
    load_expected(ex / "expected.yaml")
    base = ["-o", str(tmp_path), "--change", "CHG12345", "-f", "interface", "platform"]
    assert main(["pre", "-t", MOCK_TB, *base]) == 0
    assert main(["post", "-t", MOCK_TB_AFTER, *base, "-r", str(ex / "rules.yaml"),
                 "-e", str(ex / "expected.yaml")]) == 0

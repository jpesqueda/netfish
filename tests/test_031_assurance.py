"""0.3.1 assurance: identity verification, semantic comparison, counter deltas, policy.

Unit tests use inline models; the end-to-end test uses the synthetic enterprise
lab (``examples/lab``, hand-written outputs - not a real device).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from netfish.assurance.identity import (
    DeviceIdentityRecord,
    IdentityPolicy,
    IdentityStatus,
    verify_identity,
)
from netfish.discovery.models import Confidence, DiscoveryResult, DiscoveryStatus
from netfish.semantic import AssurancePolicy, PolicyError, SemanticStatus, counter_deltas
from netfish.semantic.rules import RULES, Context
from netfish.semantic.uptime import uptime_seconds
from netfish.snapshot import compare, take_snapshot
from netfish.status import ExitCode
from netfish.testbed import load as load_testbed

LAB = Path(__file__).resolve().parents[1] / "examples" / "lab"
S = SemanticStatus


# --------------------------------------------------------------------------- #
# Discovery confidence
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(("status", "verified", "expected"), [
    (DiscoveryStatus.SUCCESS, True, Confidence.HIGH),
    (DiscoveryStatus.PROVIDED, True, Confidence.HIGH),
    (DiscoveryStatus.PROVIDED, False, Confidence.MEDIUM),
    (DiscoveryStatus.CACHED, False, Confidence.MEDIUM),
    (DiscoveryStatus.UNVERIFIED, False, Confidence.LOW),
    (DiscoveryStatus.DETECTION_ERROR, False, Confidence.UNKNOWN),
    (DiscoveryStatus.CONNECTION_ERROR, False, Confidence.UNKNOWN),
])
def test_discovery_confidence(status: DiscoveryStatus, verified: bool,
                              expected: Confidence) -> None:
    res = DiscoveryResult("R1", "192.0.2.1", status=status, verified=verified,
                          platform=None if expected is Confidence.UNKNOWN else "iosxe")
    assert res.confidence is expected
    assert res.summary()["confidence"] == expected.value


# --------------------------------------------------------------------------- #
# Identity
# --------------------------------------------------------------------------- #
def ident(**kw: Any) -> DeviceIdentityRecord:
    base: dict[str, Any] = {"device": "SW1", "vendor": "cisco", "platform": "iosxe",
                            "model": "C9300-48P", "hostname": "SW1",
                            "management_ip": "192.0.2.21"}
    base.update(kw)
    stack = base.pop("stack_serials", {})
    rec = DeviceIdentityRecord(**base)
    rec.stack_serials.update(stack)
    return rec


def test_identity_verified_by_serial_with_hostname_change() -> None:
    chk = verify_identity(ident(serial="FOC1"), ident(serial="FOC1", hostname="SW1-NEW"))
    assert chk.status is IdentityStatus.VERIFIED
    assert [f.code for f in chk.findings] == ["hostname_changed"]
    assert not chk.blocking


def test_identity_stack_switchover_is_still_verified() -> None:
    stack = {"1": "FOC1", "2": "FOC2"}
    chk = verify_identity(ident(serial="FOC1", stack_serials=stack),
                          ident(serial="FOC2", stack_serials=stack))
    assert chk.status is IdentityStatus.VERIFIED
    assert [f.code for f in chk.findings] == ["active_member_changed"]


def test_identity_stack_member_change_is_mismatch_unless_allowed() -> None:
    a = ident(serial="FOC1", stack_serials={"1": "FOC1", "2": "FOC2"})
    b = ident(serial="FOC1", stack_serials={"1": "FOC1", "2": "FOC9"})
    chk = verify_identity(a, b)
    assert chk.status is IdentityStatus.MISMATCH and chk.blocking
    pol = IdentityPolicy.from_dict({"allow": {"stack_member_changed": ["SW*"]}})
    allowed = verify_identity(a, b, policy=pol)
    # allowed, but never reported as verified
    assert allowed.status is IdentityStatus.MISMATCH and allowed.accepted_by_policy
    assert not allowed.blocking


def test_identity_hardware_replaced_and_other_device() -> None:
    rma = verify_identity(ident(serial="FOC1"), ident(serial="FOC7"))
    assert rma.status is IdentityStatus.MISMATCH
    assert {f.code for f in rma.findings} == {"hardware_replaced"}
    other = verify_identity(ident(serial="FOC1"), ident(serial="JPE5", model="N9K-C93180YC-EX",
                                                        platform="nxos"))
    codes = {f.code for f in other.findings}
    assert "other_device" in codes and "platform_changed" in codes


def test_identity_partial_and_unverified() -> None:
    part = verify_identity(ident(serial="FOC1"), ident())
    assert part.status is IdentityStatus.PARTIALLY_VERIFIED
    none = verify_identity(DeviceIdentityRecord("SW1"), DeviceIdentityRecord("SW1"))
    assert none.status is IdentityStatus.UNVERIFIED


def test_identity_policy_rejects_unknown_codes() -> None:
    with pytest.raises(ValueError):
        IdentityPolicy.from_dict({"allow": {"bogus": ["*"]}})


# --------------------------------------------------------------------------- #
# Counter delta engine
# --------------------------------------------------------------------------- #
POL = AssurancePolicy()


def rows(pre: dict[str, Any], post: dict[str, Any], **kw: Any) -> dict[str, Any]:
    kw.setdefault("elapsed", 100.0)
    kw.setdefault("rebooted", False)
    out = counter_deltas("SW1", {"Gi1": pre}, {"Gi1": post}, policy=kw.pop("policy", POL), **kw)
    return {r.counter: r for r in out}


def test_counter_delta_threshold_and_rate() -> None:
    r = rows({"in_crc": 10, "in_pkts": 1000}, {"in_crc": 15, "in_pkts": 3000})
    assert r["in_crc"].delta == 5 and r["in_crc"].result == "WARNING"
    assert r["in_pkts"].result == "INFO" and r["in_pkts"].rate == pytest.approx(20.0)
    ok = rows({"in_crc": 10}, {"in_crc": 10})
    assert ok["in_crc"].result == "PASS"


def test_counter_decrease_is_never_an_improvement() -> None:
    r = rows({"in_crc": 50}, {"in_crc": 0})
    assert r["in_crc"].result == "UNVERIFIED" and r["in_crc"].condition == "RESET"
    big = rows({"in_pkts": 2 ** 32 - 10}, {"in_pkts": 5})
    assert big["in_pkts"].condition == "ROLLOVER?" and big["in_pkts"].delta is None


def test_counter_reset_by_reboot_or_clear() -> None:
    r = rows({"in_crc": 50}, {"in_crc": 3}, rebooted=True)
    assert r["in_crc"].condition == "REBOOT" and r["in_crc"].result == "WARNING"
    cleared = rows({"in_crc": 50, "last_clearing": "never"},
                   {"in_crc": 0, "last_clearing": "00:10:00"})
    assert cleared["in_crc"].condition == "RESET"
    assert cleared["in_crc"].result == "UNVERIFIED"


def test_counter_missing_and_units() -> None:
    r = rows({"in_crc": 1, "out_drops": 2}, {"in_crc": "1k"})
    assert r["out_drops"].condition == "MISSING" and r["out_drops"].result == "UNVERIFIED"
    assert r["in_crc"].condition == "UNITS"
    gone = counter_deltas("SW1", {"Gi1": {"in_crc": 1}}, {}, elapsed=1, rebooted=False,
                          policy=POL)
    assert gone[0].result == "UNVERIFIED"


def test_counter_policy_overrides(tmp_path: Path) -> None:
    f = tmp_path / "policy.yaml"
    f.write_text("counters:\n  thresholds:\n    in_pkts: {max_rate: 5, severity: FAIL}\n"
                 "  interfaces:\n    'Gi*':\n      in_crc: {max_delta: 100}\n"
                 "  ignore_interfaces: ['Vlan*']\n")
    pol = AssurancePolicy.load(f)
    r = rows({"in_crc": 0, "in_pkts": 0}, {"in_crc": 50, "in_pkts": 1000}, policy=pol)
    assert r["in_crc"].result == "PASS"           # per-interface override
    assert r["in_pkts"].result == "FAIL"          # 10/s > 5/s
    nort = rows({"in_pkts": 0}, {"in_pkts": 1}, policy=pol, elapsed=None)
    assert nort["in_pkts"].result == "UNVERIFIED"  # a rate needs the elapsed time
    assert counter_deltas("SW1", {"Vlan1": {"in_crc": 0}}, {"Vlan1": {"in_crc": 9}},
                          elapsed=1, rebooted=False, policy=pol) == []


def test_policy_validation(tmp_path: Path) -> None:
    with pytest.raises(PolicyError):
        AssurancePolicy.from_dict({"bogus": 1})
    with pytest.raises(PolicyError):
        AssurancePolicy.from_dict({"counters": {"thresholds": {"x": {"max_delta": -1}}}})
    with pytest.raises(PolicyError):
        AssurancePolicy.from_dict({"semantic": {"thresholds": {"nope": 1}}})


@pytest.mark.parametrize(("text", "seconds"), [
    ("12 weeks, 3 days, 4 hours, 15 minutes", 7532100), ("12w3d", 7516800),
    ("3 day(s), 4 hour(s), 5 minute(s), 6 second(s)", 273906),
    ("2 days, 04:15:00", 188100), ("never", None), (None, None)])
def test_uptime_seconds(text: Any, seconds: int | None) -> None:
    assert uptime_seconds(text) == seconds


# --------------------------------------------------------------------------- #
# Semantic rules
# --------------------------------------------------------------------------- #
CTX = Context(AssurancePolicy(), elapsed=600)


def statuses(feature: str, pre: Any, post: Any, ctx: Context = CTX) -> list[tuple[str, S]]:
    return [(f.rule, f.status) for f in RULES[feature](feature, pre, post, ctx)]


def test_interface_down_vs_admin_down() -> None:
    up = {"Gi1": {"enabled": True, "oper_status": "up"}}
    assert statuses("interface", up, {"Gi1": {"enabled": True, "oper_status": "down"}}) == \
        [("interface_down", S.FAIL)]
    admin = statuses("interface", up, {"Gi1": {"enabled": False, "oper_status": "down"}})
    assert ("interface_down", S.CHANGE) in admin
    assert all(st is not S.FAIL for _, st in admin)


def test_reload_detection_respects_policy() -> None:
    pre = {"uptime": "12 weeks, 1 day"}
    post = {"uptime": "5 minutes"}
    assert ("reload", S.WARNING) in statuses("platform", pre, post)
    strict = Context(AssurancePolicy.from_dict({"reload_expected": False}), 600)
    assert ("reload", S.FAIL) in statuses("platform", pre, post, strict)
    planned = Context(AssurancePolicy.from_dict({"reload_expected": True}), 600)
    assert ("reload", S.CHANGE) in statuses("platform", pre, post, planned)
    assert statuses("platform", pre, {"uptime": "12 weeks, 1 day, 10 minutes"}) == []


def test_neighbor_loss_severity_depends_on_capabilities() -> None:
    pre = {"Te1|DIST1": {"capabilities": ["Router", "Switch"]},
           "Gi3|SEP1": {"capabilities": ["Host", "Phone"]}}
    got = dict((f.object, f.status) for f in RULES["cdp"]("cdp", pre, {}, CTX))
    assert got == {"Te1|DIST1": S.FAIL, "Gi3|SEP1": S.WARNING}
    pol = Context(AssurancePolicy.from_dict({"semantic": {"ignore": ["cdp:*|SEP*"]}}), 1)
    assert [f.object for f in RULES["cdp"]("cdp", pre, {}, pol)] == ["Te1|DIST1"]


def test_population_fluctuation_vs_drop() -> None:
    assert statuses("mac_table", {"total": 100}, {"total": 90}) == \
        [("population_fluctuation", S.PASS)]
    assert statuses("mac_table", {"total": 100}, {"total": 50}) == [("population_drop", S.WARNING)]


@pytest.mark.parametrize(("feature", "pre", "post", "expected"), [
    ("etherchannel", {"Po1": {"status": "up", "members": {"Te1": {"bundled": True}}}},
     {"Po1": {"status": "up", "members": {"Te1": {"bundled": False, "flags": "s"}}}},
     ("member_unbundled", S.FAIL)),
    ("stp", {"vlans": {"V10": {"root_mac": "a", "root_priority": 1}}},
     {"vlans": {"V10": {"root_mac": "b", "root_priority": 1}}}, ("root_bridge", S.WARNING)),
    ("environment", {"power_supplies": {"1A": {"state": "OK", "ok": True}}},
     {"power_supplies": {"1A": {"state": "Bad", "ok": False}}}, ("env_failed", S.FAIL)),
    ("ospf", {"default": {"interfaces": {"Gi1": {"neighbors": {"2.2.2.2": {"state": "full"}}}}}},
     {"default": {"interfaces": {"Gi1": {"neighbors": {"2.2.2.2": {"state": "init"}}}}}},
     ("adjacency_down", S.FAIL)),
    ("bgp", {"vrf": {"default": {"neighbors": {"10.0.0.2": {"state": "established"}}}}},
     {"vrf": {"default": {"neighbors": {}}}}, ("removed", S.FAIL)),
    ("vlan", {"120": {"name": "X", "state": "active"}}, {}, ("removed", S.FAIL)),
    ("ntp", {"synchronized": True}, {"synchronized": False}, ("ntp_unsync", S.FAIL)),
    ("transceiver", {"Te1": {"rx_power_dbm": {"value": -3.0}}},
     {"Te1": {"rx_power_dbm": {"value": -9.0, "flag": "low_warning"}}},
     ("optical_threshold", S.WARNING)),
    ("hsrp", {"Vl10:10": {"state": "Active"}}, {"Vl10:10": {"state": "Init"}},
     ("fhrp_state", S.FAIL)),
    ("dhcp_snooping", {"enabled": True}, {"enabled": False}, ("snooping_disabled", S.FAIL)),
    ("stack", {"members": {"1": {"state": "Ready"}, "2": {"state": "Ready"}}},
     {"members": {"1": {"state": "Ready"}}}, ("removed", S.FAIL)),
])
def test_rules(feature: str, pre: Any, post: Any, expected: tuple[str, S]) -> None:
    assert expected in statuses(feature, pre, post)


# --------------------------------------------------------------------------- #
# End to end: synthetic enterprise lab PRE/POST
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def lab_pair(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    root = tmp_path_factory.mktemp("lab")
    pre = take_snapshot(load_testbed(LAB / "testbed_enterprise.yaml"), profile="enterprise",
                        change_id="CHG-T", phase="pre")
    post = take_snapshot(load_testbed(LAB / "testbed_enterprise_after.yaml"),
                         profile="enterprise", change_id="CHG-T", phase="post")
    pre.save(root / "pre")
    post.save(root / "post")
    return root / "pre", root / "post"


def test_semantic_end_to_end(lab_pair: tuple[Path, Path]) -> None:
    rep = compare(*lab_pair, policy="activity")
    sem = rep.semantic
    assert sem is not None and rep.assurance_status == "FAIL"
    dev = sem.devices["ACC-SW1"]
    assert dev.identity["status"] == "VERIFIED"
    assert dev.features["etherchannel"].status is S.FAIL
    assert dev.features["environment"].status is S.FAIL
    assert dev.features["stp"].status is S.WARNING
    assert dev.features["interface_counters"].status is S.WARNING
    assert dev.features["mac_table"].status is S.PASS        # 60 -> 55 is normal
    assert dev.features["cdp"].status is S.PASS
    assert rep.to_dict()["semantic"]["devices"]["ACC-SW1"]["status"] == "FAIL"


def test_semantic_identical_states_pass(lab_pair: tuple[Path, Path], tmp_path: Path) -> None:
    again = take_snapshot(load_testbed(LAB / "testbed_enterprise.yaml"), profile="enterprise",
                          change_id="CHG-T", phase="post")
    again.save(tmp_path / "post")
    rep = compare(lab_pair[0], tmp_path / "post", policy="activity")
    assert rep.status.value == "PASS"
    assert rep.assurance_status == "PASS"
    assert rep.exit_code is ExitCode.OK


def test_semantic_escalates_exit_code_only(lab_pair: tuple[Path, Path]) -> None:
    # counters are excluded from the plain diff; the semantic engine still sees them
    rep = compare(*lab_pair, policy="activity", exclude=["*"])
    assert rep.assurance_status == "FAIL"
    assert rep.exit_code is ExitCode.FAILED


def test_policy_accepting_hardware_change(lab_pair: tuple[Path, Path]) -> None:
    pol = AssurancePolicy.from_dict({"reload_expected": True,
                                     "identity": {"allow": {"hardware_replaced": ["*"]}}})
    rep = compare(*lab_pair, policy="activity", assurance_policy=pol)
    assert rep.semantic.policy.reload_expected is True

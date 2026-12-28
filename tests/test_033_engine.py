"""0.3.3: classification, independent states, filters, credential profiles, discovery modes.

Everything runs on synthetic evidence (``netfish.topology.synthetic`` and inline strings).
No real device was contacted.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import pytest

from netfish.topology import classify as C
from netfish.topology import discovery as D
from netfish.topology import filters as F
from netfish.topology import picker
from netfish.topology.build import DeviceInput, build_topology
from netfish.topology.credentials import (
    CredentialError,
    CredentialProfiles,
    register_secret_provider,
)
from netfish.topology.models import DeviceNode, NetworkTopology
from netfish.topology.states import AccessStatus, access_from_capture
from netfish.topology.synthetic import Lab, campus, enterprise, scenario


# --------------------------------------------------------------------------- #
# Classification
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(("text", "category", "vendor"), [
    ("cisco C9300-48P", "switch", "Cisco"),
    ("cisco C9800-40-K9", "wireless-controller", "Cisco"),
    ("cisco C9120AXI-B", "access-point", "Cisco"),
    ("Cisco IP Phone 8845", "ip-phone", "Cisco"),
    ("cisco ISR4451-X/K9", "router", "Cisco"),
    ("cisco C8500-12X", "router", "Cisco"),
    ("N9K-C93180YC-FX", "switch", "Cisco"),
    ("Cisco Firepower 2130", "firewall", "Cisco"),
    ("BIG-IP i5800", "load-balancer", "F5"),
    ("Arista DCS-7050SX3-48YC8", "switch", "Arista"),
    ("FortiGate-100F", "firewall", "Fortinet"),
    ("PA-3220", "firewall", "Palo Alto Networks"),
])
def test_known_platforms(text: str, category: str, vendor: str) -> None:
    c = C.classify_text(text)
    assert (c.category, c.vendor) == (category, vendor)
    assert c.family and c.confidence in ("HIGH", "MEDIUM") and c.evidence


def test_unknown_stays_unknown_and_nothing_is_invented() -> None:
    c = C.classify_text("Acme FooBar 9")
    assert c.category == "unknown" and c.family is None and c.vendor is None
    assert c.confidence == "NONE"
    assert C.capability_category(["Host"]) is None  # "station only" is not a server


def test_a_hostname_never_classifies_alone() -> None:
    c = C.classify(C.Evidence(hostname="SITE1-AP-12"))
    assert c.category == "unknown" and "not used" in c.evidence[0]  # shown, not believed
    agrees = C.classify(C.Evidence(hostname="SITE1-RTR-1", capabilities=["Router"]))
    assert (agrees.category, agrees.confidence) == ("router", "MEDIUM")


def test_capabilities_classify_when_there_is_no_platform() -> None:
    assert C.classify(C.Evidence(capabilities=["Phone", "Host"])).category == "ip-phone"
    assert C.classify(C.Evidence(capabilities=["Router"])).category == "router"


def test_user_rules_and_manual_overrides(tmp_path: Path) -> None:
    f = tmp_path / "c.yaml"
    f.write_text("rules:\n- {pattern: 'Acme FB-\\d+', category: iot-device, family: Acme FB, "
                 "vendor: Acme}\ndevices:\n  DIST1: {category: router, family: Lab router}\n",
                 "utf-8")
    try:
        manual = C.load_rules(f)
        c = C.classify_text("Acme FB-12")
        assert (c.category, c.family, c.vendor) == ("iot-device", "Acme FB", "Acme")
        topo = build_topology(scenario("dual-homed"), overrides={"classification": manual})
        node = topo.nodes["DIST1"]
        assert node.category == "router" and node.family == "Lab router"
        assert node.classification_source == "manual"
    finally:
        C.reset_user_rules()
    assert C.classify_text("Acme FB-12").category == "unknown"
    f.write_text("rules:\n- {pattern: '([', category: switch}\n", "utf-8")
    with pytest.raises(ValueError):
        C.load_rules(f)
    f.write_text("nonsense: 1\n", "utf-8")
    with pytest.raises(ValueError):
        C.load_rules(f)


# --------------------------------------------------------------------------- #
# States
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(("status", "error", "expected"), [
    ("SUCCESS", None, "ACCESSIBLE"), ("PARTIAL", None, "ACCESSIBLE"),
    ("AUTHENTICATION_ERROR", "denied", "AUTH_FAILED"),
    ("TIMEOUT", "timed out", "CONNECTION_TIMEOUT"),
    ("CONNECTION_ERROR", "Connection refused", "CONNECTION_REFUSED"),
    ("CONNECTION_ERROR", "timed out", "CONNECTION_TIMEOUT"),
    ("CONNECTION_ERROR", "no route to host", "CONNECTION_FAILED"),
    ("DETECTION_ERROR", None, "UNSUPPORTED_PLATFORM"), (None, None, "CONNECTION_FAILED"),
])
def test_access_status_of_a_capture(status: str, error: str, expected: str) -> None:
    assert access_from_capture(status, error).value == expected


def test_failed_login_is_not_an_outage_and_never_a_pass() -> None:
    inputs = scenario("dual-homed")
    inputs = [i if i.name != "DIST2" else DeviceInput(
        "DIST2", collected=False, error="Authentication failed",
        connect_status="AUTHENTICATION_ERROR", identity=dict(i.identity)) for i in inputs]
    n = build_topology(inputs).nodes["DIST2"]
    assert n.access_status == "AUTH_FAILED" and n.collection_status == "FAILED"
    assert n.operational_status == "SEEN"  # its neighbors hear it: it is not down
    assert n.validation_status == "UNVERIFIED"
    assert n.discovery_status == "OBSERVED"


def test_states_of_neighbors_that_were_never_contacted() -> None:
    topo = build_topology(enterprise(0.1).inputs())
    phones = [n for n in topo.nodes.values() if n.category == "ip-phone"]
    assert phones
    for n in phones:
        assert n.collection_status == "NOT_COLLECTED"
        assert n.access_status in ("NOT_ATTEMPTED", "NO_MANAGEMENT_IP")
        assert n.validation_status == "UNVERIFIED" and n.operational_status == "SEEN"
    assert not any(n.validation_status == "PASS" for n in topo.nodes.values() if not n.verified)


# --------------------------------------------------------------------------- #
# Filters and views
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def small() -> NetworkTopology:
    return build_topology(enterprise(0.1).inputs())


def test_filter_conditions(small: NetworkTopology) -> None:
    n = next(x for x in small.nodes.values() if x.id == "CORE-01")
    assert F.matches(n, F.check_conditions({"category": ["switch"], "hostname": ["core-*"]}))
    assert not F.matches(n, F.check_conditions({"category": ["switch"], "hostname": ["acc-*"]}))
    assert F.matches(n, F.check_conditions({"subnet": ["10.255.0.0/16"]}))
    assert not F.matches(n, {})  # no conditions never means "everything"
    with pytest.raises(ValueError):
        F.check_conditions({"colour": ["red"]})
    with pytest.raises(ValueError):
        F.check_conditions({"subnet": ["10.0.0.0/99"]})


@pytest.mark.parametrize("name", sorted(F.PRESETS))
def test_every_preset_gives_a_consistent_subset(small: NetworkTopology, name: str) -> None:
    view = F.PRESETS[name]
    ids = F.view_ids(small, view)
    sub = F.subset(small, ids, lambda lk: F.view_link_ok(lk.kind, view))
    assert set(sub.nodes) == ids
    assert all(set(lk.devices) <= ids for lk in sub.links)
    if name == "infrastructure-only":
        assert not {n.category for n in sub.nodes.values()} & {"ip-phone", "access-point"}


# --------------------------------------------------------------------------- #
# Credential profiles
# --------------------------------------------------------------------------- #
PROFILES = {
    "credential_profiles": {
        "campus": {"username": "ops", "password": "%ENV{NF33_CAMPUS}"},
        "wan": {"username": "wan", "password": "%ENV{NF33_WAN}"},
        "closed": {"username": "x", "password": "%ENV{NF33_WAN}", "connection_allowed": False}},
    "assignments": [
        {"profile": "campus", "category": "switch"},
        {"profile": "wan", "scope": "10.9.0.0/16"},
        {"profile": "closed", "device": "FW1"}]}


def _node(name: str, **kw: Any) -> DeviceNode:
    n = DeviceNode(id=name, hostname=name)
    for k, v in kw.items():
        setattr(n, k, v)
    return n


def test_profiles_most_specific_assignment_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    p = CredentialProfiles.from_dict(PROFILES)
    sw = _node("A", category="switch", management_ip="10.1.0.1")
    assert p.profile_for(sw) == "campus"
    assert p.profile_for(_node("B", category="switch", management_ip="10.9.0.1")) == "wan"
    assert p.profile_for(_node("C", category="router", management_ip="10.1.0.2")) is None
    assert not p.allowed("closed")
    monkeypatch.delenv("NF33_CAMPUS", raising=False)
    with pytest.raises(CredentialError):
        p.resolve("campus")
    monkeypatch.setenv("NF33_CAMPUS", "s3cret-value")
    cred = CredentialProfiles.from_dict(PROFILES).resolve("campus")
    assert cred.username == "ops" and "s3cret-value" not in repr(cred)


def test_plaintext_passwords_are_refused() -> None:
    bad = {"credential_profiles": {"a": {"username": "u", "password": "hunter2"}}}
    with pytest.raises(Exception) as e:
        CredentialProfiles.from_dict(bad)
    assert "hunter2" not in str(e.value)


def test_external_secret_provider() -> None:
    register_secret_provider("NF33VAULT", lambda ref: f"from-vault:{ref}")
    p = CredentialProfiles.from_dict({"credential_profiles": {
        "a": {"username": "u", "password": "%NF33VAULT{net/core}"}}})
    assert p.resolve("a").password.get_secret_value() == "from-vault:net/core"
    with pytest.raises(ValueError):
        register_secret_provider("ENV", lambda ref: "")


# --------------------------------------------------------------------------- #
# Discovery modes
# --------------------------------------------------------------------------- #
class Collector:
    """Answers from a lab and records every address it was asked to log in to."""

    def __init__(self, lab: Lab, down: Iterable[str] = ()) -> None:
        self.inputs = {i.name: i for i in lab.inputs()}
        self.rounds: list[list[str]] = []
        self.down = set(down)

    def __call__(self, targets: Any, depth: int) -> list[DeviceInput]:
        self.rounds.append([t.name for t in targets])
        return [self.inputs[t.name] for t in targets if t.name not in self.down]

    @property
    def contacted(self) -> set[str]:
        return {n for r in self.rounds for n in r}


def _run(lab: Lab, seed: str, policy: D.DiscoveryPolicy, select: Any = None,
         down: Iterable[str] = ()) -> tuple[D.DiscoveryRun, Collector]:
    c = Collector(lab, down)
    return D.HybridDiscovery(c, policy, select=select).run([c.inputs[seed]]), c


def test_seed_only_contacts_nobody_else() -> None:
    run, c = _run(campus(3), "DIST1", D.DiscoveryPolicy())
    assert c.rounds == []
    assert len(run.topology.nodes) > 1  # the neighbors are drawn
    others = [n for n in run.topology.nodes.values() if n.id != "DIST1"]
    assert {n.access_status for n in others} <= {"NOT_ATTEMPTED", "NO_MANAGEMENT_IP"}


def test_recursive_stays_in_scope_and_survives_loops() -> None:
    lab = campus(4)
    run, c = _run(lab, "DIST1", D.DiscoveryPolicy("recursive", scopes=["10.255.0.0/16"],
                                                  max_depth=10))
    flat = [n for r in c.rounds for n in r]
    assert len(flat) == len(set(flat)) and "DIST1" not in flat  # nobody twice
    assert set(flat) == {n for n, d in lab.devices.items() if d["kind"] == "switch"} - {"DIST1"}
    assert run.topology.nodes["ACC1"].discovery_depth == 1
    out, c = _run(lab, "DIST1", D.DiscoveryPolicy("recursive", scopes=["192.0.2.0/24"]))
    assert c.rounds == []
    assert out.topology.nodes["ACC1"].access_status == "OUT_OF_SCOPE"


def test_recursive_limits_and_exclusions() -> None:
    lab = campus(6)
    run, c = _run(lab, "DIST1", D.DiscoveryPolicy(
        "recursive", scopes=["10.0.0.0/8"], max_depth=1, max_devices=4, exclude=["CORE*"]))
    assert len(c.contacted) == 3 and run.limits
    assert not any(n.startswith("CORE") for n in c.contacted)
    assert run.topology.nodes["CORE1"].access_status == "EXCLUDED_BY_POLICY"
    assert len(c.rounds) == 1


def test_recursive_never_logs_in_to_endpoints() -> None:
    lab = enterprise(0.1)
    run, c = _run(lab, "ACC-001", D.DiscoveryPolicy("recursive", scopes=["0.0.0.0/0"],
                                                    max_depth=5, max_devices=1000))
    cats = {run.topology.nodes[n].category for n in c.contacted}
    assert not cats & {"ip-phone", "access-point", "server", "unknown"}


def test_no_ssh_category_beats_an_explicit_choice() -> None:
    policy = D.DiscoveryPolicy("selective", no_ssh={"category": ["switch"]})
    run, c = _run(campus(2), "DIST1", policy, lambda topo, dec: sorted(dec))
    assert c.rounds == []
    assert run.topology.nodes["ACC1"].access_status == "EXCLUDED_BY_POLICY"


def test_selective_collects_exactly_the_selection() -> None:
    run, c = _run(campus(4), "DIST1", D.DiscoveryPolicy("selective"),
                  picker.from_options(names=["ACC2"]))
    assert c.contacted == {"ACC2"}
    assert run.topology.nodes["ACC2"].access_status == "ACCESSIBLE"
    assert run.topology.nodes["ACC1"].access_status == "NOT_ATTEMPTED"


def test_a_device_that_does_not_answer_keeps_its_evidence() -> None:
    run, _ = _run(campus(2), "DIST1", D.DiscoveryPolicy(
        "recursive", scopes=["10.0.0.0/8"]), down=["ACC1"])
    n = run.topology.nodes["ACC1"]
    assert n.collection_status == "FAILED" and n.access_status != "ACCESSIBLE"
    assert n.operational_status != "UP" and run.topology.links
    assert "ACC1" in run.rounds[1]["failed"]


def test_a_failing_round_does_not_lose_the_topology() -> None:
    def boom(targets: Any, depth: int) -> list[DeviceInput]:
        raise OSError("network is gone")

    seeds = [i for i in campus(2).inputs() if i.name == "DIST1"]
    said: list[str] = []
    run = D.HybridDiscovery(boom, D.DiscoveryPolicy("recursive", scopes=["10.0.0.0/8"]),
                            say=said.append).run(seeds)
    assert "ACC1" in run.topology.nodes and any("network is gone" in s for s in said)


def test_profiles_decide_who_is_collected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NF33_CAMPUS", "x")
    monkeypatch.delenv("NF33_WAN", raising=False)
    prof = CredentialProfiles.from_dict({**PROFILES, "assignments": [
        {"profile": "campus", "hostname": "ACC1"}, {"profile": "wan", "hostname": "ACC2"}]})
    policy = D.DiscoveryPolicy("recursive", scopes=["10.0.0.0/8"], credentials=prof,
                               default_credentials=False)
    run, c = _run(campus(3), "DIST1", policy)
    assert c.contacted == {"ACC1"}
    assert run.topology.nodes["ACC2"].access_status == "NO_CREDENTIALS"  # secret missing
    assert run.topology.nodes["ACC3"].access_status == "NO_CREDENTIALS"  # no profile


def test_discovery_files_are_safe_for_excel_and_have_no_empty_files(tmp_path: Path) -> None:
    lab = campus(2)
    run, _ = _run(lab, "DIST1", D.DiscoveryPolicy())
    run.topology.nodes["ACC1"].model = "=HYPERLINK(1)"
    files = D.write_files(run.topology, tmp_path, run)
    assert files and all(p.stat().st_size > 2 for p in files.values())
    text = "".join(p.read_text("utf-8-sig") for p in files.values() if p.suffix == ".csv")
    assert "'=HYPERLINK(1)" in text and ",=HYPERLINK" not in text


def test_bad_policy_mode() -> None:
    with pytest.raises(ValueError):
        D.DiscoveryPolicy("everything")


# --------------------------------------------------------------------------- #
# Selection menu
# --------------------------------------------------------------------------- #
def _decisions(topo: NetworkTopology) -> Mapping[str, D.Decision]:
    out = {}
    for n in topo.nodes.values():
        ok = n.category != "ip-phone"
        out[n.id] = D.Decision(ok, AccessStatus.NOT_ATTEMPTED if ok
                               else AccessStatus.EXCLUDED_BY_POLICY, "test")
    return out


def _pick(topo: NetworkTopology, *answers: str) -> list[str]:
    it = iter(answers)
    return picker.pick(topo, _decisions(topo), ask=lambda p: next(it), say=lambda t: None)


def test_picker(small: NetworkTopology) -> None:
    allowed = {n.id for n in small.nodes.values() if n.category != "ip-phone"}
    assert set(_pick(small, "1", "c")) == allowed
    assert _pick(small, "6") == []
    with pytest.raises(picker.Cancelled):
        _pick(small, "q")
    assert set(_pick(small, "3", "2", "c")) <= allowed
    routers = {n.id for n in small.nodes.values() if n.category == "router"}
    assert set(_pick(small, "3", "router", "3", "nothing-like-it", "c")) == routers
    assert len(_pick(small, "4", "catalyst 9500", "c")) == 2
    assert _pick(small, "c", "zz", "2", "99", "2", "17", "2", "1-3", "5", "2-3", "c") == [
        "AP-001"]  # 17 is a phone: not allowed; unknown options change nothing
    assert picker.parse_ids("1-3, 5", 5) == [1, 2, 3, 5]
    with pytest.raises(ValueError):
        picker.parse_ids("9", 5)


def test_topology_json_has_no_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NF33_CAMPUS", "Sup3rS3cret!")
    prof = CredentialProfiles.from_dict(PROFILES)
    run, _ = _run(campus(2), "DIST1", D.DiscoveryPolicy(
        "recursive", scopes=["10.0.0.0/8"], credentials=prof))
    assert "Sup3rS3cret!" not in json.dumps([run.topology.to_dict(), run.plan, run.rounds],
                                            default=str)

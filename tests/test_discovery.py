"""0.3.0 phase 2: device discovery, identity, capabilities, cache and inventory export."""

from __future__ import annotations

import csv
import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml

from netfish import load_testbed
from netfish.capabilities import CapabilityState, detect_capabilities, hardware_family
from netfish.cli import main
from netfish.cli_discovery import _targets
from netfish.discovery import (
    Credentials,
    DiscoveryCache,
    DiscoveryEngine,
    DiscoveryStatus,
    Target,
    build_identity,
    device_names,
    fingerprint,
    write_discovery,
)
from netfish.discovery.models import DiscoveryResult
from netfish.discovery.platforms import DRIVER_TO_PLATFORM, platform_for_driver
from netfish.inventory import read_records, validate
from netfish.profiles import Profile
from netfish.snapshot import Snapshot, take_snapshot
from netfish.status import CaptureStatus, ExitCode

FIX = Path(__file__).parent / "fixtures" / "discovery"
S = CapabilityState
D = DiscoveryStatus

LAB = {  # device name -> (address, fixture dir)
    "ACCESS-SW01": ("192.0.2.12", "c9300_stack"),
    "DIST-SW01": ("192.0.2.11", "c9407r"),
    "CORE-SW01": ("192.0.2.10", "c9500_svl"),
    "DC-NX01": ("198.51.100.10", "n9k_93180"),
    "DC-SPINE01": ("198.51.100.11", "n9k_9508"),
    "WAN-RTR01": ("192.0.2.1", "isr4331"),
    "ARISTA01": ("192.0.2.20", "eos_7050"),
    "LB01": ("192.0.2.30", "f5_bigip"),
    "MYSTERY": ("192.0.2.50", "unknown"),
}


def tb_dict(names: list[str] | None = None, *, os: str = "auto",
            extra: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    devices = {}
    for name in names or list(LAB):
        addr, fixture = LAB[name]
        settings = {"outputs_dir": str(FIX / fixture), **(extra or {}).get(name, {})}
        devices[name] = {"os": os, "connections": {"cli": {
            "protocol": "mock", "ip": addr, "settings": settings}}}
    return {"testbed": {"name": "disc"}, "devices": devices}


def write_tb(path: Path, **kw: Any) -> Path:
    path.write_text(yaml.safe_dump(tb_dict(**kw)), encoding="utf-8")
    return path


def engine(**kw: Any) -> DiscoveryEngine:
    kw.setdefault("use_cache", False)
    return DiscoveryEngine(Credentials("admin", "pw"), **kw)


def discover_lab(names: list[str] | None = None, **kw: Any) -> dict[str, DiscoveryResult]:
    tb = load_testbed(tb_dict(names, extra=kw.pop("extra", None)))
    res = engine(**kw).run(_targets(list(tb)))
    return {r.name: r for r in res}


# --------------------------------------------------------------------------- #
# Fingerprints, normalization, identity, families
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(("fixture", "platform"), [
    ("c9300_stack/show_version.txt", "iosxe"), ("c9407r/show_version.txt", "iosxe"),
    ("n9k_93180/show_version.txt", "nxos"), ("isr4331/show_version.txt", "iosxe"),
    ("eos_7050/show_version.txt", "eos"), ("f5_bigip/show_sys_version.txt", "f5"),
    ("ios_2960x/show_version.txt", "ios"),
])
def test_fingerprints(fixture: str, platform: str) -> None:
    res = fingerprint((FIX / fixture).read_text("utf-8"))
    assert res.platform == platform and res.conclusive
    assert res.best is not None and res.best.evidence


def test_unknown_output_is_not_conclusive() -> None:
    assert fingerprint((FIX / "unknown/show_version.txt").read_text()).platform is None
    assert not fingerprint("").conclusive


def test_driver_normalization_uses_real_netmiko_names() -> None:
    assert platform_for_driver("cisco_xe") == "iosxe"
    assert platform_for_driver("cisco_ios") == "ios"
    assert platform_for_driver("fortinet") == "fortios"
    assert platform_for_driver("nope") is None
    pytest.importorskip("netmiko")
    from netmiko.ssh_dispatcher import CLASS_MAPPER

    assert set(DRIVER_TO_PLATFORM) <= set(CLASS_MAPPER)


def test_identity_has_provenance_and_never_invents() -> None:
    out = (FIX / "n9k_93180/show_version.txt").read_text()
    ident = build_identity("nxos", {"show version": out}, host="198.51.100.10", port=22,
                           driver="cisco_nxos")
    assert (ident.hostname, ident.model, ident.family) == ("DC-NX01", "N9K-C93180YC-FX",
                                                           "Nexus 9300")
    assert ident.software_version == "10.3(5)" and ident.serial_number == "FDO23450ABC"
    assert ident.provenance["serial_number"] == "show version"
    assert ident.provenance["vendor"] == "platform registry"
    assert ident.virtual is False
    f5 = build_identity("f5", {"show sys version": (FIX / "f5_bigip/show_sys_version.txt"
                                                     ).read_text()}, host="192.0.2.30")
    assert f5.serial_number is None and f5.hostname is None  # not printed: not guessed
    assert build_identity(None, {}, host="x").platform is None


def test_hardware_families() -> None:
    assert hardware_family("C9300-48P") == "Catalyst 9300"
    assert hardware_family("C9407R") == "Catalyst 9400"
    assert hardware_family("WS-C3850-24T") == "Catalyst 3850"
    assert hardware_family("N9K-C93180YC-FX") == "Nexus 9300"
    assert hardware_family("N9K-C9508") == "Nexus 9500"
    assert hardware_family("N7K-C7010") == "Nexus 7000"
    assert hardware_family("ISR4331/K9") == "ISR"
    assert hardware_family("C8300-1N1S-6T") == "Catalyst 8000"
    assert hardware_family("C8000V") == "Catalyst 8000V"
    assert hardware_family("DCS-7050TX-64-R") == "Arista 7000"
    assert hardware_family("something else") is None
    csr = build_identity("iosxe", {"show version": (
        Path(__file__).parent / "fixtures/iosxe/show_version/golden_01/input.txt").read_text()},
        host="x")
    assert csr.family == "CSR 1000V" and csr.virtual is True


# --------------------------------------------------------------------------- #
# Engine over the mock lab
# --------------------------------------------------------------------------- #
def test_discovery_over_mock_lab() -> None:
    res = discover_lab()
    plats = {n: r.platform for n, r in res.items()}
    assert plats == {"ACCESS-SW01": "iosxe", "DIST-SW01": "iosxe", "CORE-SW01": "iosxe",
                     "DC-NX01": "nxos", "DC-SPINE01": "nxos", "WAN-RTR01": "iosxe",
                     "ARISTA01": "eos", "LB01": "f5", "MYSTERY": None}
    assert res["MYSTERY"].status is D.DETECTION_ERROR and not res["MYSTERY"].ok
    acc = res["ACCESS-SW01"]
    assert acc.status is D.SUCCESS and acc.method == "cli" and acc.driver == "cisco_xe"
    assert acc.identity is not None and acc.identity.stack_members == 2
    assert any(e["source"] == "cli" for e in acc.evidence)


def caps(r: DiscoveryResult) -> dict[str, S]:
    return {k: S(v["state"]) for k, v in r.capabilities.items()}


def test_capabilities_are_evidence_based() -> None:
    res = discover_lab()
    acc, dist, core = caps(res["ACCESS-SW01"]), caps(res["DIST-SW01"]), caps(res["CORE-SW01"])
    assert acc["stackwise"] is S.ENABLED and acc["poe"] is S.ENABLED
    assert acc["lacp"] is S.ENABLED and acc["etherchannel"] is S.ENABLED
    assert acc["stackwise_virtual"] is S.UNSUPPORTED  # "% Invalid input"
    assert acc["hsrp"] is S.NOT_CONFIGURED and acc["vrf"] is S.ENABLED
    assert acc["aaa"] is S.ENABLED and acc["tacacs"] is S.ENABLED
    # absent from the global "show ip protocols" is not proof (VRF instances): UNKNOWN
    assert acc["ospf"] is S.UNKNOWN and acc["vpc"] is S.UNSUPPORTED
    assert acc["modular_hardware"] is S.UNSUPPORTED
    assert dist["modular_hardware"] is S.ENABLED and dist["redundancy"] is S.ENABLED
    assert dist["stackwise"] is S.UNSUPPORTED  # hardware: a 9400 does not stack
    assert dist["ospf"] is S.ENABLED and dist["bgp"] is S.ENABLED
    assert core["stackwise_virtual"] is S.ENABLED
    # a command the mock does not know raises: DETECTION_FAILED, never NOT_CONFIGURED
    assert core["poe"] is S.DETECTION_FAILED
    nx, spine = caps(res["DC-NX01"]), caps(res["DC-SPINE01"])
    assert nx["vpc"] is S.ENABLED and nx["vxlan"] is S.ENABLED and nx["ospf"] is S.ENABLED
    assert spine["vpc"] is S.DISABLED and spine["vxlan"] is S.DISABLED  # not every Nexus
    assert spine["modular_hardware"] is S.ENABLED
    lb, ar = caps(res["LB01"]), caps(res["ARISTA01"])
    assert lb["ltm"] is S.ENABLED and lb["gslb"] is S.NOT_CONFIGURED  # not every BIG-IP
    assert ar["mlag"] is S.DISABLED
    assert caps(res["WAN-RTR01"])["stackwise"] is S.UNSUPPORTED


def test_capability_engine_without_commands_and_auth_rejection() -> None:
    base = detect_capabilities("nxos", None)
    assert base["vpc"].state is S.SUPPORTED and base["vpc"].level == "software"
    assert base["stackwise"].state is S.UNSUPPORTED
    assert detect_capabilities(None) == {}
    got = detect_capabilities("nxos", None, run=lambda c: "% Authorization failed.")
    assert got["vpc"].state is S.DETECTION_FAILED  # refused for us, not unsupported


def test_authentication_failure_is_reported() -> None:
    res = discover_lab(["ACCESS-SW01"], extra={"ACCESS-SW01": {"fail_auth": True}})
    assert res["ACCESS-SW01"].status is D.AUTHENTICATION_ERROR
    res = discover_lab(["ACCESS-SW01"], extra={"ACCESS-SW01": {"fail_timeout": True}})
    assert res["ACCESS-SW01"].status is D.TIMEOUT


# --------------------------------------------------------------------------- #
# SSHDetect verification
# --------------------------------------------------------------------------- #
class NetmikoAuthenticationException(Exception):
    pass


class FakeSSHDetect:
    answers: dict[str, Any] = {}
    calls: list[dict[str, Any]] = []

    def __init__(self, **kw: Any) -> None:
        FakeSSHDetect.calls.append(kw)
        self.answer = self.answers[kw["host"]]
        if isinstance(self.answer, Exception):
            raise self.answer
        self.potential_matches = {self.answer: 95, "cisco_xe": 50} if self.answer else {}
        self.connection = type("C", (), {"disconnect": lambda self: None})()

    def autodetect(self) -> str | None:
        return self.answer  # type: ignore[no-any-return]


def mock_factory(opened: list[tuple[str, str | None]], fail: set[str] = frozenset()
                 ) -> Any:  # type: ignore[assignment]
    by_addr = {addr: (name, fx) for name, (addr, fx) in LAB.items()}

    def factory(target: Target, driver: str | None, creds: Credentials) -> Any:
        opened.append((target.host, driver))
        if target.host in fail:
            raise ConnectionError("refused")
        name, fixture = by_addr[target.host]
        tb = load_testbed({"devices": {name: {"os": "unknown", "connections": {"cli": {
            "protocol": "mock", "settings": {"outputs_dir": str(FIX / fixture)}}}}}})
        dev = tb[name]
        dev.connect()
        return dev
    return factory


def ssh_engine(answers: dict[str, Any], opened: list[Any], **kw: Any) -> DiscoveryEngine:
    FakeSSHDetect.answers = answers
    FakeSSHDetect.calls = []
    return engine(detector=FakeSSHDetect, session_factory=mock_factory(opened, kw.pop(
        "fail", set())), **kw)


def target(name: str) -> Target:
    return Target(name, LAB[name][0])


def test_sshdetect_is_verified_and_refined() -> None:
    opened: list[Any] = []
    eng = ssh_engine({"192.0.2.12": "cisco_ios"}, opened)
    r = eng.discover(target("ACCESS-SW01"))
    assert r.platform == "iosxe" and r.method == "sshdetect+cli"  # cisco_ios -> iosxe
    assert r.driver == "cisco_xe" and r.alternatives["cisco_xe"] == 50
    assert opened == [("192.0.2.12", "cisco_ios")]  # one verification session
    assert FakeSSHDetect.calls[0]["device_type"] == "autodetect"


def test_sshdetect_conflict_trusts_the_device_output() -> None:
    eng = ssh_engine({"192.0.2.12": "cisco_nxos"}, [])
    r = eng.discover(target("ACCESS-SW01"))
    assert r.platform == "iosxe" and r.method == "cli"
    assert any("SSHDetect suggested" in w for w in r.warnings)


def test_sshdetect_auth_error_stops_without_retrying() -> None:
    opened: list[Any] = []
    eng = ssh_engine({"192.0.2.12": NetmikoAuthenticationException("bad creds")}, opened)
    r = eng.discover(target("ACCESS-SW01"))
    assert r.status is D.AUTHENTICATION_ERROR and opened == []


def test_sshdetect_unverified_when_session_fails() -> None:
    eng = ssh_engine({"192.0.2.12": "cisco_xe"}, [], fail={"192.0.2.12"})
    r = eng.resolve(target("ACCESS-SW01"))
    assert r.status is D.UNVERIFIED and r.platform == "iosxe" and r.ok
    assert any("verification" in w for w in r.warnings)


def test_no_sshdetect_match_falls_back_to_generic_session() -> None:
    opened: list[Any] = []
    eng = ssh_engine({"198.51.100.10": None}, opened)
    r = eng.resolve(target("DC-NX01"))
    assert r.platform == "nxos" and opened == [("198.51.100.10", "generic")]
    eng = ssh_engine({"192.0.2.50": None}, [])
    assert eng.resolve(target("MYSTERY")).status is D.DETECTION_ERROR


def test_explicit_platform_wins_and_mismatch_is_flagged() -> None:
    opened: list[Any] = []
    eng = ssh_engine({}, opened, platform="iosxe")
    r = eng.resolve(target("ACCESS-SW01"))
    assert r.status is D.PROVIDED and r.method == "user" and opened == []
    r = eng.discover(Target("DC-NX01", LAB["DC-NX01"][0], platform="iosxe"))
    assert r.status is D.DETECTION_ERROR and "mismatch" in (r.error or "")
    assert not FakeSSHDetect.calls  # never detected over an explicit platform


# --------------------------------------------------------------------------- #
# Cache
# --------------------------------------------------------------------------- #
def test_cache_hit_avoids_detection_and_stores_no_secret(tmp_path: Path) -> None:
    cache = DiscoveryCache(tmp_path / "c.json")
    opened: list[Any] = []
    eng = ssh_engine({"192.0.2.12": "cisco_ios"}, opened, cache=cache, use_cache=True)
    first = eng.discover(target("ACCESS-SW01"))
    assert first.status is D.SUCCESS
    text = (tmp_path / "c.json").read_text("utf-8")
    assert "pw" not in json.loads(text)["entries"]["192.0.2.12:22"].values()
    assert "password" not in text
    opened.clear()
    FakeSSHDetect.calls = []
    again = eng.resolve(target("ACCESS-SW01"))
    assert again.status is D.CACHED and again.platform == "iosxe" and opened == []
    assert again.capabilities["stackwise"]["state"] == "ENABLED"
    refresh = ssh_engine({"192.0.2.12": "cisco_ios"}, [], cache=cache, use_cache=True,
                         refresh=True)
    assert refresh.resolve(target("ACCESS-SW01")).status is D.SUCCESS
    assert FakeSSHDetect.calls


def test_cache_expiry_and_identity_change(tmp_path: Path) -> None:
    cache = DiscoveryCache(tmp_path / "c.json", ttl=timedelta(seconds=-1))
    eng = ssh_engine({"192.0.2.12": "cisco_xe"}, [], cache=cache, use_cache=True)
    eng.discover(target("ACCESS-SW01"))
    assert cache.get("192.0.2.12") is None  # already expired
    assert cache.get("192.0.2.12", include_expired=True) is not None
    cache = DiscoveryCache(tmp_path / "d.json")
    eng = ssh_engine({"192.0.2.12": "cisco_xe"}, [], cache=cache, use_cache=True)
    eng.discover(target("ACCESS-SW01"))
    data = json.loads((tmp_path / "d.json").read_text())
    data["entries"]["192.0.2.12:22"]["serial_number"] = "OLD-SERIAL"
    (tmp_path / "d.json").write_text(json.dumps(data))
    cache2 = DiscoveryCache(tmp_path / "d.json")
    eng = ssh_engine({"192.0.2.12": "cisco_xe"}, [], cache=cache2, use_cache=True)
    r = eng.discover(target("ACCESS-SW01"))
    assert any("identity changed" in w for w in r.warnings)
    assert any("cache entry replaced" in w for w in r.warnings)
    assert cache2.get("192.0.2.12").data["serial_number"] == "FOC2301X0AB"  # type: ignore
    assert cache2.clear() == 1 and cache2.entries() == []


def test_cached_driver_failure_invalidates_and_redetects(tmp_path: Path) -> None:
    cache = DiscoveryCache(tmp_path / "c.json")
    ssh_engine({"192.0.2.12": "cisco_xe"}, [], cache=cache, use_cache=True).discover(
        target("ACCESS-SW01"))
    opened: list[Any] = []
    calls = {"n": 0}
    base = mock_factory(opened)

    def flaky(t: Target, driver: str | None, creds: Credentials) -> Any:
        calls["n"] += 1
        if calls["n"] == 1:
            raise ConnectionError("driver no longer works")
        return base(t, driver, creds)

    FakeSSHDetect.answers = {"192.0.2.12": "cisco_xe"}
    eng = engine(cache=cache, use_cache=True, detector=FakeSSHDetect, session_factory=flaky)
    r = eng.discover(target("ACCESS-SW01"))
    assert r.status is D.SUCCESS and r.method == "sshdetect+cli"


def test_corrupt_cache_is_discarded(tmp_path: Path) -> None:
    (tmp_path / "c.json").write_text("{nope", "utf-8")
    assert DiscoveryCache(tmp_path / "c.json").entries() == []


# --------------------------------------------------------------------------- #
# Inventory / testbed generation
# --------------------------------------------------------------------------- #
def test_duplicate_hostnames_do_not_overwrite() -> None:
    a = DiscoveryResult("10.0.0.1", "10.0.0.1", status=D.SUCCESS, platform="iosxe")
    b = DiscoveryResult("10.0.0.2", "10.0.0.2", status=D.SUCCESS, platform="iosxe")
    c = DiscoveryResult("10.0.0.3", "10.0.0.3", status=D.SUCCESS, platform="iosxe")
    for r in (a, b):
        r.identity = build_identity("iosxe", {}, host=r.host)
        r.identity.hostname = "SW"
    c.identity = build_identity("iosxe", {}, host=c.host)
    c.identity.hostname = "UNIQUE"
    assert device_names([a, b, c]) == {0: "SW_10.0.0.1", 1: "SW_10.0.0.2", 2: "UNIQUE"}


def test_write_discovery_outputs_are_reusable_and_secret_free(tmp_path: Path) -> None:
    res = list(discover_lab().values())
    files = write_discovery(res, tmp_path / "Discovery", username="admin")
    rows = list(csv.DictReader(files["Inventory.csv"].open(encoding="utf-8")))
    by_name = {r["hostname"]: r for r in rows}
    assert by_name["CORE-SW01"]["model"] == "C9500-48Y4C"
    assert by_name["CORE-SW01"]["status"] == "SUCCESS"
    assert by_name["MYSTERY"]["platform"] == "" and by_name["MYSTERY"]["status"] == \
        "DETECTION_ERROR"
    recs = validate(read_records(files["Inventory.csv"]), require_platform=False)
    assert {r.name: r.platform for r in recs}["DC-NX01"] == "nxos"
    tb_text = files["testbed.yaml"].read_text("utf-8")
    assert "%ENV{NETFISH_PASSWORD}" in tb_text and "pw" not in tb_text.split()
    tb = load_testbed(files["testbed.yaml"])
    assert "MYSTERY" not in [d.name for d in tb] and tb["DC-NX01"].os == "nxos"
    raw = (tmp_path / "Discovery/RAW/ACCESS-SW01").glob("show_running*")
    assert "s3cr3tc0mm" not in next(raw).read_text("utf-8")  # RAW evidence is redacted
    capsj = json.loads(files["Capabilities.json"].read_text("utf-8"))
    assert capsj["DC-NX01"]["capabilities"]["vpc"]["state"] == "ENABLED"
    from netfish.discovery.export import testbed_yaml
    assert "%KEYRING{netfish:admin}" in testbed_yaml(res, username="admin",
                                                     secret_source="keyring")
    with pytest.raises(ValueError):
        testbed_yaml(res, username="a", secret_source="plain")  # type: ignore[arg-type]


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def test_cli_discover_and_inventory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                    capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("NETFISH_CACHE_DIR", str(tmp_path / "cache"))
    tb = write_tb(tmp_path / "tb.yaml")
    out = tmp_path / "Disc"
    code = main(["discover", "-t", str(tb), "-o", str(out)])
    assert code == ExitCode.INCOMPLETE  # MYSTERY was not identified
    text = capsys.readouterr().out
    assert "CORE-SW01" in text and "IOS-XE" in text and "DETECTION_ERROR" in text
    assert (out / "Inventory.csv").is_file() and (out / "discovery.log").is_file()
    assert main(["discover", "-t", str(tb), "-o", str(out), "-d", "CORE-SW01"]) == 0
    assert main(["inventory", "list"]) == 0
    assert "C9500-48Y4C" in capsys.readouterr().out
    assert main(["inventory", "show", "192.0.2.10"]) == 0
    assert '"platform": "iosxe"' in capsys.readouterr().out
    assert main(["inventory", "show", "203.0.113.9"]) == ExitCode.INVALID_INPUT
    assert main(["inventory", "clear-cache"]) == ExitCode.INVALID_INPUT  # no TTY, no --yes
    assert main(["inventory", "clear-cache", "--yes"]) == 0
    assert main(["discover", "-ho", "x", "-t", str(tb)]) == ExitCode.INVALID_INPUT


def test_pre_without_platform_detects_and_never_assumes(tmp_path: Path,
                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NETFISH_CACHE_DIR", str(tmp_path / "cache"))
    tb = write_tb(tmp_path / "tb.yaml", names=["CORE-SW01", "DC-NX01", "MYSTERY"])
    base = ["-o", str(tmp_path), "--change", "CHG1", "-t", str(tb), "-f", "platform"]
    assert main(["pre", *base]) == ExitCode.COLLECTION_FAILED
    snap = Snapshot.load(tmp_path / "CHG1" / "Pre_Checks")
    recs = snap.records()
    assert recs["CORE-SW01"].os == "iosxe" and recs["DC-NX01"].os == "nxos"
    assert recs["MYSTERY"].connect_status is CaptureStatus.DETECTION_ERROR
    assert recs["MYSTERY"].os == "unknown"
    assert snap.features["CORE-SW01"]["platform"]["model"] == "C9500-48Y4C"
    assert snap.discovery["CORE-SW01"]["method"] == "cli"
    assert snap.discovery["MYSTERY"]["status"] == "DETECTION_ERROR"
    # POST reuses the PRE platforms (no cache, no detection needed)
    assert main(["post", *base, "--no-cache", "-d", "CORE-SW01", "DC-NX01",
                 "--timestamp"]) == 0
    post = Snapshot.load(sorted((tmp_path / "CHG1").glob("Post_Checks*"))[-1])
    assert post.discovery["DC-NX01"]["method"] == "pre-snapshot"


def test_dry_run_without_platform_does_not_connect(tmp_path: Path,
                                                   capsys: pytest.CaptureFixture[str]) -> None:
    hosts = tmp_path / "hosts.txt"
    hosts.write_text("192.0.2.10\n", "utf-8")
    assert main(["pre", "-hf", str(hosts), "-u", "admin", "--dry-run", "-o",
                 str(tmp_path)]) == 0
    assert "auto" in capsys.readouterr().out


# --------------------------------------------------------------------------- #
# Smart command selection
# --------------------------------------------------------------------------- #
def test_smart_command_selection_by_capability() -> None:
    prof = Profile(name="smart", commands={
        "iosxe": [{"command": "show switch", "requires": ["stackwise"]},
                  {"command": "show stackwise-virtual", "requires": ["stackwise_virtual"]},
                  {"command": "show version", "models": ["C9300*"]}],
        "nxos": [{"command": "show feature", "requires": ["vpc"]},
                 {"command": "show version", "families": ["Nexus 9300"]}]}).check()
    assert prof.needs_capabilities
    tb = load_testbed(tb_dict(["ACCESS-SW01", "DC-SPINE01", "CORE-SW01"], os="unknown"))
    for dev, os in (("ACCESS-SW01", "iosxe"), ("DC-SPINE01", "nxos"), ("CORE-SW01", "iosxe")):
        tb[dev].os = os
    snap = take_snapshot(tb, profile=prof)
    acc, spine = snap.captures["ACCESS-SW01"], snap.captures["DC-SPINE01"]
    assert acc.commands["show switch"].ok  # stackwise ENABLED -> runs
    assert "show stackwise-virtual" not in acc.commands  # UNSUPPORTED -> not applicable
    assert any("not applicable: capability stackwise_virtual" in s for s in acc.skipped)
    assert "show feature" not in spine.commands  # vpc DISABLED
    assert any("capability vpc is DISABLED" in s for s in spine.skipped)
    assert any("model unknown" in s or "family unknown" in s for s in spine.skipped)
    assert snap.capabilities["DC-SPINE01"]["vpc"]["state"] == "DISABLED"
    core = snap.captures["CORE-SW01"]
    # show switch is not recorded for CORE-SW01: stackwise unknown -> run as optional,
    # the mock has no output -> skipped as an optional rejection, never PASS-by-omission
    assert "show switch" not in core.commands
    assert any("show switch" in s for s in core.skipped)


def test_unknown_capability_in_profile_is_rejected() -> None:
    from netfish.profiles import ProfileError

    with pytest.raises(ProfileError, match="unknown capability"):
        Profile(name="x", commands={"iosxe": [{"command": "show x", "requires": ["warp"]}]}
                ).check()


def test_verified_families_are_backed_by_fixtures() -> None:
    from netfish.capabilities import VERIFIED_FAMILIES
    from netfish.discovery import build_identity, fingerprint

    seen: set[str] = set()
    for d in FIX.iterdir():
        if not d.is_dir():
            continue
        outputs = {p.stem.replace("_", " "): p.read_text("utf-8") for p in d.glob("*.txt")}
        version = next((v for k, v in outputs.items() if "version" in k), "")
        best = fingerprint(version).best
        if best is None:
            continue
        ident = build_identity(best.platform, outputs, host="192.0.2.1")
        if ident.family:
            seen.add(ident.family)
    assert seen >= VERIFIED_FAMILIES, VERIFIED_FAMILIES - seen


@pytest.mark.parametrize(("banner", "vendor"), [
    ("SSH-2.0-Cisco-1.25", "Cisco"), ("SSH-2.0-ROSSSH", "MikroTik"),
    ("SSH-2.0-HUAWEI-1.5", "Huawei"), ("SSH-2.0-FortiSSH_8.0", "Fortinet"),
    ("SSH-2.0-OpenSSH_8.9", None),
])
def test_ssh_banner_is_only_a_vendor_hint(banner: str, vendor: str | None) -> None:
    from netfish.discovery.fingerprint import ssh_banner_hint

    assert ssh_banner_hint(banner + "\r\n") == (vendor, banner)

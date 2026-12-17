"""0.3.2: hybrid parser engine, normalization, structured comparison and custom
commands mode.

All device outputs are synthetic: they come from the hand-written offline lab
(``examples/lab/mocks*``) or are inline strings below. None of them is a capture
from real hardware, so these tests prove parsing logic and workflows, not support
on a given model or software release.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from netfish import normalize as N
from netfish.assurance.commands import CommandPolicy, CommandPolicyError
from netfish.cli import main
from netfish.collection.status import ParseStatus
from netfish.config_tree import compare_config, parse_config
from netfish.genie_compat import genie_available
from netfish.genie_derived import get_engine
from netfish.parsing.registry import get_parser_registry
from netfish.parsing.schemas import compatible, field_policy, get_catalog, normalize_result
from netfish.parsing.selector import DEFAULT_ORDER, ParserSelector, ntc_available
from netfish.rawnorm import normalize_raw
from netfish.snapshot import Snapshot

LAB = Path(__file__).resolve().parents[1] / "examples" / "lab"
MOCKS = LAB / "mocks" / "ACC-SW1"


def mock(command: str, after: bool = False) -> str:
    base = LAB / ("mocks_after" if after else "mocks") / "ACC-SW1"
    return (base / (command.replace(" ", "_") + ".txt")).read_text("utf-8")


# --------------------------------------------------------------------------- #
# Normalizers
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(("fn", "value", "expected"), [
    (N.interface_name, "Gi1/0/1", "GigabitEthernet1/0/1"),
    (N.interface_name, "Twe1/1/1", "TwentyFiveGigE1/1/1"),
    (N.interface_name, "Po10", "Port-channel10"),
    (N.interface_name, "GigabitEthernet1/0/1", "GigabitEthernet1/0/1"),
    (N.mac_address, "aabb.ccdd.eeff", "aa:bb:cc:dd:ee:ff"),
    (N.mac_address, "AA-BB-CC-DD-EE-FF", "aa:bb:cc:dd:ee:ff"),
    (N.vlan_id, "10", 10),
    (N.boolean, "yes", True),
    (N.boolean, "disabled", False),
    (N.oper_state, "connected", "up"),
    (N.oper_state, "notconnect", "down"),
    (N.number, "1,234", 1234),
    (N.speed_mbps, "a-1000", 1000),
    (N.speed_mbps, "10G", 10000),
    (N.temperature_c, "45 Celsius", 45),
    (N.temperature_c, "212 F", 100),
    (N.speed_mbps, "auto", "auto"),
    (N.memory_bytes, "512K", 524288),
    (N.memory_bytes, "1.5 GB", 1610612736),
    (N.duration_seconds, "1d02h", 93600),
    (N.duration_seconds, "00:07:00", 420),
    (N.duration_seconds, "12 weeks, 3 days, 4 hours", 12 * 604800 + 3 * 86400 + 4 * 3600),
    (N.duration_seconds, "never", "never"),
    (N.ip_address, " 10.0.0.1 ", "10.0.0.1"),
    (N.lower, "UP", "up"),
    (N.text, "  a  ", "a"),
])
def test_normalizers(fn: Any, value: Any, expected: Any) -> None:
    assert fn(value) == expected


def test_normalizers_keep_missing_distinct_from_zero() -> None:
    for fn in N.NORMALIZERS.values():
        assert fn(None) is None
    assert N.number("0") == 0


# --------------------------------------------------------------------------- #
# Genie-derived native parsers (synthetic lab outputs)
# --------------------------------------------------------------------------- #
GENIE_DERIVED = [
    ("show lacp internal", "interfaces"),
    ("show lacp neighbor", "interfaces"),
    ("show interfaces link", "interfaces"),
    ("show interfaces counters", "interfaces"),
    ("show ntp associations", "peer"),
    ("show switch stack-ports summary", "stackports"),
    ("show license summary", "license_usage"),
]


@pytest.mark.parametrize(("command", "top"), GENIE_DERIVED)
def test_genie_derived_parsers_parse_lab_outputs(command: str, top: str) -> None:
    eng = get_engine()
    data = eng.parse("iosxe", command, mock(command))
    assert data.get(top), command


def test_genie_derived_parsers_carry_attribution() -> None:
    reg = get_parser_registry()
    infos = [i for i in reg.entries(include_ntc=False) if i.backend == "genie_native"]
    assert infos, "genie-derived parsers registered"
    for info in infos:
        assert info.license == "Apache-2.0"
        prov = info.provenance or {}
        assert "genieparser" in json.dumps(prov)
    pkg = Path(get_engine.__code__.co_filename).parent
    assert (pkg / "NOTICE").is_file()
    assert "Apache License" in (pkg / "LICENSE-genieparser.txt").read_text("utf-8")


DEVICE_TRACKING_POLICIES = """\
Target               Type  Policy               Feature         Target range
Gi1/0/10             PORT  DT-ACCESS            Device-tracking  vlan all
Gi1/0/10             PORT  SG-ACCESS            Source guard     vlan all
vlan 20              VLAN  DT-PROGRAMMATIC      Device-tracking  vlan all
"""  # synthetic


def test_device_tracking_policies_synthetic() -> None:
    out = ParserSelector().parse("iosxe", "show device-tracking policies",
                                 "\n" + DEVICE_TRACKING_POLICIES)
    assert out.status is ParseStatus.PARSED and out.backend == "genie_native"
    pol = out.data["policies"]
    assert pol[2] == {"target": "Gi1/0/10", "policy_type": "PORT", "policy_name": "SG-ACCESS",
                      "feature": "Source guard", "tgt_range": "vlan all"}
    assert pol[3]["target"] == "vlan 20"


def test_lacp_internal_values() -> None:
    data = get_engine().parse("iosxe", "show lacp internal", mock("show lacp internal"))
    assert isinstance(data, dict)
    flat = json.dumps(data)
    assert "GigabitEthernet" in flat or "Gi" in flat


# --------------------------------------------------------------------------- #
# Selector: order, statuses, empty output, aliases
# --------------------------------------------------------------------------- #
def test_default_order_is_hybrid() -> None:
    assert DEFAULT_ORDER == ("user", "native", "genie_native", "plugin", "ntc", "genie")


def test_selector_uses_genie_derived_when_no_native() -> None:
    out = ParserSelector().parse("iosxe", "show lacp internal", mock("show lacp internal"))
    assert out.status is ParseStatus.PARSED
    assert out.backend == "genie_native"
    assert out.provenance and "genieparser" in json.dumps(out.provenance)
    assert out.schema


def test_selector_cli_error_is_unsupported() -> None:
    out = ParserSelector().parse("iosxe", "show lacp internal",
                                 "% Invalid input detected at '^' marker.\n")
    assert out.status is ParseStatus.UNSUPPORTED


def test_selector_running_config_is_raw_only() -> None:
    out = ParserSelector().parse("iosxe", "show running-config", "hostname X\n")
    assert out.status is ParseStatus.RAW_ONLY


def test_selector_garbage_is_not_valid_empty() -> None:
    out = ParserSelector().parse("iosxe", "show clock", "data\n")
    assert out.status is not ParseStatus.VALID_EMPTY
    assert out.status is not ParseStatus.PARSED


def test_selector_order_override_and_unknown_candidate() -> None:
    sel = ParserSelector(order=["native"])
    out = sel.parse("iosxe", "show lacp internal", mock("show lacp internal"))
    assert out.status is ParseStatus.NO_PARSER
    with pytest.raises(ValueError):
        ParserSelector(order=["magic"])


def test_selector_alias_spelling() -> None:
    out = ParserSelector().parse("iosxe", "show interface link", mock("show interfaces link"))
    assert out.status is ParseStatus.PARSED


# --------------------------------------------------------------------------- #
# Schema catalog and compatibility
# --------------------------------------------------------------------------- #
def test_catalog_has_core_commands() -> None:
    cat = get_catalog()
    for cmd in ("show interfaces status", "show version", "show lacp internal",
                "show ntp associations", "show cdp neighbors detail"):
        assert cat.lookup("iosxe", cmd) is not None, cmd


def test_normalization_compatible_same_schema_across_runs() -> None:
    sel = ParserSelector()
    a = sel.parse("iosxe", "show lacp internal", mock("show lacp internal"))
    b = sel.parse("iosxe", "show lacp internal", mock("show lacp internal", after=True))
    na = normalize_result("iosxe", "show lacp internal", a.parser, a.data)
    nb = normalize_result("iosxe", "show lacp internal", b.parser, b.data)
    ok, why = compatible(na, nb)
    assert ok, why
    assert na.objects


def test_generic_schema_is_bound_to_parser() -> None:
    na = normalize_result("iosxe", "show foo", "native:x.A", {"rows": [{"a": "1"}]})
    nb = normalize_result("iosxe", "show foo", "ntc:y", {"rows": [{"a": "1"}]})
    ok, why = compatible(na, nb)
    assert not ok and why


def test_field_policy_heuristics() -> None:
    assert field_policy(None, "in_errors") == "error_counter"
    assert field_policy(None, "uptime") == "uptime"


# --------------------------------------------------------------------------- #
# RAW normalization
# --------------------------------------------------------------------------- #
def test_raw_normalization_is_conservative() -> None:
    raw = ("SW1#show clock\r\n\x1b[1m12:00:00 UTC\x1b[0m   \r\n --More-- \x08\x08\x08"
           "\x08\x08\x08\x08\x08\x08\x08next line\r\nSW1#")
    out = normalize_raw(raw, command="show clock")
    assert "\x1b" not in out and "\r" not in out and "--More--" not in out
    assert "SW1#" not in out
    assert "12:00:00 UTC" in out and "next line" in out


# --------------------------------------------------------------------------- #
# Hierarchical running-config
# --------------------------------------------------------------------------- #
CFG_A = """hostname SW1
enable secret 9 $9$abcdefg
interface GigabitEthernet1/0/1
 description uplink
 switchport mode trunk
!
ip access-list extended WEB
 10 permit tcp any any eq 443
 20 permit tcp any any eq 80
!
"""
CFG_B = CFG_A.replace(" 10 permit tcp any any eq 443\n 20 permit tcp any any eq 80",
                      " 20 permit tcp any any eq 80\n 10 permit tcp any any eq 443") \
             .replace("description uplink", "description core-uplink")


def test_config_tree_sections_and_secret_masking() -> None:
    tree = parse_config(CFG_A)
    assert any(k.startswith("interface GigabitEthernet1/0/1") for k in tree)
    blob = json.dumps({k: v.lines for k, v in tree.items()})
    assert "$9$abcdefg" not in blob


def test_config_compare_detects_acl_reorder_and_interface_change() -> None:
    diffs = {d.key: d for d in compare_config(CFG_A, CFG_B)}
    acl = next(d for k, d in diffs.items() if "WEB" in k)
    assert acl.reordered
    intf = next(d for k, d in diffs.items() if "GigabitEthernet1/0/1" in k)
    assert intf.change == "modified"


# --------------------------------------------------------------------------- #
# Command policy
# --------------------------------------------------------------------------- #
def test_command_policy_validation() -> None:
    pol = CommandPolicy.from_dict({"error_counter_threshold": 5,
                                   "ignore": ["show clock:*:time"]})
    assert pol.error_counter_threshold == 5
    with pytest.raises(CommandPolicyError):
        CommandPolicy.from_dict({"unknown_key": 1})


# --------------------------------------------------------------------------- #
# User-defined parsers
# --------------------------------------------------------------------------- #
def _user_dir(tmp: Path, kind: str = "regex") -> Path:
    d = tmp / "parsers"
    d.mkdir()
    if kind == "regex":
        (d / "p.yaml").write_text(
            "parsers:\n"
            "  - id: widgets\n"
            "    command: show widgets\n"
            "    platforms: [iosxe]\n"
            "    type: regex\n"
            "    record: '^(?P<name>\\S+)\\s+(?P<count>\\d+)$'\n"
            "    types: {count: int}\n"
            "    primary_key: [name]\n", "utf-8")
    else:
        (d / "mod.py").write_text(
            "class P:\n    def parse(self, output):\n        return {'lines': output.split()}\n",
            "utf-8")
        (d / "p.yaml").write_text(
            "parsers:\n  - id: py\n    command: show widgets\n    type: python\n"
            "    module: mod.py\n    class: P\n", "utf-8")
    return d


def test_user_regex_parser(tmp_path: Path) -> None:
    from netfish.parsing.user import load_directory

    parsers, errors = load_directory(_user_dir(tmp_path))
    assert not errors
    assert parsers[0].parse("a 1\nb 2\n") == {"rows": [{"name": "a", "count": 1},
                                                        {"name": "b", "count": 2}]}


def test_user_python_parser_requires_trust(tmp_path: Path) -> None:
    from netfish.parsing.user import load_directory

    d = _user_dir(tmp_path, "python")
    ps, errors = load_directory(d)
    assert not ps and errors and "trust" in errors[0].lower()
    ps, errors = load_directory(d, trusted_python=True)
    assert not errors
    assert ps[0].parse("x y") == {"lines": ["x", "y"]}


def test_user_parser_rejects_config_commands(tmp_path: Path) -> None:
    from netfish.parsing.user import load_directory

    d = tmp_path / "bad"
    d.mkdir()
    (d / "p.yaml").write_text("parsers:\n  - id: x\n    command: configure terminal\n"
                              "    type: regex\n    record: '(?P<a>.*)'\n", "utf-8")
    ps, errors = load_directory(d)
    assert not ps and "read-only" in errors[0]


def test_user_parser_wins_in_selector(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from netfish.parsing import user

    monkeypatch.setenv("NETFISH_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("NETFISH_PARSER_DIRS", str(_user_dir(tmp_path)))
    user.reset()
    try:
        out = ParserSelector().parse("iosxe", "show widgets", "a 1\n")
        assert out.status is ParseStatus.PARSED
        assert out.backend == "user"
    finally:
        monkeypatch.delenv("NETFISH_PARSER_DIRS")
        user.reset()


# --------------------------------------------------------------------------- #
# Parser registry and CLI
# --------------------------------------------------------------------------- #
def test_registry_find_orders_by_selector() -> None:
    found = get_parser_registry().find("iosxe", "show lacp internal")
    assert found and found[0].backend == "genie_native"


def test_cli_parser_list_and_find(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["parser", "list", "--os", "iosxe", "--backend", "genie_native"]) == 0
    out = capsys.readouterr().out
    assert "show lacp internal" in out
    assert main(["parser", "find", "--os", "iosxe", "-c", "show ntp associations"]) == 0


def test_cli_parser_test_hybrid(tmp_path: Path) -> None:
    f = tmp_path / "out.txt"
    f.write_text(mock("show ntp associations"), "utf-8")
    assert main(["parser", "test", "--os", "iosxe", "-c", "show ntp associations",
                 "--raw", str(f)]) == 0


def test_cli_parser_coverage_theoretical(tmp_path: Path,
                                          capsys: pytest.CaptureFixture[str]) -> None:
    cf = tmp_path / "c.txt"
    cf.write_text("show lacp internal\nshow running-config\nshow version\n"
                  "show ip protocols\nconfigure terminal\n", "utf-8")
    js = tmp_path / "cov.json"
    assert main(["parser", "coverage", "--os", "iosxe", "-cf", str(cf),
                 "--json", str(js)]) in (0, 1)
    data = json.loads(js.read_text("utf-8"))
    cls = {r["command"]: r["classification"] for r in data["commands"]}
    assert cls == {"show lacp internal": "GENIE_DERIVED", "show running-config": "RAW_ONLY",
                   "show version": "NATIVE",
                   "show ip protocols": "GENIE_OPTIONAL" if genie_available() else "NO_PARSER",
                   "configure terminal": "REJECTED"}
    # running-config (RAW evidence by design) and the rejected command are excluded
    assert data["coverage"] == (100.0 if genie_available() else round(100 * 2 / 3, 1))


# --------------------------------------------------------------------------- #
# End to end: custom commands mode, post --pre, structured comparison, reparse
# --------------------------------------------------------------------------- #
COMMANDS = ["show version", "show interfaces status", "show interfaces counters errors",
            "show etherchannel summary", "show lacp internal", "show environment all",
            "show ntp associations", "show clock", "show ip protocols",
            "show running-config"]


@pytest.fixture(scope="module")
def lab_run(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    tmp = tmp_path_factory.mktemp("lab032")
    cf = tmp / "commands.txt"
    cf.write_text("\n".join(COMMANDS) + "\n", "utf-8")
    out = tmp / "out"
    pre_code = main(["pre", "-t", str(LAB / "testbed_enterprise.yaml"), "-cf", str(cf),
                     "-o", str(out), "--no-progress"])
    pre_dir = out / "Pre_Checks"
    post_code = main(["post", "-t", str(LAB / "testbed_enterprise_after.yaml"), "-cf", str(cf),
                      "-o", str(out), "--no-progress", "--compare", "--report", "json,html"])
    return {"tmp": tmp, "out": out, "pre_dir": pre_dir, "pre_code": pre_code,
            "post_code": post_code, "cf": cf}


def test_custom_mode_collects_only_requested_commands(lab_run: dict[str, Any]) -> None:
    assert lab_run["pre_code"] == 0
    snap = Snapshot.load(lab_run["pre_dir"])
    # no default features are planned; models only come from the commands' own evidence
    assert snap.plans["ACC-SW1"]["features"] == []
    assert all(m.get("auto") for m in snap.models["ACC-SW1"].values())
    assert set(snap.commands["ACC-SW1"]) == set(COMMANDS)


def test_snapshot_never_contains_passwords(lab_run: dict[str, Any]) -> None:
    for p in lab_run["out"].rglob("*.json"):
        text = p.read_text("utf-8", errors="replace")
        assert "$9$" not in text or "***" in text


def test_structured_comparison_detects_failures(lab_run: dict[str, Any]) -> None:
    assert lab_run["post_code"] == 1
    reports = list(lab_run["out"].rglob("*.json"))
    rep = next(json.loads(p.read_text("utf-8")) for p in reports
               if "command_comparison" in p.read_text("utf-8"))
    cc = rep.get("command_comparison") or rep["comparison"]["command_comparison"]
    by = {r["command"]: r for r in cc["results"]}
    assert by["show environment all"]["status"] in ("WARNING", "FAIL")
    assert by["show lacp internal"]["method"] == "STRUCTURED"
    assert by["show lacp internal"]["status"] in ("WARNING", "FAIL")
    if ParserSelector().available("iosxe", "show clock"):  # NTC or Genie installed:
        # structured, the clock is a dynamic field and is ignored
        assert by["show clock"]["status"] == "PASS"
    else:  # no parser: RAW fallback, a different clock is a CHANGE never verified
        assert by["show clock"]["method"] == "RAW"
        assert by["show clock"]["status"] == "CHANGE"
        assert by["show clock"]["validation_status"] == "UNVERIFIED"
    assert by["show version"]["status"] == "PASS"  # uptime moved forward: dynamic
    assert by["show running-config"]["method"] == "CONFIG"


def test_html_report_has_command_section_and_no_secrets(lab_run: dict[str, Any]) -> None:
    html = next(lab_run["out"].rglob("*.html")).read_text("utf-8")
    assert "cc-expand" in html and "PRE RAW" in html
    assert "<script>alert" not in html
    assert "$9$" not in html


def test_post_reuses_pre_without_hosts(lab_run: dict[str, Any], tmp_path: Path,
                                      monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    code = main(["post", "--pre", str(lab_run["pre_dir"]), "--no-progress", "--overwrite"])
    assert code in (0, 1)
    assert (lab_run["pre_dir"].parent / "Post_Checks").is_dir()


def test_offline_reparse_keeps_traceability(lab_run: dict[str, Any], tmp_path: Path) -> None:
    dest = tmp_path / "reparsed"
    assert main(["parser", "reparse", "-s", str(lab_run["pre_dir"]), "-o", str(dest)]) in (0, 1)
    snap = Snapshot.load(dest)
    info = snap.reparse_info
    assert info and info["source_snapshot"]
    assert "commands" in info and info["summary"]
    assert snap.commands["ACC-SW1"] == Snapshot.load(lab_run["pre_dir"]).commands["ACC-SW1"]


def test_ntc_presence_is_optional() -> None:
    # The suite runs with or without ntc-templates; nothing above depends on it.
    assert isinstance(ntc_available(), bool)


def test_command_section_escapes_device_content() -> None:
    from netfish.reports.html import _command_section

    evil = "<script>alert(1)</script>"
    report = {"command_comparison": {"status": "CHANGE", "counts": {"CHANGE": 1},
                                     "methods": {"RAW": 1}, "devices": {"SW1": "CHANGE"},
                                     "results": [{
        "device": "SW1", "command": "show widgets", "platform": "iosxe", "method": "RAW",
        "status": "CHANGE", "validation_status": "UNVERIFIED",
        "execution": {"pre": "SUCCESS", "post": "SUCCESS"},
        "parser": {"pre": {"status": "NO_PARSER"}, "post": {"status": "NO_PARSER"}},
        "objects": [], "raw_diff": [f"+ {evil}"], "reasons": [evil], "warnings": [],
        "pre_raw": evil, "post_raw": evil, "pre_parsed": None, "post_parsed": None,
        "backends": ["none"]}]}}
    html = "\n".join(_command_section(report))
    assert evil not in html
    assert "&lt;script&gt;" in html


def test_cli_parser_tools_register_schemas_and_json(tmp_path: Path,
                                                    monkeypatch: pytest.MonkeyPatch,
                                                    capsys: pytest.CaptureFixture[str]) -> None:
    from netfish.parsing import user

    monkeypatch.setenv("NETFISH_CONFIG_DIR", str(tmp_path / "cfg"))
    d = _user_dir(tmp_path)
    user.reset()
    try:
        assert main(["parser", "register", str(d)]) == 0
        assert main(["parser", "dirs"]) == 0
        assert str(d) in capsys.readouterr().out
        js = tmp_path / "reg.json"
        assert main(["parser", "list", "--os", "iosxe", "--json", str(js)]) == 0
        ids = [e["id"] for e in json.loads(js.read_text("utf-8"))]
        assert any(i.startswith("user:") for i in ids)
        assert any(i.startswith("genie_native:") for i in ids)
        assert main(["parser", "schemas"]) == 0
        assert "interfaces.status.v1" in capsys.readouterr().out
        assert main(["parser", "unregister", str(d)]) == 0
    finally:
        user.reset()


def test_cli_parser_test_without_parser_is_incomplete(tmp_path: Path) -> None:
    f = tmp_path / "o.txt"
    f.write_text("whatever\n", "utf-8")
    assert main(["parser", "test", "--os", "iosxe", "-c", "show widgets nobody-has",
                 "--raw", str(f)]) == 4


def test_cli_parser_coverage_snapshot(lab_run: dict[str, Any],
                                      capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["parser", "coverage", "--snapshot", str(lab_run["pre_dir"])]) in (0, 1, 4)
    out = capsys.readouterr().out
    assert "Parser coverage" in out and "eligible" in out

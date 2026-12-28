"""0.3.2 topology engine, cross-device assurance and diagram exporters.

Every scenario here is SYNTHETIC (netfish.topology.synthetic or the hand-written
mock lab in examples/lab): these tests prove the logic and the file formats, not
behaviour on real hardware. The VSDX checks are structural; opening the files in
Microsoft Visio is a manual step (docs/visio-export.md).
"""

from __future__ import annotations

import json
import re
import zipfile
from html import unescape
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from netfish.cli import main
from netfish.topology import layout
from netfish.topology.build import DeviceInput, build_topology
from netfish.topology.exporters import ExportError, export, parse_formats, redacted
from netfish.topology.exporters.common import DiagramOptions, clean_text, page_plan
from netfish.topology.exporters.visio import validate_vsdx
from netfish.topology.graph import adjacency, articulation_points_and_bridges
from netfish.topology.models import LinkStatus, NetworkTopology
from netfish.topology.roles import load_overrides
from netfish.topology.synthetic import SCENARIOS, Lab, campus, scenario, sized
from netfish.topology.validation import (
    RulesError,
    TopologyRules,
    exit_code,
    focus,
    validate,
)

LAB = Path(__file__).resolve().parents[1] / "examples" / "lab"


def built(name: str, rules: TopologyRules | None = None) -> tuple[NetworkTopology, dict]:
    topo = build_topology(scenario(name))
    return topo, validate(topo, rules)


def findings(result: dict, check: str) -> list[dict]:
    return [f for f in result["checks"] if f["check"] == check]


# --------------------------------------------------------------------------- #
# Scenarios
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("name", list(SCENARIOS))
def test_every_scenario_builds_without_duplicate_links(name: str) -> None:
    topo, result = built(name)
    ids = [lk.id for lk in topo.links]
    assert len(ids) == len(set(ids))
    pairs = [tuple(sorted([(lk.a.device, lk.a.interface), (lk.b.device, lk.b.interface)]))
             for lk in topo.physical_links()]
    assert len(pairs) == len(set(pairs)), "the same cable appears twice"
    assert result["status"] in ("PASS", "WARNING", "FAIL", "UNVERIFIED", "NOT_APPLICABLE")
    # serializes and reloads identically
    again = NetworkTopology.from_dict(json.loads(json.dumps(topo.to_dict(), default=str)))
    assert again.fingerprint() == topo.fingerprint()


def test_campus_links_are_confirmed_and_roles_detected() -> None:
    topo, result = built("campus")
    assert all(lk.status is LinkStatus.CONFIRMED for lk in topo.links)
    roles = {n.id: n.role for n in topo.nodes.values()}
    assert {roles[f"ACC{i}"] for i in range(1, 5)} == {"access"}
    assert roles["DIST1"] == roles["DIST2"] == "distribution"
    assert roles["CORE1"] == roles["CORE2"] == "core"
    assert all(n.role_evidence for n in topo.nodes.values())
    assert result["status"] == "PASS"
    assert all(r["device_redundancy"] == "REDUNDANT" for r in result["redundancy"])


def test_cda_three_tiers_and_port_channels_per_peer() -> None:
    topo, result = built("cda")
    assert sum(1 for n in topo.nodes.values() if n.role == "distribution") == 4
    pcs = [lk for lk in topo.logical_links() if lk.kind == "port-channel"]
    assert len(pcs) == 8 and all(len(lk.members) == 1 for lk in pcs)
    assert result["status"] == "PASS"


def test_dual_homed_access_is_device_redundant() -> None:
    _, result = built("dual-homed")
    red = {r["device"]: r for r in result["redundancy"]}
    assert red["ACC1"]["device_redundancy"] == "REDUNDANT"
    assert red["ACC1"]["physical_redundancy"] == "REDUNDANT"


def test_stack_members_and_links_to_one_device_are_not_device_redundancy() -> None:
    topo, result = built("stack")
    assert len(topo.nodes["ACC1"].stack_members) == 4
    red = {r["device"]: r for r in result["redundancy"]}["ACC1"]
    assert red["physical_redundancy"] == "REDUNDANT"
    assert red["device_redundancy"] == "NONE"  # two links to one switch
    assert "no device redundancy" in red["message"]


def test_multi_member_port_channel() -> None:
    topo, result = built("multi-member-po")
    po = next(lk for lk in topo.logical_links() if lk.kind == "port-channel")
    assert len(po.members) == 4
    bundle = next(b for b in result["port_channels"] if b["device"] == "ACC1")
    assert bundle["expected_members"] == bundle["active_members"] == 4
    assert bundle["redundancy"] == "REDUNDANT" and bundle["device_redundancy"] == "NONE"


def test_degraded_port_channel_is_warning_not_fail() -> None:
    _, result = built("degraded-redundancy")
    bundle = next(b for b in result["port_channels"] if b["device"] == "ACC1")
    assert (bundle["expected_members"], bundle["active_members"],
            bundle["failed_members"]) == (2, 1, 1)
    assert bundle["connectivity"] == "AVAILABLE" and bundle["redundancy"] == "DEGRADED"
    assert bundle["status"] == "WARNING"
    assert result["status"] == "WARNING"


def test_failed_uplink_with_explicit_redundancy_group() -> None:
    rules = TopologyRules.from_dict({"redundancy": {"groups": {"acc1": {
        "device": "ACC1", "interfaces": ["Te1/1/1", "Te1/1/2"], "min_up": 2}}}})
    _, result = built("failed-uplink", rules)
    grp = next(b for b in result["port_channels"] if b.get("group") == "acc1")
    assert grp["active_members"] == 1 and grp["failed_members"] == 1
    assert grp["status"] == "WARNING" and grp["connectivity"] == "AVAILABLE"
    # a link that is down is not seen by CDP: netfish does not invent it
    topo = build_topology(scenario("failed-uplink"))
    assert not any("DIST2" in lk.devices for lk in topo.links)


def test_stp_blocking_is_noted_as_normal() -> None:
    topo, result = built("stp-blocking")
    lk = next(lk for lk in topo.physical_links()
              if "ACC1" in lk.devices and "DIST2" in lk.devices)
    assert any("STP blocking" in n and "normal" in n for n in lk.notes)
    assert result["status"] == "PASS"


def test_trunk_vlan_mismatch_findings() -> None:
    _, result = built("trunk-vlan-mismatch")
    native = findings(result, "native_vlan")
    assert [f["status"] for f in native] == ["WARNING"]  # reported once, not per protocol
    allowed = findings(result, "allowed_vlans")
    assert allowed and allowed[0]["status"] == "WARNING" and "30" in allowed[0]["message"]


def test_mtu_mismatch_and_rule_override() -> None:
    _, result = built("mtu-mismatch")
    assert findings(result, "mtu")[0]["status"] == "WARNING"
    _, strict = built("mtu-mismatch", TopologyRules.from_dict({"checks": {"mtu": {
        "status": "FAIL"}}}))
    assert strict["status"] == "FAIL" and exit_code(strict) == 1
    _, off = built("mtu-mismatch", TopologyRules.from_dict({"checks": {"mtu": {
        "enabled": False}}}))
    assert not findings(off, "mtu")


def test_incomplete_discovery_is_unverified_not_pass() -> None:
    topo, result = built("incomplete-discovery")
    dist2 = topo.nodes["DIST2"]
    assert dist2.reachability == "NOT_COLLECTED" and dist2.device_type != "unknown"
    assert result["status"] == "UNVERIFIED" and exit_code(result) == 4
    red = {r["device"]: r for r in result["redundancy"]}
    assert red["DIST2"]["status"] == "UNVERIFIED"
    assert any(lk.status is LinkStatus.UNVERIFIED for lk in topo.links if "DIST2" in lk.devices)
    assert any("not collected" in w for w in topo.warnings)


def test_spine_leaf_roles_and_border_leaf() -> None:
    topo, _ = built("spine-leaf")
    roles = {n.id: n.role for n in topo.nodes.values()}
    assert roles["SPINE1"] == roles["SPINE2"] == "spine"
    assert roles["LEAF4"] == "border-leaf" and roles["LEAF1"] == "leaf"
    assert roles["FW1"] == "firewall"
    fw = next(lk for lk in topo.physical_links() if "FW1" in lk.devices)
    assert fw.status is LinkStatus.INFERRED  # FW1 did not report it; its description did
    assert layout.choose(topo) == "spine-leaf"


# --------------------------------------------------------------------------- #
# Correlation rules
# --------------------------------------------------------------------------- #
def _pair(report_b: bool = True) -> Lab:
    lab = Lab().device("A", "C9300-48P").device("B", "C9300-48P")
    lab.link("A", "TenGigabitEthernet1/1/1", "B", "TenGigabitEthernet1/1/1",
             report=(True, report_b))
    return lab


def test_one_sided_report_is_inferred_only_with_description_evidence() -> None:
    lab = _pair(report_b=False)
    topo = build_topology(lab.inputs())
    assert topo.physical_links()[0].status is LinkStatus.INFERRED
    lab.devices["B"]["features"]["interface_detail"]["TenGigabitEthernet1/1/1"][
        "description"] = "uplink"
    lab.devices["B"]["features"]["interface_status"]["Te1/1/1"]["name"] = "uplink"
    topo = build_topology(lab.inputs())
    lk = topo.physical_links()[0]
    assert lk.status is LinkStatus.UNVERIFIED and "did not report" in lk.notes[0]


def test_conflicting_neighbors_on_one_port() -> None:
    lab = Lab().device("A", "C9300-48P").device("B", "C9300-48P").device("C", "C9300-48P")
    lab.link("A", "TenGigabitEthernet1/1/1", "B", "TenGigabitEthernet1/1/1",
             report=(True, False))
    lab.link("A", "TenGigabitEthernet1/1/1", "C", "TenGigabitEthernet1/1/1",
             report=(True, False))
    topo = build_topology(lab.inputs())
    assert {lk.status for lk in topo.physical_links()} == {LinkStatus.CONFLICT}
    assert any("conflicting" in w for w in topo.warnings)


def test_same_hostname_different_address_is_not_merged() -> None:
    a = DeviceInput("SW1", os="iosxe", identity={"management_ip": "10.0.0.1"},
                    features={"platform": {"hostname": "SW1", "model": "C9300-48P"},
                              "interface_detail": {"GigabitEthernet0/0": {
                                  "ipv4": "10.0.0.1/24"}},
                              "cdp": {"1": {"device_id": "SW1", "local_interface":
                                            "Te1/1/1", "remote_interface": "Te1/1/2",
                                            "management_addresses": ["10.9.9.9"],
                                            "platform": "cisco C9300-48P"}}})
    topo = build_topology([a])
    assert len(topo.nodes) == 2  # the neighbor "SW1" at 10.9.9.9 is another device
    assert any("same hostname is not proof" in w for w in topo.warnings)


def test_mac_and_arp_tables_never_create_links() -> None:
    feats = {"platform": {"hostname": "A", "model": "C9300-48P"},
             "mac_table": {"10": {"0011.2233.4455": {"interface": "Gi1/0/1"}}},
             "arp": {"10.0.0.9": {"mac": "0011.2233.4455", "interface": "Vlan10"}}}
    topo = build_topology([DeviceInput("A", os="iosxe", features=feats)])
    assert topo.links == [] and list(topo.nodes) == ["A"]


def test_roles_file_overrides_detection(tmp_path: Path) -> None:
    f = tmp_path / "roles.yaml"
    f.write_text("devices:\n  CORE1: {role: distribution, site: HQ}\n"
                 "patterns:\n  'ACC*': {site: HQ, group: floor1}\n", "utf-8")
    topo = build_topology(campus(2).inputs(), overrides=load_overrides(f))
    assert topo.nodes["CORE1"].role == "distribution"
    assert topo.nodes["CORE1"].role_source == "user"
    assert topo.nodes["ACC1"].site == "HQ" and topo.nodes["ACC1"].group == "floor1"
    bad = tmp_path / "bad.yaml"
    bad.write_text("devices:\n  X: {role: kingpin}\n", "utf-8")
    with pytest.raises(ValueError, match="unknown role"):
        load_overrides(bad)


def test_rules_file_rejects_unknown_keys() -> None:
    with pytest.raises(RulesError):
        TopologyRules.from_dict({"bogus": 1})
    with pytest.raises(RulesError):
        TopologyRules.from_dict({"risks": {"status": "PANIC"}})


# --------------------------------------------------------------------------- #
# Graph analysis and focus
# --------------------------------------------------------------------------- #
def test_articulation_points_and_bridges() -> None:
    adj = {"a": {"b"}, "b": {"a", "c", "d"}, "c": {"b", "d"}, "d": {"b", "c"}}
    aps, bridges = articulation_points_and_bridges(adj)
    assert aps == {"b"} and {tuple(sorted(x)) for x in bridges} == {("a", "b")}


def test_risks_are_info_by_default_and_configurable() -> None:
    topo, result = built("stack")
    assert result["risks"] and all(r["status"] == "INFO" for r in result["risks"])
    assert result["status"] == "PASS"  # possible risks do not fail by default
    _, warn = built("stack", TopologyRules.from_dict({"risks": {"status": "WARNING"}}))
    assert warn["status"] == "WARNING"
    assert adjacency(topo)


def test_focus_areas() -> None:
    _, result = built("trunk-vlan-mismatch")
    assert focus(result, "l2")["status"] == "WARNING"
    assert focus(result, "l3")["status"] in ("NOT_APPLICABLE", "PASS")
    assert focus(result, "risks")["checks"] == []
    with pytest.raises(ValueError):
        focus(result, "l7")


# --------------------------------------------------------------------------- #
# Layout
# --------------------------------------------------------------------------- #
def test_layouts_are_deterministic_and_complete(tmp_path: Path) -> None:
    t1 = build_topology(scenario("cda"))
    t2 = build_topology(scenario("cda"))
    assert layout.compute(t1) == layout.compute(t2) == "hierarchical"
    assert t1.layouts == t2.layouts
    assert set(t1.layouts) >= {"hierarchical", "grid", "ring", "radial", "force-directed",
                               "spine-leaf"}
    for pos in t1.layouts.values():
        assert set(pos) == set(t1.nodes)
    # core above distribution above access
    y = {n: t1.nodes[n].position["y"] for n in t1.nodes}  # type: ignore[index]
    assert y["CORE1"] < y["DIST1"] < y["ACC1"]
    # saved positions win
    saved = layout.save_positions(t1, tmp_path / "pos.json")
    data = json.loads(saved.read_text())
    data["ACC1"] = {"x": 5000.0, "y": 7.0}
    saved.write_text(json.dumps(data))
    layout.compute(t2, "grid", positions=layout.load_positions(saved))
    assert t2.nodes["ACC1"].position == {"x": 5000.0, "y": 7.0}
    with pytest.raises(ValueError):
        layout.compute(t2, "spaghetti")


# --------------------------------------------------------------------------- #
# Exporters
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def evil(tmp_path_factory: pytest.TempPathFactory) -> tuple[NetworkTopology, Path]:
    """A campus whose device text tries HTML/XML injection."""
    lab = campus(2)
    plat = lab.devices["ACC1"]["features"]["platform"]
    plat["model"] = 'C9300<script>alert("x")</script>&"\x01'
    lab.devices["ACC1"]["features"]["interface_detail"]["TenGigabitEthernet1/1/1"][
        "description"] = "</script><img src=x onerror=alert(1)>"
    topo = build_topology(lab.inputs())
    validate(topo)
    layout.compute(topo)
    out = tmp_path_factory.mktemp("export")
    export(topo, ["all"], out, "t", DiagramOptions(view="both", group_by="role",
                                                    title="Lab <b>x</b>"))
    return topo, out


def test_html_is_offline_escaped_and_has_csp(evil: tuple[NetworkTopology, Path]) -> None:
    topo, out = evil
    html = (out / "t.html").read_text("utf-8")
    assert "Content-Security-Policy" in html and "default-src 'none'" in unescape(html)
    assert not re.search(r"""(src|href)\s*=\s*["']?https?:""", html, re.I)
    assert "cdn" not in html.lower()
    assert "<script>alert" not in html and "<img src=x" not in html
    assert "Lab &lt;b&gt;x&lt;/b&gt;" in html
    data = re.search(r'<script type="application/json" id="nf-data">(.*?)</script>', html,
                     re.S)
    assert data is not None and "</" not in data.group(1)
    payload = json.loads(data.group(1))
    assert len(payload["nodes"]) == len(topo.nodes)
    assert len(payload["links"]) == len(topo.links)
    assert "innerHTML" not in html


def test_html_script_hash_matches_csp(evil: tuple[NetworkTopology, Path]) -> None:
    import base64
    import hashlib

    html = (evil[1] / "t.html").read_text("utf-8")
    script = re.findall(r"<script>(.*?)</script>", html, re.S)[-1]
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    assert f"'sha256-{digest}'" in unescape(html)


def test_drawio_structure(evil: tuple[NetworkTopology, Path]) -> None:
    topo, out = evil
    root = ET.parse(out / "t.drawio").getroot()
    assert root.tag == "mxfile"
    pages = {d.get("name"): d for d in root.findall("diagram")}
    assert {"Overview", "Physical", "Logical"} <= set(pages)
    phys = pages["Physical"].find("mxGraphModel/root")
    assert phys is not None
    devices = [o for o in phys.iter("object") if o.get("netfish_kind") == "device"]
    links = [o for o in phys.iter("object") if o.get("netfish_kind") == "link"]
    ids = {o.get("id") for o in phys.iter("object")} | {c.get("id") for c in phys.iter("mxCell")}
    assert len(devices) == sum(1 for n in topo.nodes.values() if n.in_inventory)
    assert len(links) == len(topo.physical_links())
    for o in links:  # connectors reference existing device shapes
        cell = o.find("mxCell")
        assert cell is not None and cell.get("edge") == "1"
        assert cell.get("source") in ids and cell.get("target") in ids
    assert any(o.get("hostname") == "ACC1" for o in devices)  # metadata kept
    layers = {c.get("value") for c in phys.iter("mxCell") if c.get("parent") == "0"}
    assert layers == {"Physical", "Logical"}
    assert all("html=0" in (c.get("style") or "") for o in devices for c in o.iter("mxCell"))
    # physical and logical pages differ
    logi = pages["Logical"].find("mxGraphModel/root")
    assert logi is not None
    kinds = {o.get("kind") for o in logi.iter("object") if o.get("netfish_kind") == "link"}
    assert "ethernet" not in kinds and {"ospf", "port-channel"} <= kinds


def test_vsdx_structure_glue_and_counts(evil: tuple[NetworkTopology, Path]) -> None:
    topo, out = evil
    check = validate_vsdx(out / "t.vsdx")
    assert check["ok"], check["errors"]
    phys = check["pages"]["Physical"]
    assert phys["devices"] == sum(1 for n in topo.nodes.values() if n.in_inventory)
    assert phys["connectors"] == len(topo.physical_links())
    assert phys["connects"] == 2 * phys["connectors"]
    assert phys["groups"] >= 1  # --group-by role
    assert check["pages"]["Logical"]["connectors"] == len(topo.logical_links())
    with zipfile.ZipFile(out / "t.vsdx") as z:
        names = z.namelist()
        assert not any(n.startswith("visio/media") for n in names)  # no embedded images
        page = z.read("visio/pages/page2.xml").decode()
        assert "_WALKGLUE" not in page and "PAR(PNT(Sheet." in page
        assert 'N="Property"' in page  # shape data
        assert "<script>" not in page


def test_vsdx_validator_detects_broken_glue(evil: tuple[NetworkTopology, Path],
                                            tmp_path: Path) -> None:
    src = evil[1] / "t.vsdx"
    bad = tmp_path / "bad.vsdx"
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(bad, "w") as zout:
        for item in zin.namelist():
            data = zin.read(item)
            if item == "visio/pages/page2.xml":
                data = re.sub(rb'<Connect FromSheet="(\d+)" FromCell="EndX"[^>]*/>', b"", data,
                              count=1)
            zout.writestr(item, data)
    check = validate_vsdx(bad)
    assert not check["ok"] and any("not glued at both ends" in e for e in check["errors"])
    (tmp_path / "x.vsdx").write_text("not a zip")
    assert not validate_vsdx(tmp_path / "x.vsdx")["ok"]


def test_graphml_svg_json_and_xlsx(evil: tuple[NetworkTopology, Path]) -> None:
    topo, out = evil
    g = ET.parse(out / "t.graphml").getroot()
    ns = {"g": "http://graphml.graphdrawing.org/xmlns"}
    assert len(g.findall(".//g:edge", ns)) == len(topo.links)
    ET.parse(out / "t.svg")
    again = NetworkTopology.load(out / "t.json")
    assert again.fingerprint() == topo.fingerprint() and again.assurance
    assert parse_formats("all") == ["html", "vsdx", "drawio", "json", "graphml", "svg"]
    pytest.importorskip("openpyxl")
    export(topo, ["xlsx"], out, "t")
    import openpyxl

    wb = openpyxl.load_workbook(out / "t.xlsx")
    # 0.3.3 renamed the sheets (docs/migration-0.3.3.md): the content is still there
    assert {"Overview", "Device Inventory", "Physical Links", "Logical Links", "Interfaces",
            "Port Channels", "Redundancy", "Findings"} <= set(wb.sheetnames)
    kinds = {r[0] for r in wb["Findings"].iter_rows(min_row=2, values_only=True)}
    assert "cross-device check" in kinds


def test_png_needs_cairosvg_or_says_so(tmp_path: Path) -> None:
    topo = build_topology(scenario("stack"))
    layout.compute(topo)
    try:
        import cairosvg  # noqa: F401
    except ImportError:
        with pytest.raises(ExportError, match="cairosvg"):
            export(topo, ["png"], tmp_path)
    with pytest.raises(ExportError):
        parse_formats("pdf")


def test_redaction_removes_addresses_and_serials(tmp_path: Path) -> None:
    topo = build_topology(campus(1).inputs())
    layout.compute(topo)
    red = redacted(topo)
    assert all(n.management_ip is None and not str(n.serial or "").startswith("SYN")
               for n in red.nodes.values())
    assert topo.nodes["ACC1"].serial  # the original is untouched
    export(topo, ["html", "json"], tmp_path, "r", redact=True)
    text = (tmp_path / "r.html").read_text() + (tmp_path / "r.json").read_text()
    assert "SYN0" not in text and "10.255." not in text and "172.16." not in text


def test_clean_text_strips_control_characters() -> None:
    assert clean_text("a\x00b\x1bc\td") == "abc\td"
    assert len(clean_text("x" * 5000)) == 2000


def test_page_plan_has_role_and_l3_pages() -> None:
    topo = build_topology(scenario("cda"))
    names = [p.name for p in page_plan(topo, DiagramOptions())]
    assert names[:3] == ["Overview", "Physical", "Logical"]
    assert {"Core & Distribution", "Access", "L3 adjacencies", "Redundancy"} <= set(names)


def test_sized_generator_scales() -> None:
    inputs = sized(50)
    assert 40 <= len(inputs) <= 60


# --------------------------------------------------------------------------- #
# CLI (mock lab: hand-written outputs, no network)
# --------------------------------------------------------------------------- #
def test_cli_diagram_live_mock_lab(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["diagram", "-t", str(LAB / "testbed_topology.yaml"), "-o", str(tmp_path),
                 "--no-progress", "-F", "html,json,vsdx,drawio", "--view", "both"])
    out = capsys.readouterr().out
    assert code == 0, out
    snap = tmp_path / "Topology_Checks"
    assert (snap / "manifest.json").is_file()
    topo = NetworkTopology.load(tmp_path / "Topology" / "topology.json")
    confirmed = {tuple(sorted(lk.devices)) for lk in topo.physical_links()
                 if lk.status is LinkStatus.CONFIRMED}
    assert {("ACC-SW1", "DIST1"), ("ACC-SW1", "DIST2"), ("DIST1", "DIST2")} <= confirmed
    hsrp = next(lk for lk in topo.logical_links() if lk.kind == "hsrp")
    assert hsrp.status is LinkStatus.CONFIRMED
    po = [lk for lk in topo.logical_links() if lk.kind == "port-channel"]
    assert len(po) == 2 and all("multi-chassis" in " ".join(lk.notes) for lk in po)
    assert "vsdx structural check: OK" in out
    # nothing secret in the evidence or the outputs
    for p in [*snap.rglob("*.json"), *(tmp_path / "Topology").glob("*")]:
        assert "password" not in p.read_bytes().decode("utf-8", "replace").lower()


def test_cli_topology_validate_offline_and_exit_codes(tmp_path: Path,
                                                      capsys: pytest.CaptureFixture[str]
                                                      ) -> None:
    assert main(["topology", "discover", "-t", str(LAB / "testbed_topology.yaml"), "-o",
                 str(tmp_path), "--no-progress", "-F", "json"]) == 0
    topo_json = tmp_path / "Topology" / "topology.json"
    capsys.readouterr()
    code = main(["topology", "validate", "--topology", str(topo_json), "--dest",
                 str(tmp_path / "v"), "-F", "json", "--json", str(tmp_path / "a.json")])
    out = capsys.readouterr().out
    assert code == 4  # UNVERIFIED: the IP phone and a VRRP peer were not collected
    assert "allowed VLANs differ" in out
    l2 = main(["topology", "validate", "--snapshot", str(tmp_path / "Topology_Checks"),
               "--only", "l2", "--dest", str(tmp_path / "v2"), "-F", "json"])
    assert l2 == 4
    rules = tmp_path / "rules.yaml"
    rules.write_text("checks:\n  allowed_vlans: {status: FAIL}\n  evidence: {enabled: false}\n"
                     "ignore: ['ACC-SW1:GigabitEthernet1/0/3']\n", "utf-8")
    code = main(["topology", "validate", "--topology", str(topo_json), "--rules", str(rules),
                 "--only", "l2", "--dest", str(tmp_path / "v3"), "-F", "json"])
    assert code == 1
    data = json.loads((tmp_path / "a.json").read_text())
    assert data["status"] == "UNVERIFIED" and data["redundancy"]


def test_cli_diagram_sources_and_errors(tmp_path: Path,
                                        capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["diagram", "--dest", str(tmp_path)]) == 2
    assert "give one source" in capsys.readouterr().err
    bad = tmp_path / "x.json"
    bad.write_text("{}")
    assert main(["diagram", "--topology", str(bad), "--dest", str(tmp_path)]) == 2
    assert main(["diagram", "-ho", "192.0.2.1", "-u", "a", "--recursive"]) == 2
    assert "--scope" in capsys.readouterr().err
    assert main(["diagram", "--snapshot", str(tmp_path), "-F", "pdf"]) in (2, 4)


def test_cli_topology_show(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    topo = build_topology(scenario("stack"))
    path = topo.save(tmp_path / "t.json")
    assert main(["topology", "show", "--topology", str(path)]) == 0
    out = capsys.readouterr().out
    assert "ACC1" in out and "DIST1" in out
    assert main(["topology", "show", "--topology", str(path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["schema"] == "netfish.topology"


def test_recursive_discovery_respects_scope(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                            capsys: pytest.CaptureFixture[str]) -> None:
    """Only neighbors inside --scope are collected; none outside, never more than asked."""
    from netfish import cli_topology

    collected: list[list[str]] = []

    def fake_collect(args: object) -> int:
        recs = getattr(args, "_reuse_records", None)
        collected.append([r["name"] for r in recs] if recs else ["seed"])
        return 0

    paths = iter([LAB / "x1", LAB / "x2"])

    class FakeActivity:
        def latest(self, phase: str) -> Path:
            return next(paths)

    lab = campus(1, cores=0)
    seed = [i for i in lab.inputs() if i.name == "ACC1"]
    monkeypatch.setattr("netfish.cli_activity._collect", fake_collect)
    monkeypatch.setattr("netfish.assurance.activity.Activity.create",
                        staticmethod(lambda *a, **k: FakeActivity()))
    monkeypatch.setattr("netfish.snapshot.Snapshot.load", staticmethod(lambda p: p))
    monkeypatch.setattr("netfish.topology.build.inputs_from_snapshot",
                        lambda p: seed if p.name == "x1" else [])
    ns = cli_topology.argparse.Namespace(
        recursive=True, scope=[lab.devices["DIST1"]["mgmt"] + "/32"], testbed=None,
        max_depth=1, max_devices=10,
        profile=None, features=None, commands=[], command_file=None, cmd="diagram",
        dry_run=False, output=tmp_path, change=None, host=["x"], host_file=None, devices=[],
        timestamp=False, overwrite=False)
    paths_out = cli_topology._live(ns)
    assert collected == [["seed"], ["DIST1"]]  # DIST2 is out of scope
    assert len(paths_out) == 2 and ns.cmd == "diagram"


def test_interactive_diagram_and_assurance_menus(tmp_path: Path,
                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    from netfish.interactive.app import run
    from netfish.interactive.ui import UI

    seen: list[list[str]] = []
    monkeypatch.setattr("netfish.cli.main", lambda argv: seen.append(list(argv)) or 0)
    snap = tmp_path / "snap"
    snap.mkdir()
    answers = iter([
        "10", "4", str(snap), "", "", "hierarchical", "role", "", "", "n", "", "q",
        "11", "5", "2", str(snap), "", "", "b",
        "8", "7", "iosxe,nxos", "", "", "b",
        "q"])
    with open(tmp_path / "out.txt", "w") as fh:
        ui = UI(input_fn=lambda prompt: next(answers), secret_fn=lambda p: "pw", out=fh,
                use_rich=False)
        assert run(ui) == 0
    assert ["diagram", "--snapshot", str(snap), "-F", "html,vsdx,drawio,json", "--view",
            "both", "--layout", "hierarchical", "--group-by", "role"] in seen
    assert ["topology", "validate", "--snapshot", str(snap), "--only", "redundancy", "-F",
            "json"] in seen
    assert ["parser", "matrix", "--os", "iosxe,nxos"] in seen

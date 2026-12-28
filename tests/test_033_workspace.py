"""0.3.3: workspace, bulk management of 500 synthetic devices (Tests A-F), incremental
discovery, schema migration, layouts and exports. All evidence is synthetic."""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

import pytest

from netfish.topology import layout as L
from netfish.topology.build import DeviceInput, build_topology
from netfish.topology.exporters import export_workspace
from netfish.topology.exporters.visio import validate_vsdx
from netfish.topology.models import NetworkTopology
from netfish.topology.synthetic import campus, enterprise, scenario
from netfish.topology.workspace import (
    FINAL,
    ORIGINAL,
    WORKSPACE,
    Workspace,
    WorkspaceError,
    validate_document,
)

END_DEVICES = {"category": ["access-point", "ip-phone"]}


def total(ws: Workspace) -> tuple[int, int, int]:
    c = ws.counts()
    return len(ws.original.nodes), c["visible_devices"], c["hidden_devices"]


@pytest.fixture(scope="module")
def topo500() -> NetworkTopology:
    return build_topology(enterprise().inputs())


@pytest.fixture
def ws(topo500: NetworkTopology) -> Workspace:
    return Workspace.create(topo500, layout="grid")


def dangling(topo: NetworkTopology) -> list[str]:
    return [lk.id for lk in topo.links if not set(lk.devices) <= set(topo.nodes)]


# --------------------------------------------------------------------------- #
# The mandatory 500-device scenario
# --------------------------------------------------------------------------- #
def test_a_hide_350_devices(ws: Workspace) -> None:
    assert len(ws.original.nodes) == 500
    entry = ws.hide(END_DEVICES)
    assert entry and entry["affected_devices"] == 350
    assert total(ws) == (500, 150, 350)
    assert len(ws.active_ids()) == 500 and not ws.counts()["removed_devices"]


def test_b_remove_350_devices(ws: Workspace) -> None:
    before = ws.original.to_dict()
    ws.remove(END_DEVICES)
    c = ws.counts()
    assert (c["active_devices"], c["removed_devices"]) == (150, 350)
    assert len(ws.original.nodes) == 500
    assert ws.original.to_dict() == before  # the evidence is untouched
    assert len(ws.final().nodes) == 150 and not dangling(ws.final())


def test_c_filtered_export_in_every_format(ws: Workspace, tmp_path: Path) -> None:
    ws.hide(END_DEVICES)
    written, _ = export_workspace(ws, ["vsdx", "drawio", "xlsx", "json", "svg", "graphml"],
                                  tmp_path, "net", scope="visible")
    by = {p.suffix: p for p in written.values()}
    want = ws.visible_ids()
    assert len(want) == 150

    doc = json.loads(by[".json"].read_text("utf-8"))
    ids = {n["id"] for n in doc["nodes"]} if isinstance(doc["nodes"], list) else set(doc["nodes"])
    assert ids == want
    exported = NetworkTopology.load(by[".json"])
    assert not dangling(exported) and exported.links

    assert validate_vsdx(by[".vsdx"])["ok"]
    with zipfile.ZipFile(by[".vsdx"]) as z:
        page = z.read("visio/pages/page1.xml").decode()
    assert "SEP00AA" not in page and "CORE-01" in page
    root = ET.fromstring(page)
    ns = {"v": root.tag[1:].split("}")[0]}
    shapes = {s.get("ID") for s in root.iter(f"{{{ns['v']}}}Shape")}
    ends = [c.get("ToSheet") for c in root.iter(f"{{{ns['v']}}}Connect")]
    assert ends and set(ends) <= shapes

    for page_ in ET.parse(by[".drawio"]).getroot().iter("diagram"):
        cells = {c.get("id"): c for c in page_.iter() if c.get("id")}
        edges = [c for c in page_.iter("mxCell") if c.get("edge") == "1"]
        assert edges and all(e.get("source") in cells and e.get("target") in cells
                             for e in edges)
    assert "SEP00AA" not in by[".drawio"].read_text("utf-8")
    svg = by[".svg"].read_text("utf-8")
    ET.fromstring(svg)
    assert "SEP00AA" not in svg and "ACC-001" in svg

    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.load_workbook(by[".xlsx"], read_only=True)
    rows = list(wb["Device Inventory"].iter_rows(min_row=2, values_only=True))
    assert len([r for r in rows if r[0]]) == 150


def test_d_bulk_change_is_one_undo(ws: Workspace) -> None:
    ws.hide(END_DEVICES)
    assert ws.undo() == "hide devices" and total(ws) == (500, 500, 0)
    assert ws.redo() == "hide devices" and total(ws) == (500, 150, 350)
    ws.undo()
    ws.remove(END_DEVICES)
    ws.undo()
    assert ws.counts()["active_devices"] == 500 and ws.undo() is None


def test_e_save_and_reopen(ws: Workspace, tmp_path: Path) -> None:
    ws.hide(END_DEVICES)
    ws.remove({"category": ["server"]})
    dev = ws.add_device("Internet", "unknown")
    ws.add_link("CORE-01", dev, "fiber", a_interface="Te1/0/1", comment="ISP handoff")
    ws.set_devices(["ACC-001"], notes="wiring closet 3")
    ws.save_view("Only core", {"include": {"hostname": ["CORE-*"]}})
    files = ws.save(tmp_path)
    assert {p.name for p in files.values()} >= {ORIGINAL, WORKSPACE, FINAL}
    again = Workspace.load(tmp_path)
    assert again.counts() == ws.counts()
    assert again.document() == Workspace.load(tmp_path / WORKSPACE).document()
    t = again.topology()
    assert t.nodes["ACC-001"].notes == "wiring closet 3"
    manual = [lk for lk in t.links if lk.provenance == "MANUAL"]
    assert len(manual) == 1 and str(manual[0].status) in ("UNVERIFIED", "LinkStatus.UNVERIFIED")
    assert again.visible_ids("Only core") == {"CORE-01", "CORE-02"}
    assert len(NetworkTopology.load(tmp_path / ORIGINAL).nodes) == 500


def test_f_policies_apply_to_devices_found_later(ws: Workspace) -> None:
    ws.hide({"category": ["ip-phone"]}, persistent=True)
    ws.remove({"category": ["access-point"]})  # not persistent
    assert ws.counts()["visible_devices"] == 150
    report = ws.update(build_topology(enterprise(wireless=5, phones=20).inputs()))
    assert len(report["added"]) == 25
    c = ws.counts()
    assert c["total_devices"] == len(ws.original.nodes) == 525
    assert c["hidden_devices"] == 220 and c["removed_devices"] == 150
    new_aps = [i for i in report["added"] if ws.topology().nodes[i].category == "access-point"]
    assert len(new_aps) == 5 and set(new_aps) <= ws.visible_ids()  # only a policy is lasting


# --------------------------------------------------------------------------- #
# Marks, manual objects and history
# --------------------------------------------------------------------------- #
@pytest.fixture
def lab() -> Workspace:
    return Workspace.create(build_topology(campus(3).inputs()))


def test_exclude_from_some_formats_only(lab: Workspace) -> None:
    lab.exclude(["ACC1"], ["vsdx"])
    assert "ACC1" in lab.visible_ids()
    assert "ACC1" not in lab.export_topology(fmt="vsdx").nodes
    assert "ACC1" in lab.export_topology(fmt="json").nodes
    assert "ACC1" in lab.export_topology(fmt="vsdx", include_excluded=True).nodes
    with pytest.raises(WorkspaceError):
        lab.exclude(["ACC1"], ["exe"])


def test_restore_and_history(lab: Workspace) -> None:
    lab.remove(["ACC1", "ACC2"], reason="decommissioned")
    lab.restore(["ACC1"])
    assert "ACC1" in lab.active_ids() and "ACC2" not in lab.active_ids()
    lab.restore()
    assert len(lab.active_ids()) == len(lab.original.nodes)
    first = lab.data["history"][0]
    assert first["reason"] == "decommissioned" and first["affected_devices"] == 2
    assert first["changes"][0]["object_id"] == "ACC1" and first["timestamp"]


def test_one_device_of_a_policy_can_be_restored(lab: Workspace) -> None:
    lab.hide({"hostname": ["ACC*"]}, persistent=True)
    lab.restore(["ACC2"])
    assert "ACC2" in lab.visible_ids() and "ACC1" not in lab.visible_ids()


def test_policy_needs_conditions_and_unknown_devices_are_errors(lab: Workspace) -> None:
    with pytest.raises(WorkspaceError):
        lab.hide(["ACC1"], persistent=True)
    with pytest.raises(WorkspaceError, match="unknown device"):
        lab.hide(["NOPE"])
    with pytest.raises(WorkspaceError):
        lab.add_link("ACC1", "NOPE")
    with pytest.raises(WorkspaceError):
        lab.export_topology("selected")
    assert not lab.data["history"]


def test_manual_values_never_replace_the_evidence(lab: Workspace) -> None:
    lab.set_devices(["ACC1"], hostname="closet-1", category="router")
    n = lab.topology().nodes["ACC1"]
    assert n.hostname == "closet-1" and "hostname" in n.manual_fields
    assert n.classification_source == "manual"
    assert lab.original.nodes["ACC1"].hostname == "ACC1"
    lab.reset_fields("ACC1", "hostname")
    assert lab.topology().nodes["ACC1"].hostname == "ACC1"
    with pytest.raises(WorkspaceError):
        lab.set_devices(["ACC1"], access_status="ACCESSIBLE")  # evidence is not editable


def test_removed_link_and_link_edit(lab: Workspace) -> None:
    lk = lab.original.links[0].id
    n = len(lab.final().links)
    lab.remove_link(lk)
    assert len(lab.final().links) == n - 1 and len(lab.original.links) >= n
    lab.remove_link(lk, restore=True)
    lab.set_link(lk, comment="patch 12")
    assert lab.topology().link(lk).comment == "patch 12"  # type: ignore[union-attr]
    with pytest.raises(WorkspaceError):
        lab.remove_link("nope")


# --------------------------------------------------------------------------- #
# Incremental discovery
# --------------------------------------------------------------------------- #
def _only(names: set[str], inputs: list[DeviceInput]) -> list[DeviceInput]:
    return [i for i in inputs if i.name in names]


def test_update_keeps_edits_and_reports_what_was_not_seen() -> None:
    inputs = campus(3).inputs()
    w = Workspace.create(build_topology(inputs))
    w.set_devices(["ACC2"], notes="keep me")
    w.move({"ACC2": {"x": 11.0, "y": 22.0}})
    shrunk = campus(2).inputs()  # ACC3 is gone and its neighbors were collected again
    report = w.update(build_topology(shrunk))
    assert report["not_observed"] == {"ACC3": "STALE"}
    t = w.topology()
    assert t.nodes["ACC3"].discovery_status == "STALE" and t.nodes["ACC2"].notes == "keep me"
    assert t.nodes["ACC2"].position == {"x": 11.0, "y": 22.0}
    # an update from one access switch says nothing about the others
    report = w.update(build_topology(_only({"ACC1"}, inputs)))
    assert report["not_observed"].get("ACC2", "NOT_OBSERVED") == "NOT_OBSERVED"
    assert w.topology().nodes["ACC2"].in_inventory  # its collected data is kept


def test_a_renamed_device_is_recognized_by_serial() -> None:
    w = Workspace.create(build_topology(scenario("dual-homed")))
    w.set_devices(["ACC1"], notes="n")
    renamed = json.loads(json.dumps([vars(i) for i in scenario("dual-homed")], default=str)
                         .replace("ACC1", "ACC1-NEW"))
    report = w.update(build_topology([DeviceInput(**d) for d in renamed]))
    assert not report["added"]
    n = w.topology().nodes["ACC1"]
    assert n.hostname == "ACC1-NEW" and n.notes == "n"


# --------------------------------------------------------------------------- #
# Files: migration, validation, hostile input
# --------------------------------------------------------------------------- #
def test_v1_topology_of_032_still_loads(tmp_path: Path) -> None:
    doc = build_topology(scenario("dual-homed")).to_dict()
    new_only = {"category", "family", "vendor", "access_status", "access_reason", "locked",
                "collection_status", "identity_status", "operational_status", "notes",
                "discovery_status", "validation_status", "manual_fields", "provenance"}
    doc["schema_version"] = 1
    for n in doc["nodes"] if isinstance(doc["nodes"], list) else doc["nodes"].values():
        for k in new_only:
            n.pop(k, None)
    p = tmp_path / "topology.json"
    p.write_text(json.dumps(doc), "utf-8")
    t = NetworkTopology.load(p)
    assert t.nodes["ACC1"].category == "switch"
    w = Workspace.create(t)  # 0.3.2 results become a workspace
    assert w.counts()["total_devices"] == len(t.nodes) and not w.data["history"]
    doc["schema_version"] = 99
    p.write_text(json.dumps(doc), "utf-8")
    with pytest.raises(ValueError):
        NetworkTopology.load(p)


def _set(path: str, value: Any) -> Any:
    def go(d: dict[str, Any]) -> None:
        *head, last = path.split("/")
        for k in head:
            d = d[k]
        d[last] = value
    return go


@pytest.mark.parametrize("damage", [
    _set("schema", "other"), _set("schema_version", 99), _set("devices", [1]),
    _set("devices/ACC1", {"set": {"color": "red;background:url(x)"}}),
    _set("devices/ACC1", {"set": {"icon": "../../x"}}),
    _set("devices/ACC1", {"evil": 1}),
    _set("policies", [{"action": "format-disk", "conditions": {"category": ["x"]}}]),
    _set("policies", [{"action": "hide", "conditions": {}}]),
    _set("positions/ACC1", {"x": "1", "y": True}),
    _set("manual_links", {"m": {"a_device": "ACC1"}}),
    _set("views", {"v": {"include": {"bad-field": ["x"]}}}),
])
def test_damaged_workspace_is_refused(lab: Workspace, damage: Any) -> None:
    doc = json.loads(json.dumps(lab.document()))
    damage(doc)
    with pytest.raises(ValueError):
        validate_document(doc)


def test_workspace_of_another_topology_is_refused(tmp_path: Path, lab: Workspace) -> None:
    lab.save(tmp_path)
    (tmp_path / ORIGINAL).write_text(
        json.dumps(build_topology(scenario("cda")).to_dict()), "utf-8")
    with pytest.raises(WorkspaceError):
        Workspace.load(tmp_path)


HOSTILE = "</script><script>alert(1)</script><img src=x onerror=alert(2)>&\"'"


def test_hostile_names_are_escaped_everywhere(tmp_path: Path) -> None:
    inputs = scenario("dual-homed")
    for i in inputs:
        i.identity["model"] = "=cmd|'/c calc'!A1"
    w = Workspace.create(build_topology(inputs))
    dev = w.add_device(HOSTILE, notes="=1+1")
    w.add_link("ACC1", dev, label=HOSTILE)
    written, _ = export_workspace(w, ["html", "svg", "drawio", "vsdx", "xlsx", "graphml"],
                                  tmp_path, "h")
    from netfish.topology.exporters import editor
    page = editor.render(w)
    html = written["html"].read_text("utf-8")
    for text in (page, html):
        assert "<script>alert(1)" not in text and "<img src=x" not in text
        csp = re.search(r'Content-Security-Policy" content="([^"]+)"', text)
        assert csp and "default-src 'none'" in csp[1].replace("&#x27;", "'")
        assert "unsafe-inline" not in csp[1] and not re.search(r'(src|href)="https?:', text)
    for p in written.values():
        if p.suffix in (".svg", ".drawio", ".graphml"):
            ET.parse(p)
            assert "<script>" not in p.read_text("utf-8")
    assert validate_vsdx(written["vsdx"])["ok"]
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.load_workbook(written["xlsx"])
    formulas = [c.value for s in wb for r in s.iter_rows() for c in r
                if c.data_type == "f" and not str(c.value).startswith("=HYPERLINK(\"#")]
    assert not formulas


# --------------------------------------------------------------------------- #
# Layouts
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("name", [x for x in L.LAYOUTS if x != "manual"])
def test_layouts_place_every_device_without_overlap(name: str) -> None:
    t = build_topology(campus(12, dist_pairs=2).inputs())
    pos, used = L.relayout(t, name)
    assert set(pos) == set(t.nodes) and used in L.LAYOUTS
    pts = [(round(p["x"]), round(p["y"])) for p in pos.values()]
    assert len(set(pts)) == len(pts)
    assert L.relayout(t, name)[0] == pos  # stable


def test_relayout_respects_locked_devices(lab: Workspace) -> None:
    lab.move({"ACC1": {"x": 5000.0, "y": 5000.0}})
    lab.lock(["ACC1"])
    lab.relayout("grid")
    assert lab.topology().nodes["ACC1"].position == {"x": 5000.0, "y": 5000.0}


def test_new_devices_do_not_move_the_others(ws: Workspace) -> None:
    before = {i: dict(n.position) for i, n in ws.topology().nodes.items()}
    ws.update(build_topology(enterprise(phones=10).inputs()))
    now = ws.topology().nodes
    assert all(now[i].position == p for i, p in before.items())
    pts = [(n.position["x"], n.position["y"]) for n in now.values()]
    assert len(set(pts)) == len(pts)

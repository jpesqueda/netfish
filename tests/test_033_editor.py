"""0.3.3 editor: the JavaScript model and exporters against the Python ones (Node), and the
real page in a real browser (Chrome through Playwright).

Node tests need ``node``; browser tests need ``playwright`` and a Chrome / Chromium
(``NETFISH_CHROME`` or a usual path). They are skipped, and reported as skipped, without them.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest

from netfish.topology import filters as F
from netfish.topology.build import build_topology
from netfish.topology.exporters import editor
from netfish.topology.exporters.visio import validate_vsdx
from netfish.topology.models import NetworkTopology
from netfish.topology.synthetic import campus, enterprise
from netfish.topology.workspace import ORIGINAL, WORKSPACE, Workspace, checksum

ASSETS = Path(str(files("netfish.topology.exporters"))) / "assets"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
END = {"category": ["access-point", "ip-phone"]}

PRELUDE = """
const fs = require('fs'), dir = process.argv[2];
const Core = require(process.argv[3] + '/editor_core.js');
const X = require(process.argv[3] + '/editor_export.js');
const read = f => JSON.parse(fs.readFileSync(dir + '/' + f, 'utf8'));
const meta = read('meta.json');
const model = new Core.Model(read('topology_original.json'), read('topology_workspace.json'), meta);
const out = v => fs.writeFileSync(dir + '/out.json', JSON.stringify(v));
const write = (f, v) => fs.writeFileSync(dir + '/' + f, v);
"""


def run_js(ws: Workspace, tmp: Path, code: str) -> Any:
    ws.save(tmp)
    (tmp / "meta.json").write_text(json.dumps(editor.meta()), "utf-8")
    script = tmp / "t.js"
    script.write_text(PRELUDE + code, "utf-8")
    p = subprocess.run([str(NODE), str(script), str(tmp), str(ASSETS)], capture_output=True,
                       text=True, encoding="utf-8", timeout=120, check=False)
    assert p.returncode == 0, p.stderr[-3000:]
    out = tmp / "out.json"
    return json.loads(out.read_text("utf-8")) if out.is_file() else None


@pytest.fixture(scope="module")
def topo() -> NetworkTopology:
    return build_topology(enterprise(0.2).inputs())


@pytest.fixture
def ws(topo: NetworkTopology) -> Workspace:
    w = Workspace.create(topo, layout="grid")
    w.hide(END, persistent=True)
    w.remove({"category": ["server"]})
    w.exclude(["CORE-02"], ["drawio"])
    m = w.add_device("ISP <b>&\"", category="router", notes="=1+1", site="HQ")
    w.add_link("CORE-01", m, "fiber", a_interface="Te1/0/9", label="ñ <uplink>")
    w.set_devices(["ACC-001"], display_name="Closet 1", group="Floor 1")
    return w


# --------------------------------------------------------------------------- #
# Same model in both languages
# --------------------------------------------------------------------------- #
@needs_node
def test_js_model_agrees_with_python(ws: Workspace, tmp_path: Path) -> None:
    got = run_js(ws, tmp_path, """
const views = {};
for (const v of Object.keys(meta.presets)) views[v] = [...model.visibleIds(v)].sort();
const scopes = {};
for (const s of ['visible', 'complete', 'original']) for (const f of ['drawio', 'json']) {
  const r = model.select(s, {format: f});
  scopes[s + '/' + f] = [[...r.nodes.keys()].sort(), r.links.map(l => l.id).sort()];
}
out({counts: model.counts(), views, scopes, sum: model.checksum(),
  final: model.topologyDocument('complete', {}),
  names: [...model.merged().nodes.values()].map(n => [n.id, n.hostname, n.device_type])});
""")
    assert got["counts"] == ws.counts()
    for name in F.PRESETS:
        assert got["views"][name] == sorted(ws.visible_ids(name)), name
    for key, (nodes, links) in got["scopes"].items():
        scope, fmt = key.split("/")
        t = ws.export_topology(scope, fmt=fmt)
        assert (nodes, links) == (sorted(t.nodes), sorted(lk.id for lk in t.links)), key
    assert got["sum"] == checksum(ws.original.to_dict())
    assert sorted(got["names"]) == sorted(
        [n.id, n.hostname, n.device_type] for n in ws.topology().nodes.values())
    doc = NetworkTopology.from_dict(got["final"])  # the browser writes what Python reads
    assert set(doc.nodes) == ws.active_ids()


@needs_node
def test_js_filters_agree_with_python(topo: NetworkTopology, ws: Workspace,
                                      tmp_path: Path) -> None:
    conds: list[dict[str, list[Any]]] = [
        {"category": ["ap", "Router"]}, {"hostname": ["core-*", "acc-00?"]},
        {"subnet": ["10.255.0.0/29"]}, {"vendor": ["cisco"], "category": ["switch"]},
        {"family": ["Catalyst 9300"]}, {"access": ["NOT_ATTEMPTED"]}, {"model": ["C9*"]},
        {"role": ["core", "distribution"]}, {"platform": ["iosxe"]}]
    known = [c for c in conds if set(c) <= set(F.FIELDS)]
    assert len(known) >= 7
    (tmp_path / "conds.json").write_text(json.dumps(known), "utf-8")
    fresh = Workspace.create(topo, layout="grid")
    got = run_js(fresh, tmp_path, """
const nodes = [...model.merged().nodes.values()];
out(read('conds.json').map(c => { const k = model.filters.checkConditions(c, 'c');
  return nodes.filter(n => model.filters.matches(n, k)).map(n => n.id).sort(); }));
""")
    want = [F.select(topo, c) for c in known]
    assert got == want and all(want[:4])


@needs_node
def test_edits_made_in_js_are_read_by_python(topo: NetworkTopology, tmp_path: Path) -> None:
    ws = Workspace.create(topo, layout="grid")
    got = run_js(ws, tmp_path, """
const end = [...model.merged().nodes.values()].filter(n => ['access-point', 'ip-phone']
  .includes(n.category)).map(n => n.id);
model.mark('hide', end, {conditions: {category: ['access-point', 'ip-phone']}});
model.undo(); const back = model.counts(); model.redo();
const id = model.addDevice({hostname: 'Internet', category: 'router'}, {x: 40, y: 60});
model.addLink('CORE-01', id, {link_type: 'fiber', comment: 'ISP'});
model.setDevices(['ACC-001'], {notes: 'closet'});
model.lock(['ACC-001'], true);
model.saveView('Mine', {include: {category: ['switch']}});
model.group(['ACC-001', 'ACC-002'], 'Floor 1');
model.relayout('hierarchical');
const errors = [];
for (const f of [() => model.setDevices(['ACC-001'], {access_status: 'ACCESSIBLE'}),
  () => model.setDevices(['ACC-001'], {color: 'red'}), () => model.addLink('CORE-01', 'NOPE', {}),
  () => model.validate({schema: 'x'}), () => model.saveView('campus', {include: {}})]) {
  try { f(); errors.push(null); } catch (e) { errors.push(e.name + e.message); }
}
write('saved.json', JSON.stringify(model.document()));
out({back, counts: model.counts(), id, errors, dirty: model.unsaved});
""")
    assert got["back"]["hidden_devices"] == 0 and all(got["errors"])
    again = Workspace.load(tmp_path / "saved.json")  # one file: it embeds the evidence
    assert again.counts() == got["counts"] and got["dirty"] > 0
    t = again.topology()
    assert t.nodes["ACC-001"].notes == "closet" and t.nodes["ACC-001"].locked
    assert t.nodes["ACC-002"].group == "Floor 1" and "Mine" in again.data["views"]
    assert again.data["policies"] and t.nodes[got["id"]].hostname == "Internet"
    assert {h["source"] for h in again.data["history"]} == {"editor"}
    pts = {(n.position["x"], n.position["y"]) for n in t.nodes.values()}  # type: ignore[index]
    assert len(pts) == len(t.nodes)


@needs_node
def test_changed_evidence_is_refused_by_the_editor(ws: Workspace, tmp_path: Path) -> None:
    got = run_js(ws, tmp_path, """
const d = JSON.parse(JSON.stringify(model.document()));
d.original.nodes[0].serial = 'FORGED';
let msg = null;
try { model.open(d); } catch (e) { msg = e.message; }
out({msg, same: model.original.nodes[0].serial !== 'FORGED'});
""")
    assert "checksum" in got["msg"] and got["same"]


# --------------------------------------------------------------------------- #
# Files written by the browser code
# --------------------------------------------------------------------------- #
def check_files(folder: Path, want: set[str], name: str = "net") -> None:
    assert validate_vsdx(folder / f"{name}.vsdx")["errors"] == []
    draw = ET.parse(folder / f"{name}.drawio").getroot()
    ids = {c.get("id") for c in draw.iter()}
    edges = [c for c in draw.iter("mxCell") if c.get("edge") == "1"]
    assert edges and all(e.get("source") in ids and e.get("target") in ids for e in edges)
    svg = (folder / f"{name}.svg").read_text("utf-8")
    ET.fromstring(svg)
    assert "<b>" not in svg and "<script" not in svg
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.load_workbook(folder / f"{name}.xlsx")
    rows = list(wb["Device Inventory"].iter_rows(min_row=2, values_only=True))
    assert {r[0] for r in rows} == want
    assert not [c for s in wb for r in s.iter_rows() for c in r if c.data_type == "f"]


@needs_node
def test_js_exports_pass_the_python_validators(ws: Workspace, tmp_path: Path) -> None:
    run_js(ws, tmp_path, """
const s = model.select('visible', {}), t = 'Lab & <core>';
write('net.vsdx', X.vsdx(s, meta, t)); write('net.drawio', X.drawio(s, meta, t));
write('net.svg', X.svg(s, meta, t)); write('net.xlsx', X.workbook(model, s, t, 'visible'));
""")
    check_files(tmp_path, ws.visible_ids())


# --------------------------------------------------------------------------- #
# The page
# --------------------------------------------------------------------------- #
def test_page_is_self_contained(ws: Workspace, tmp_path: Path) -> None:
    page = editor.export(ws, tmp_path / "e.html").read_text("utf-8")
    assert "connect-src" in page or "default-src 'none'" in page.replace("&#x27;", "'")
    for bad in ("fetch(", "XMLHttpRequest", "WebSocket(", "eval(", "new Function", "innerHTML",
                "document.write", "localStorage"):
        assert bad not in page, bad
    assert "ISP <b>" not in page  # data never becomes markup


def _chrome() -> str | None:
    for c in (os.environ.get("NETFISH_CHROME"), "/usr/bin/google-chrome",
              shutil.which("google-chrome"), shutil.which("chromium"),
              r"C:\Program Files\Google\Chrome\Application\chrome.exe"):
        if c and Path(c).is_file():
            return c
    return None


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    sync = pytest.importorskip("playwright.sync_api")
    chrome = _chrome()
    if chrome is None:
        pytest.skip("no Chrome / Chromium found")
    with sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=chrome)
        yield b
        b.close()


@pytest.fixture
def page(browser: Any, tmp_path: Path) -> Iterator[Any]:
    """The 500-device editor; any console error or network request fails the test."""
    w = Workspace.create(build_topology(enterprise().inputs()))
    html = editor.export(w, tmp_path / "editor.html")
    ctx = browser.new_context(accept_downloads=True, viewport={"width": 1500, "height": 900})
    pg = ctx.new_page()
    pg.set_default_timeout(8000)
    problems: list[str] = []
    pg.on("console", lambda m: problems.append(m.text) if m.type == "error" else None)
    pg.on("pageerror", lambda e: problems.append(str(e)))
    pg.on("request", lambda r: None if r.url.startswith(("file:", "blob:", "data:"))
          else problems.append(r.url))
    pg.goto(html.as_uri())
    pg.wait_for_selector("g.node")
    yield pg
    ctx.close()
    assert problems == []


def toolbar(page: Any, text: str) -> Any:
    return page.locator("#toolbar button").get_by_text(text, exact=True)


def counts(page: Any) -> tuple[int, int, int]:
    c = page.evaluate("netfishEditor.model.counts()")
    return c["visible_devices"], c["hidden_devices"], c["removed_devices"]


def tick(page: Any, name: str) -> None:
    page.locator("table.facet tr", has_text=name).first.locator("input").click()


def select_end_devices(page: Any) -> None:
    tick(page, "Access Points")
    tick(page, "IP Phones")
    assert page.evaluate("netfishEditor.ui.sel.size") == 350


def test_browser_bulk_hide_remove_undo(page: Any) -> None:
    assert counts(page) == (500, 0, 0)
    select_end_devices(page)
    page.locator("#bulk button", has_text="Hide").first.click()
    assert counts(page) == (150, 350, 0)
    assert page.locator("g.node:visible").count() <= 150
    page.keyboard.press("Control+z")
    assert counts(page) == (500, 0, 0)
    page.keyboard.press("Control+y")
    assert counts(page) == (150, 350, 0)
    page.keyboard.press("Control+z")
    if page.evaluate("netfishEditor.ui.sel.size") != 350:
        select_end_devices(page)
    page.locator("#bulk button", has_text="Remove").first.click()
    dialog = page.locator("dialog[open]")
    assert "350" in dialog.inner_text()
    assert "Original evidence will be preserved" in dialog.inner_text()
    dialog.locator("button.danger, button.main").first.click()
    assert counts(page) == (150, 0, 350)
    assert page.evaluate("netfishEditor.model.original.nodes.length") == 500


def test_browser_new_device_save_and_reopen(page: Any, tmp_path: Path) -> None:
    toolbar(page, "+ Device").click()
    dialog = page.locator("dialog[open]")
    dialog.locator("[name=hostname]").fill("Internet <img src=x onerror=alert(1)>")
    dialog.locator("button.main").click()
    assert page.evaluate("netfishEditor.model.counts().manual_devices") == 1
    page.evaluate("netfishEditor.model.mark('hide', ['ACC-001']); netfishEditor.refresh()")
    with page.expect_download() as d:
        toolbar(page, "Save").click()
    saved = tmp_path / "saved.json"
    d.value.save_as(saved)
    ws = Workspace.load(saved)
    assert ws.counts()["manual_devices"] == 1 and "ACC-001" not in ws.visible_ids()
    page.evaluate("netfishEditor.model.restore(null); netfishEditor.refresh()")
    page.evaluate("netfishEditor.model.unsaved = 0")
    with page.expect_file_chooser() as fc:
        toolbar(page, "Open").click()
    fc.value.set_files(str(saved))
    page.locator("#toast", has_text="saved.json opened").wait_for()  # the CSP forbids eval
    assert counts(page) == (500, 1, 0)


def test_browser_exports(page: Any, tmp_path: Path) -> None:
    select_end_devices(page)
    page.locator("#bulk button", has_text="Hide").first.click()
    for fmt in ("drawio", "vsdx", "xlsx", "svg", "json"):
        toolbar(page, "Export").click()
        dialog = page.locator("dialog[open]")
        dialog.locator("[name=format]").select_option(fmt)
        dialog.locator("[name=scope]").select_option("visible")
        assert "150 devices" in dialog.inner_text()
        with page.expect_download() as d:
            dialog.locator("button.main").click()
        d.value.save_as(tmp_path / f"net.{fmt}")
    want = set(page.evaluate("[...netfishEditor.model.visibleIds()]"))
    check_files(tmp_path, want)
    assert set(NetworkTopology.load(tmp_path / "net.json").nodes) == want


def test_browser_drag_moves_the_device_and_undo_returns_it(page: Any) -> None:
    page.evaluate("netfishEditor.fit(['CORE-01'])")
    pos = "netfishEditor.model.merged().nodes.get('CORE-01').position"
    before = page.evaluate(pos)
    box = page.locator("g.node", has_text="CORE-01").first.bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + 60, y + 40, steps=5)
    page.mouse.up()
    assert page.evaluate(pos) != before
    page.keyboard.press("Control+z")
    assert page.evaluate(pos) == before


def test_editor_of_a_small_topology_keeps_names(browser: Any, tmp_path: Path) -> None:
    w = Workspace.create(build_topology(campus(2).inputs()))
    w.save(tmp_path)
    assert (tmp_path / ORIGINAL).is_file() and (tmp_path / WORKSPACE).is_file()
    pg = browser.new_page()
    pg.goto(editor.export(w, tmp_path / "e.html").as_uri())
    pg.wait_for_selector("g.node")
    text = pg.locator("#canvas").text_content()
    assert all(n in text for n in ("CORE1", "DIST1", "ACC1", "ACC2"))
    pg.close()


def test_no_dialog_or_panel_shows_raw_objects(page: Any) -> None:
    """Opens every menu entry and button that opens a dialog, with two devices selected."""
    page.evaluate("netfishEditor.select(['CORE-01', 'CORE-02'])")
    opened = page.evaluate("""() => {
  const seen = [], names = [...document.querySelectorAll('#toolbar button, #left button, '
    + '#right button')].map(b => b.textContent);
  for (const text of new Set(names)) {
    if (/^(Open|Save)$/.test(text)) continue;
    const b = [...document.querySelectorAll('button')].find(x => x.textContent === text);
    if (!b) continue;
    b.click();
    const d = document.querySelector('dialog[open]');
    if (d) { seen.push([text, d.innerText]); d.dispatchEvent(new Event('cancel'));
      if (d.open) d.close(); d.remove(); }
    netfishEditor.select(['CORE-01', 'CORE-02']);
  }
  return seen; }""")
    assert len(opened) >= 5, [o[0] for o in opened]
    for name, text in opened:
        assert "[object" not in text and "undefined" not in text, name
    assert "[object" not in page.locator("#app").inner_text()

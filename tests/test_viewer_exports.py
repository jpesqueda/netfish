"""Offline viewer filters and real Office exports (synthetic lab only)."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from netfish.topology.build import build_topology
from netfish.topology.exporters import editor, html
from netfish.topology.exporters.common import DiagramOptions
from netfish.topology.exporters.visio import validate_vsdx
from netfish.topology.layout import compute
from netfish.topology.synthetic import campus
from netfish.topology.validation import validate

ASSETS = Path(editor.__file__).parent / "assets"
CATEGORIES = {"access-point", "ip-phone", "wireless-controller"}


@pytest.fixture
def viewer(tmp_path):
    lab = campus(2)
    lab.neighbor("ACC1", "Gi1/0/20", "AP-1", platform="Cisco AIR-AP2802I",
                 caps=["Host"], mgmt="192.0.2.20")
    lab.neighbor("ACC1", "Gi1/0/21", "PHONE-1", platform="Cisco IP Phone 8841",
                 caps=["Phone"], mgmt="192.0.2.21")
    lab.neighbor("ACC1", "Gi1/0/22", "WLC-1", platform="Cisco C9800-40",
                 mgmt="192.0.2.22")
    t = build_topology(lab.inputs())
    compute(t)
    t.assurance = validate(t)
    return t, html.export(t, tmp_path / "viewer.html", DiagramOptions(all_devices=True))


def test_report_controls_and_category_metadata(viewer):
    t, path = viewer
    page = path.read_text("utf-8")
    assert 'id="findings"' not in page and 'id="risks"' not in page
    assert 'id="nf-visio"' in page
    for section in ("devices", "physical", "logical"):
        assert f'data-excel="{section}"' in page
    for cat in CATEGORIES:
        assert f'data-f="categories" value="{cat}"' in page
    data = json.loads(re.search(r'id="nf-data">(.*?)</script>', page, re.S).group(1))
    assert set(data["categories"]) >= CATEGORIES
    assert len(data["nodes"]) == len(t.nodes)
    assert 'data-devices=' in page
    # Removing the display sections does not discard validation evidence.
    assert t.assurance.get("findings") is not None


@pytest.mark.skipif(shutil.which("node") is None, reason="node unavailable")
def test_single_sheet_xlsx_is_native_and_formula_safe(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    target = tmp_path / "one.xlsx"
    script = tmp_path / "test.js"
    script.write_text("""
const fs = require('fs');
const X = require(process.argv[2]);
fs.writeFileSync(process.argv[3], X.tableWorkbook('Device Inventory',
  ['Hostname', 'Management IP', 'Notes'], [['AP-1', '192.0.2.20', '=1+1']]));
""", "utf-8")
    subprocess.run([shutil.which("node"), str(script), str(ASSETS / "editor_export.js"),
                    str(target)], check=True, timeout=30)
    book = openpyxl.load_workbook(target)
    assert book.sheetnames == ["Device Inventory"]
    sheet = book.active
    assert sheet["A2"].value == "AP-1"
    assert sheet["C2"].data_type == "s" and sheet["C2"].value == "'=1+1"
    assert sheet.auto_filter.ref == "A1:C2"
    book.close()


def test_viewer_browser_category_filter_and_downloads(viewer, tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    sync = pytest.importorskip("playwright.sync_api")
    chrome = os.environ.get("NETFISH_CHROME") or shutil.which("google-chrome") or (
        shutil.which("chromium"))
    if not chrome:
        pytest.skip("no Chrome / Chromium")
    t, path = viewer
    with sync.sync_playwright() as pw:
        try:
            b = pw.chromium.launch(executable_path=chrome)
        except sync.Error as exc:
            pytest.skip(f"browser executable unavailable: {exc}")
        try:
            pg = b.new_page(accept_downloads=True)
            errors = []
            pg.on("pageerror", lambda e: errors.append(str(e)))
            pg.goto(path.as_uri())
            hidden = {n.id for n in t.nodes.values() if n.category in CATEGORIES}
            assert len(hidden) == 3
            pg.locator("details.filters").filter(has_text="Device categories").locator(
                "summary").click()
            for cat in CATEGORIES:
                pg.locator(f'input[data-f="categories"][value="{cat}"]').uncheck()
            rows = {"devices": len(t.nodes) - len(hidden),
                    "physical": sum(not hidden.intersection(link.devices)
                                    for link in t.physical_links()),
                    "logical": sum(not hidden.intersection(link.devices)
                                   for link in t.logical_links())}
            assert pg.locator("g.node").count() == rows["devices"]
            assert pg.locator("path.edge").count() == rows["physical"]
            for key, count in rows.items():
                assert pg.locator(f"#{key} tbody tr:not(.hidden)").count() == count
                with pg.expect_download() as d:
                    pg.locator(f'button[data-excel="{key}"]').click()
                dest = tmp_path / d.value.suggested_filename
                d.value.save_as(dest)
                wb = openpyxl.load_workbook(dest, read_only=True)
                assert wb.active.max_row == count + 1
                wb.close()
            with pg.expect_download() as d:
                pg.locator("#nf-visio").click()
            dest = tmp_path / d.value.suggested_filename
            d.value.save_as(dest)
            report = validate_vsdx(dest)
            assert report["ok"], report
            visio = next(iter(report["pages"].values()))
            assert visio["devices"] == rows["devices"]
            assert visio["connectors"] == rows["physical"]
            pg.locator("#nf-category-all").click()
            assert pg.locator("g.node").count() == len(t.nodes)
            assert not errors
        finally:
            b.close()

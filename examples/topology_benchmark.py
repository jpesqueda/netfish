"""Measure the 0.3.3 topology tools on synthetic networks (nothing is contacted).

    python examples/topology_benchmark.py [25 100 250 500 1000] [--browser /path/to/chrome]

Prints a Markdown table. ``--browser`` also opens the editor in a real Chrome (needs
``playwright``) and measures it there. Times depend on the machine: run it on yours.
"""

from __future__ import annotations

import argparse
import statistics
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from netfish.topology.build import build_topology
from netfish.topology.exporters import editor, export_workspace
from netfish.topology.synthetic import enterprise
from netfish.topology.validation import validate
from netfish.topology.workspace import Workspace

END = {"category": ["access-point", "ip-phone"]}


def timed(fn: Callable[[], Any], repeat: int = 3) -> tuple[Any, float]:
    """Result and median seconds."""
    times, out = [], None
    for _ in range(repeat):
        t = time.perf_counter()
        out = fn()
        times.append(time.perf_counter() - t)
    return out, statistics.median(times)


def measure(size: int, chrome: str | None) -> dict[str, str]:
    inputs = enterprise(size / 500).inputs()
    topo, build = timed(lambda: build_topology(inputs))
    _, check = timed(lambda: validate(topo))
    ws, layout = timed(lambda: Workspace.create(topo))
    row = {"Devices": str(len(topo.nodes)), "Links": str(len(topo.links)),
           "Build": f"{build:.2f} s", "Validate": f"{check:.2f} s", "Layout": f"{layout:.2f} s"}

    def bulk() -> None:
        ws.hide(END)
        ws.undo()

    row["Hide + undo"] = f"{timed(bulk)[1] * 1000:.0f} ms"
    with tempfile.TemporaryDirectory() as tmp:
        for fmt in ("vsdx", "drawio", "xlsx"):
            row[fmt] = f"{timed(lambda f=fmt: export_workspace(ws, [f], tmp, 'n'), 1)[1]:.2f} s"
        page, t = timed(lambda: editor.export(ws, Path(tmp) / "e.html"))
        row["Editor file"] = f"{t:.2f} s / {page.stat().st_size / 1e6:.1f} MB"
        if chrome:
            row |= in_browser(page, chrome)
    return row


def in_browser(page: Path, chrome: str) -> dict[str, str]:
    from playwright.sync_api import sync_playwright

    frame = "await new Promise(r => requestAnimationFrame(() => setTimeout(r)));"
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=chrome)
        pg = b.new_page(viewport={"width": 1500, "height": 900})
        t = time.perf_counter()
        pg.goto(page.as_uri())
        pg.wait_for_selector("g.node")
        opened = time.perf_counter() - t
        out = pg.evaluate("""async () => {
  const E = netfishEditor, m = E.model, r = {};
  const run = async (k, f) => { const t = performance.now(); f(); E.refresh(); FRAME
    r[k] = performance.now() - t; };
  const end = [...m.merged().nodes.values()].filter(n => ['access-point', 'ip-phone']
    .includes(n.category)).map(n => n.id);
  await run('hide', () => m.mark('hide', end)); await run('undo', () => m.undo());
  await run('layout', () => m.relayout('hierarchical')); return r; }""".replace("FRAME", frame))
        b.close()
    return {"Browser: open": f"{opened:.2f} s", "hide": f"{out['hide']:.0f} ms",
            "undo": f"{out['undo']:.0f} ms", "layout": f"{out['layout']:.0f} ms"}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("sizes", nargs="*", type=int, default=[25, 100, 250, 500, 1000])
    ap.add_argument("--browser", metavar="CHROME")
    args = ap.parse_args()
    rows = [measure(n, args.browser) for n in args.sizes]
    print("| " + " | ".join(rows[0]) + " |\n|" + "---:|" * len(rows[0]))
    for row in rows:
        print("| " + " | ".join(row.values()) + " |")


if __name__ == "__main__":
    main()

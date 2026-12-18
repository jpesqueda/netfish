"""Netfish 0.3.2 benchmarks: measured, never estimated.

Two independent measurements, both offline and reproducible:

* ``pipeline``: PRE + POST collection, parsing and comparison against N **mock**
  devices (recorded outputs, no network). It measures Netfish's own overhead
  (scheduling, parsing, normalization, storage, comparison), NOT network or device
  latency, which dominates a real collection.
* ``topology``: topology build, cross-device validation, layout and every export
  format for a **synthetic** campus of N devices (``netfish.topology.synthetic``).

Usage::

    python benchmarks/bench.py topology --sizes 10 50 100 250 500 1000
    python benchmarks/bench.py pipeline --sizes 10 50 100 --workers 20
    python benchmarks/bench.py all --json results.json

Every number printed is wall-clock time measured on the machine that ran it, and peak
Python heap memory measured with ``tracemalloc`` (the process RSS is higher).
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import platform
import shutil
import sys
import tempfile
import time
import tracemalloc
from collections.abc import Callable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
MOCK_DIR = ROOT / "examples" / "lab" / "mocks" / "R1"


def _measure(fn: Callable[[], Any]) -> tuple[float, float, Any]:
    """(seconds, peak MiB of the Python heap, result)."""
    tracemalloc.start()
    t0 = time.perf_counter()
    try:
        result = fn()
    finally:
        elapsed = time.perf_counter() - t0
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
    return elapsed, peak / 2**20, result


def bench_topology(n: int, outdir: Path) -> dict[str, Any]:
    from netfish.topology import layout
    from netfish.topology.build import build_topology
    from netfish.topology.exporters import DiagramOptions, export
    from netfish.topology.exporters.visio import validate_vsdx
    from netfish.topology.synthetic import sized
    from netfish.topology.validation import validate

    inputs = sized(n)
    row: dict[str, Any] = {"requested_devices": n}
    t, mem, topo = _measure(lambda: build_topology(inputs))
    row.update(devices=len(topo.nodes), physical_links=sum(1 for x in topo.links
                                                             if x.kind == "physical"),
               links=len(topo.links), build_s=t, build_peak_mib=mem)
    t, mem, res = _measure(lambda: validate(topo))
    row.update(validate_s=t, validate_peak_mib=mem, findings=len(res["findings"]))
    t, mem, _ = _measure(lambda: layout.compute(topo, "automatic"))
    row.update(layout_s=t, layout_peak_mib=mem)
    opts = DiagramOptions(title=f"bench {n}")
    for fmt in ("json", "html", "svg", "graphml", "drawio", "vsdx", "xlsx"):
        try:
            t, mem, written = _measure(
                lambda f=fmt: export(topo, [f], outdir, f"bench_{n}", opts))  # type: ignore[misc]
        except Exception as exc:  # e.g. openpyxl missing for xlsx
            row[f"{fmt}_error"] = f"{type(exc).__name__}: {exc}"
            continue
        path = Path(next(iter(written.values())))
        row[f"{fmt}_s"] = t
        row[f"{fmt}_peak_mib"] = mem
        row[f"{fmt}_bytes"] = path.stat().st_size
        if fmt == "vsdx":
            row["vsdx_structure_ok"] = validate_vsdx(path)["ok"]
    return row


def _testbed(n: int, folder: Path) -> Path:
    lines = ["testbed:", "  name: bench", "devices:"]
    for i in range(n):
        lines += [f"  R{i:04d}:", "    os: iosxe", "    type: router",
                  "    connections:", "      cli:", "        protocol: mock",
                  f"        ip: 192.0.2.{i % 250 + 1}", "        settings:",
                  f"          outputs_dir: {MOCK_DIR.as_posix()}"]
    path = folder / "testbed.yaml"
    path.write_text("\n".join(lines) + "\n", "utf-8")
    return path


def bench_pipeline(n: int, workers: int, folder: Path) -> dict[str, Any]:
    from netfish.cli import main

    tb = _testbed(n, folder)
    out = folder / "act"
    base = ["-t", str(tb), "-o", str(out), "--no-progress", "-w", str(workers),
            "-f", "interface", "platform", "routing"]
    row: dict[str, Any] = {"devices": n, "workers": workers}
    sink = io.StringIO()
    with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
        t, mem, code = _measure(lambda: main(["pre", *base]))
        row.update(pre_s=t, pre_peak_mib=mem, pre_exit=code)
        t, mem, code = _measure(lambda: main(["post", *base]))
        row.update(post_s=t, post_peak_mib=mem, post_exit=code)
        t, mem, code = _measure(lambda: main(
            ["compare", "--pre", str(out / "Pre_Checks"), "--post", str(out / "Post_Checks"),
             "-o", str(folder / "cmp")]))
        row.update(compare_s=t, compare_peak_mib=mem, compare_exit=code)
        t, mem, code = _measure(lambda: main(["reparse", "--snapshot", str(out / "Pre_Checks")]))
        row.update(reparse_s=t, reparse_peak_mib=mem, reparse_exit=code)
    return row


def environment() -> dict[str, Any]:
    import os

    import netfish

    return {"netfish": netfish.__version__, "python": sys.version.split()[0],
            "implementation": platform.python_implementation(),
            "platform": platform.platform(), "machine": platform.machine(),
            "cpus": os.cpu_count()}


def _fmt(rows: list[dict[str, Any]], keys: list[str]) -> str:
    out = [" | ".join(keys), " | ".join("---" for _ in keys)]
    for r in rows:
        out.append(" | ".join(f"{r[k]:.3f}" if isinstance(r.get(k), float) else str(r.get(k, ""))
                              for k in keys))
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("what", choices=("topology", "pipeline", "all"))
    ap.add_argument("--sizes", type=int, nargs="+", default=[10, 50, 100, 250, 500, 1000])
    ap.add_argument("--workers", type=int, default=20)
    ap.add_argument("--json", help="write the raw results here")
    args = ap.parse_args(argv)
    result: dict[str, Any] = {"environment": environment()}
    work = Path(tempfile.mkdtemp(prefix="netfish-bench-"))
    try:
        if args.what in ("topology", "all"):
            rows = [bench_topology(n, work / f"topo{n}") for n in args.sizes]
            result["topology"] = rows
            print(_fmt(rows, ["devices", "links", "build_s", "validate_s", "layout_s", "html_s",
                              "vsdx_s", "drawio_s", "xlsx_s", "build_peak_mib",
                              "vsdx_peak_mib", "vsdx_structure_ok"]))
        if args.what in ("pipeline", "all"):
            rows = []
            for n in args.sizes:
                d = work / f"pipe{n}"
                d.mkdir(parents=True)
                rows.append(bench_pipeline(n, args.workers, d))
            result["pipeline"] = rows
            print(_fmt(rows, ["devices", "workers", "pre_s", "post_s", "compare_s",
                              "reparse_s", "pre_peak_mib", "compare_peak_mib", "pre_exit",
                              "compare_exit"]))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print(json.dumps(result["environment"]))
    if args.json:
        Path(args.json).write_text(json.dumps(result, indent=2, default=str), "utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

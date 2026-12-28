# Benchmarks

## Topology workspace and editor (0.3.3)

`python examples/topology_benchmark.py --browser CHROME`, run on 2026-12-28 on a Linux
container (4 CPUs, CPython 3.13, headless Chrome). Synthetic campus with switches, access
points, phones and other neighbors; median of 3 runs (exports: 1 run). Your numbers will
differ; Windows was not measured.

| Devices | Links | Build | Validate | Layout | Hide + undo | vsdx | drawio | xlsx | Editor file | Browser: open | hide | undo | layout |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 29 | 36 | 0.00 s | 0.00 s | 0.00 s | 3 ms | 0.13 s | 0.02 s | 0.14 s | 0.00 s / 0.4 MB | 0.16 s | 8 ms | 14 ms | 16 ms |
| 100 | 122 | 0.01 s | 0.00 s | 0.02 s | 12 ms | 0.44 s | 0.06 s | 0.22 s | 0.01 s / 0.8 MB | 0.19 s | 11 ms | 12 ms | 12 ms |
| 249 | 305 | 0.04 s | 0.01 s | 0.05 s | 35 ms | 1.38 s | 0.19 s | 0.47 s | 0.03 s / 1.6 MB | 0.29 s | 21 ms | 30 ms | 28 ms |
| 500 | 614 | 0.06 s | 0.02 s | 0.12 s | 72 ms | 2.92 s | 0.40 s | 0.87 s | 0.06 s / 2.9 MB | 0.42 s | 20 ms | 41 ms | 45 ms |
| 1000 | 1230 | 0.19 s | 0.06 s | 0.24 s | 152 ms | 5.31 s | 0.85 s | 1.89 s | 0.14 s / 5.7 MB | 0.67 s | 46 ms | 76 ms | 60 ms |

*Hide* and *undo* are one bulk change of every access point and phone (70 % of the devices),
until the page has drawn the result. `vsdx`, `drawio` and `xlsx` are the multi-page exports
of `netfish topology export`.

# Benchmarks of 0.3.2

Measured numbers only. Raw results: [benchmarks-0.3.2.json](benchmarks-0.3.2.json).
Reproduce with:

```bash
python benchmarks/bench.py all --sizes 10 50 100 250 500 1000 --json results.json
node benchmarks/html_render.js diagram.html          # needs Playwright + Chromium
```

**Environment of the published run** (2026-12-18): Netfish 0.3.2, CPython 3.13, Linux
x86_64 container, 4 CPUs. Times are wall-clock seconds of one run (no averaging);
memory is the **peak Python heap** measured with `tracemalloc` (the process RSS is
higher, and `tracemalloc` itself slows execution down). Your numbers will differ.

**What these numbers are not**: they do not include network or device latency. The
collection benchmark uses the offline mock connector (recorded outputs), so it measures
Netfish's own overhead (scheduling, parsing, normalization, storage). On real devices,
command execution time dominates and depends on the devices, the link and `--workers`.

## Collection, parsing and comparison (mock devices, 20 workers)

`pre` and `post` collect features `interface platform routing` from N mock IOS-XE
routers (`examples/lab/mocks/R1` outputs), `compare` compares the two snapshots offline,
`reparse` re-parses the PRE offline.

| Devices | PRE (s) | POST (s) | Compare (s) | Re-parse (s) | PRE peak heap (MiB) | Compare peak heap (MiB) |
|---:|---:|---:|---:|---:|---:|---:|
| 10 | 0.97 | 0.43 | 0.31 | 0.20 | 4.6 | 1.6 |
| 50 | 1.54 | 2.00 | 1.23 | 0.85 | 2.8 | 3.7 |
| 100 | 2.89 | 4.16 | 2.63 | 1.44 | 5.9 | 6.5 |
| 250 | 7.41 | 10.35 | 6.44 | 3.85 | 13.8 | 16.6 |
| 500 | 15.41 | 20.36 | 12.68 | 6.97 | 27.6 | 34.4 |
| 1000 | 27.63 | 40.07 | 25.04 | 15.26 | 54.9 | 64.8 |

All runs exited 0. Scaling is roughly linear in the number of devices.

## Topology (synthetic campus)

`netfish.topology.synthetic.sized(N)`: 2 cores, a distribution pair per 20 access
switches, dual-homed access switches with port-channels (links = physical + logical).

| Devices | Links | Build (s) | Validate (s) | Layout (s) | Build peak heap (MiB) |
|---:|---:|---:|---:|---:|---:|
| 11 | 38 | 0.019 | 0.009 | 0.024 | 0.2 |
| 52 | 202 | 0.078 | 0.056 | 0.363 | 0.9 |
| 101 | 398 | 0.163 | 0.127 | 0.539 | 1.9 |
| 251 | 998 | 0.386 | 0.428 | 3.077 | 4.8 |
| 501 | 1998 | 0.899 | 1.358 | 0.012 * | 9.6 |
| 1001 | 3998 | 1.537 | 4.470 | 0.025 * | 19.3 |

\* above 400 devices the automatic layout skips the force-directed refinement (it is
O(n²) per iteration) and keeps the hierarchical placement, hence the drop.

### Export (seconds / file size / peak heap)

| Devices | HTML | VSDX | Draw.io | Excel | JSON | SVG | GraphML |
|---:|---|---|---|---|---|---|---|
| 11 | 0.04 s, 0.1 MB | 0.32 s, 0.04 MB, 1.7 MiB | 0.06 s, 0.2 MB | 0.51 s, 0.03 MB | 0.02 s, 0.2 MB | 0.004 s | 0.003 s |
| 52 | 0.13 s, 0.4 MB | 1.53 s, 0.14 MB, 8.7 MiB | 0.30 s, 0.9 MB | 1.18 s, 0.09 MB | 0.12 s, 1.2 MB | 0.02 s | 0.01 s |
| 101 | 0.23 s, 0.8 MB | 2.83 s, 0.25 MB, 17.1 MiB | 0.43 s, 1.8 MB | 2.46 s, 0.16 MB | 0.23 s, 2.3 MB | 0.03 s | 0.02 s |
| 251 | 0.58 s, 2.1 MB | 7.30 s, 0.58 MB, 43.2 MiB | 1.32 s, 4.6 MB | 5.94 s, 0.38 MB | 0.53 s, 5.9 MB | 0.10 s | 0.06 s |
| 501 | 1.24 s, 4.1 MB | 15.18 s, 1.13 MB, 86.6 MiB | 2.80 s, 9.1 MB | 11.33 s, 0.75 MB | 1.12 s, 11.7 MB | 0.20 s | 0.12 s |
| 1001 | 2.46 s, 8.1 MB | 29.87 s, 2.22 MB, 173.4 MiB | 5.19 s, 18.3 MB | 23.61 s, 1.49 MB | 2.44 s, 23.4 MB | 0.39 s | 0.23 s |

Every VSDX passed the structural check. VSDX time includes writing every page
(Overview, Physical, Logical, Core & Distribution, Access, L3, Redundancy).

### Interactive HTML in a browser

Load and first render in headless Chromium (Playwright), viewport 1600×1000, no
console errors in any run:

| Devices | Load + first render (ms) | SVG elements |
|---:|---:|---:|
| 10 | 142 | 251 |
| 50 | 139 | 1,251 |
| 100 | 203 | 2,443 |
| 250 | 454 | 6,099 |
| 500 | 888 | 12,187 |
| 1000 | 1,746 | 24,371 |

## Not measured

* Collection against real devices (no lab was available; see
  [real-device-testing.md](real-device-testing.md)).
* Opening the large VSDX/Draw.io files in Visio or draw.io.
* Windows and macOS (the run above is Linux only).

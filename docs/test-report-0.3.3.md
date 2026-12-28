# Test report 0.3.3

Run on 2026-12-28 in a Linux container. All network data is synthetic
(`netfish.topology.synthetic`, `examples/lab`). **No real device was contacted.**

| Run | Passed | Failed | Skipped |
|---|---:|---:|---:|
| Suite of 0.3.2, CPython 3.13 | 711 | 0 | 13 (Genie or Netmiko not installed) |
| New tests `tests/test_033_*.py`, CPython 3.13, Node and Chrome | 126 | 0 | 0 |
| Topology, discovery, activity, interactive and `test_03*`, CPython 3.10 | 410 | 0 | 8 (Playwright, Rich or Netmiko not installed) |

Coverage of `netfish`: 91 % (the CI requires 90 %). `ruff` and `mypy --strict`: clean.

One test of 0.3.2 was changed because the Excel sheets have new names, and one because the
menu has new entries ([migration-0.3.3.md](migration-0.3.3.md)).

## By kind

| Kind | Status | What |
|---|---|---|
| Unit | tested | classification, states, filters, credential precedence, discovery decisions, layouts, workspace operations, file validation |
| Integration | tested | CLI and menu to files; the same topology and filters in the Python and JavaScript models (Node); editor files read back with the Python validators and openpyxl |
| Mock | tested | live discovery, selective and recursive rounds, update: with the offline lab instead of SSH |
| Browser | tested: Chrome, headless, Linux | 500 devices: bulk hide / remove / undo, dialogs, new device, save, reopen, five exports, drag; no console error, no network request |
| Browser: Chrome on Windows | tested in the CI | job `topology-editor`: the same tests |
| Browser: Edge, Firefox | **pending** | |
| Real devices | **pending** | SSH to real hardware or CML / EVE-NG |
| Microsoft Visio | **pending** | structure checked by `validate_vsdx`; drawn by LibreOffice Draw (page 1 of the CLI and editor files looked correct) |
| draw.io application | **pending** | XML, cells and edge ends checked |
| Microsoft Excel | **pending** | opened with openpyxl |

## The 500-device scenario

100 switches, 10 routers, 5 firewalls, 150 access points, 200 IP phones, 5 wireless
controllers, 5 load balancers, 15 servers, 10 unknown (`tests/test_033_workspace.py`).

| Test | Expected | Result |
|---|---|---|
| A. Hide access points and phones | total 500, visible 150, hidden 350 | passed (also in Chrome) |
| B. Remove them | active 150, removed 350, original 500 | passed (also in Chrome) |
| C. Export filtered | 150 devices in Visio, Draw.io, Excel, JSON, SVG; no dangling link | passed (Python and editor) |
| D. Undo | 500 visible with one undo | passed (also in Chrome) |
| E. Save and reopen | same counts, manual objects, notes, views | passed (also in Chrome) |
| F. New discovery with a lasting rule | 20 new phones hidden, 5 new access points visible | passed |

## Upgrade and package

* A project made with `netfish==0.3.2` from PyPI was opened, updated and exported with 0.3.3;
  a snapshot of 0.3.3 was read by 0.3.2.
* Wheel (CPython 3.10) and sdist (3.12) installed in clean environments: discovery, editor
  and export worked. `twine check` passed.

## Performance

[benchmarks.md](benchmarks.md): with 1000 devices the editor opened in 0.67 s and a bulk hide
took 46 ms (one machine, headless Chrome).

## Known limitations

* The editor cannot write to the project folder: **Save** downloads a file.
* Files exported from the page have one page; the CLI writes the multi-page versions.
* Interface labels can overlap in dense diagrams, also in Visio.
* Credential profiles have no vault integration, only the extension point.
* Classification depends on what CDP and LLDP announce; without evidence it says `unknown`.

## Before relying on it

1. Discover a small site with a read-only account; compare `Discovery/Inventory.csv` with
   what you know and check in the AAA log that only `show` commands were sent.
2. Open the `.vsdx` in Visio: every page, *Shape Data*, move a device and see that its links
   follow, save without a repair message.
3. Open the `.drawio` file in draw.io and the workbook in Excel.
4. Open `Topology_Editor.html` in Edge, edit, save, reopen.

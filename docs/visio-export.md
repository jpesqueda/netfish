# Microsoft Visio export (VSDX)

```bash
netfish diagram --snapshot PRE -F vsdx
netfish topology discover -t testbed.yaml -F vsdx --group-by site
```

Netfish writes the `.vsdx` package itself (Open Packaging Conventions ZIP with the
VSDX XML parts), with the Python standard library. Visio is not needed to create it
and no third-party library is used.

## What the file contains

* **Pages**: Overview, Physical, Logical, Core & Distribution, Access, one per site,
  L3 adjacencies, Redundancy (empty views are skipped).
* **Device shapes** (2D) with *Shape Data* (Visio: right click → Data → Shape Data):
  hostname, role, vendor, model, OS, version, serial, management IP (unless
  `--hide-mgmt-ip` or `--redact`), site, discovery status, validation status.
* **Connection points** on every device shape; **connectors** (1D) are *glued* to
  those points (`Connect` elements plus `PAR(PNT(...))` formulas), so moving a device
  in Visio keeps its links attached.
* Connector text: interfaces, port-channel, speed; line style by certainty and colour
  by status (see [network-diagrams.md](network-diagrams.md)).
* **Groups / containers** when `--group-by` is used.
* No macros, no external references, no embedded scripts, no proprietary stencils.

## From an edited topology (0.3.3)

`netfish topology export --workspace DIR -F vsdx` writes the visible devices with the
positions, groups, colors, shapes and labels of the editor. Manual objects are dotted and
have `Source: MANUAL` in their Shape Data. The editor page also writes a one-page `.vsdx`
by itself; both pass the same structural check.

## Structural check

After writing, Netfish re-opens the file and checks it (`validate_vsdx`): content
types, relationships, every page part, unique shape IDs, every `Connect` pointing to an
existing shape and connection row, Shape Data present. The CLI prints the result; a
failed check is an error, not a warning.

## Verification status (honest)

| Check | Status |
|---|---|
| Package and XML structure (`validate_vsdx`, automated tests) | done |
| Rendered with LibreOffice Draw (`soffice --convert-to png`): shapes, labels and glued connectors visible | done (manually, Linux) |
| Opened and edited in **Microsoft Visio** (desktop or web) | **pending**: Visio was not available in the build environment |

Until the Visio test is done the export must not be called fully validated. To
test it: open the file in Visio, check every page, open *Shape Data* on a device, move
a device and confirm the connectors follow, and save the file again without repair
prompts. Please report any "Visio found a problem" message with the file.

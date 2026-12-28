# Draw.io (diagrams.net) export

```bash
netfish diagram --snapshot PRE -F drawio
netfish diagram --topology topology.json -F drawio --group-by role --view physical
```

The `.drawio` file is plain (uncompressed) `mxfile` XML, so it can be diffed and
reviewed in Git.

* **Pages** (`<diagram>`): Overview, Physical, Logical, Core & Distribution, Access,
  per site, L3 adjacencies, Redundancy.
* **Layers**: *physical* and *logical* on every page, so a view can be hidden.
* **Devices** are `<object>` cells: their metadata (hostname, role, vendor, model, OS,
  version, serial, management IP, site, statuses) is in *Edit Data* (Ctrl+M) and can
  be used in placeholders.
* **Links** are edges between device cells with interface labels at both ends
  (child label cells) and style by certainty and status.
* `--group-by` draws swimlane containers.
* Labels use `html=0`: device text is never interpreted as HTML by draw.io. Control
  characters are removed and long values are cut.

`netfish topology export --workspace DIR -F drawio` (0.3.3) writes the edited topology with
its positions, groups, colors and shapes; the editor page writes a one-page version.

Verification: generated files are parsed in the automated tests (XML structure, pages,
layers, edges pointing to existing cells). They were **not** opened in the draw.io
desktop or web application in the build environment; that check is pending (open
the file, check each page and layer, move a device and confirm the edges follow).

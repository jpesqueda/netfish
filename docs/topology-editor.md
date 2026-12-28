# Topology editor (0.3.3)

One HTML file that opens offline in a browser and edits a topology: no server, no
installation, no Internet, no CDN.

```powershell
netfish topology discover -t testbed.yaml -o HQ        # writes HQ\Editor\Topology_Editor.html
netfish topology edit --workspace HQ                   # rewrite it and open it
netfish topology edit --topology Topology\topology.json --dest HQ
netfish topology edit --snapshot CHG1\Pre_Checks --dest HQ --no-open
```

The page never changes the collected evidence. It edits a *workspace* (see
[topology-workspace.md](topology-workspace.md)), an overlay on top of it.

## Save and reopen

A browser cannot write to the project folder. **Save** downloads
`topology_workspace.json`, which contains the workspace and the original evidence with
its checksum. Then either:

* press **Open** in the editor and choose that file, or
* use it on the command line: `netfish topology export --workspace FILE -F all`,
  `netfish topology edit --workspace FILE`.

To keep one project, copy the file over `HQ\Workspace\topology_workspace.json`. A file
whose evidence was modified, or that belongs to another topology, is refused. The page
asks before closing or opening another file with unsaved changes.

## The screen

* **Toolbar**: select and multi-select, new device, new link, delete, undo / redo, zoom,
  fit, layouts, align and distribute, lock, group, network view, physical / logical
  links, display options, open, save, export, shortcuts (`?`).
* **Left panel**: totals; bulk actions; searchable inventory; categories, families,
  vendors, roles and sites with a three-state checkbox and their total / visible /
  hidden / selected / collected / unverified counts; filters; saved views; hidden,
  removed and excluded devices; lasting rules.
* **Canvas**: drag devices, drag the background to pan, wheel to zoom, Shift+drag for a
  selection rectangle, right click for a menu, mini-map.
* **Right panel**: properties of the selected device, link or group of devices. An edited
  value shows the original one and can be reset. Access, collection, identity and
  validation states are evidence: they are shown, never edited.
* **Status bar**: devices, visible, hidden, removed, links, manual objects, unsaved changes.

Category, family and bulk operations: [bulk-management.md](bulk-management.md).

## Manual devices and links

**+ Device** and **+ Link** (or draw a link between two devices) document what the
discovery cannot see: an ISP, a cloud, a third-party switch. They are marked `MANUAL`,
drawn dotted / purple, counted apart and never reported as discovered, verified or
validated. Link types: physical, fiber, copper, port-channel, trunk, access, routed,
WAN, logical, VPN, custom.

## Export from the page

Draw.io, Visio (`.vsdx`), Excel, SVG and JSON are written in the page itself, for the
visible devices, the selection, the whole workspace, a view, or the original. They have
one page each. For multi-page Visio and Draw.io files, GraphML, the HTML viewer and the
full Excel workbook, save the workspace and run `netfish topology export`.

## Shortcuts

| Key | Action | Key | Action |
|---|---|---|---|
| Ctrl+Z / Ctrl+Y | undo / redo | N / L | new device / new link |
| Ctrl+S | save | G | group the selection |
| Ctrl+A | select every visible device | F, + / - | fit, zoom |
| Delete | remove the selection | Arrow keys | move the selection |
| H | hide the selection | Shift+click, Shift+drag | extend the selection, rectangle |
| V / M | select / multi-select tool | Esc | cancel, clear the selection |

## Security

The data is embedded as escaped JSON and shown as text, never as markup. The
Content-Security-Policy allows only the page's own script (by SHA-256) and no network
request. An imported file is checked field by field before it is used.

## Tested

Chrome (headless, Windows and Linux) with 500 devices: see
[test-report-0.3.3.md](test-report-0.3.3.md). Edge and Firefox are pending.

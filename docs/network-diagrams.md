# Network diagrams (0.3.3)

The editable version of a diagram is the [topology editor](topology-editor.md); its files
come from `netfish topology export`. This page is about `netfish diagram`.

```bash
netfish diagram --snapshot out/CHG1/Pre_Checks                       # HTML (default)
netfish diagram --snapshot out/CHG1/Pre_Checks -F all --dest diagrams
netfish diagram --topology out/Topology/topology.json -F vsdx,drawio --view physical
netfish diagram -t testbed.yaml -F html,vsdx --layout spine-leaf --group-by site
netfish diagram --snapshot PRE -F html --redact                       # shareable copy
```

## Formats

| `-F` | File | Dependency | Notes |
|---|---|---|---|
| `html` | `<name>.html` | none | interactive viewer, one self-contained file, works offline |
| `vsdx` | `<name>.vsdx` | none | Microsoft Visio; see [visio-export.md](visio-export.md) |
| `drawio` | `<name>.drawio` | none | diagrams.net / draw.io; see [drawio-export.md](drawio-export.md) |
| `json` | `<name>.json` | none | the topology model (re-usable with `--topology`) |
| `graphml` | `<name>.graphml` | none | yEd, Gephi, NetworkX |
| `svg` | `<name>.svg` | none | static picture |
| `xlsx` | `<name>.xlsx` | `[excel]` (openpyxl) | up to 25 sheets; see [excel-export.md](excel-export.md) |
| `png` | `<name>.png` | `cairosvg` (not an extra) | rendered from the SVG; fails clearly when missing |

`-F all` = `html,vsdx,drawio,json,graphml,svg`. Every exporter is written with the
Python standard library (XML and ZIP), so **no `[topology]`, `[visio]` or `[drawio]`
extra is needed** and the core keeps no graph dependency. Only Excel and PNG need
optional packages.

## Options

| Option | Effect |
|---|---|
| `--view physical\|logical\|both` | which links are drawn (default physical; the logical pages are always written) |
| `--view NAME` | a network view: `infrastructure-only`, `campus`, `no-endpoints`, ... (combine: `physical,campus`) |
| `--include-…` / `--exclude-…` | `category`, `family`, `vendor`, `role` ([bulk-management.md](bulk-management.md)) |
| `--layout` | `automatic`, `hierarchical`, `core-distribution-access`, `spine-leaf`, `force-directed`, `radial`, `ring`, `grid`, `dual-core`, `hub-and-spoke`, `mesh`, `manual` |
| `--group-by site\|role\|vendor\|family\|group` | containers (Draw.io swimlanes, Visio groups, HTML collapsible groups) |
| `--collapse-port-channels` | one line per port-channel instead of one per member |
| `--hide-interfaces` / `--hide-mgmt-ip` | shorter labels |
| `--positions FILE` / `--save-positions FILE` | keep manual positions between runs |
| `--roles FILE` | role / site / group overrides (see [topology-discovery.md](topology-discovery.md)) |
| `--rules FILE`, `--no-validate` | cross-device validation rules, or skip validation |
| `--redact` | shareable copy: IPs → `ip-N`, serials → `serial-N`, no descriptions, no management IPs |
| `--title`, `--name`, `--dest` | text and location of the files |

`--layout automatic` uses tiers (core/distribution/access, or spine/leaf) and a short
force-directed refinement; above 400 devices the refinement is skipped (it is
O(n²)) and the hierarchical placement is kept.

## Pages / layers

Visio and Draw.io files get one page per view: *Overview*, *Physical*, *Logical*,
*Core & Distribution*, *Access*, one *Site X* page per site (when sites are known),
*L3 adjacencies* and *Redundancy*. Draw.io pages also have *physical* and *logical*
layers that can be shown or hidden.

## Visual encoding

* Line colour is the validation result: PASS green, CHANGE yellow, WARNING orange,
  FAIL red, EXPECTED blue, UNVERIFIED / not validated grey; a CONFLICT link and a link
  that is down are red. The status is also written in text (Shape Data, Edit Data, the
  HTML detail panel and tables), so colour is never the only carrier.
* Line pattern is the discovery certainty: CONFIRMED solid, INFERRED and UNVERIFIED
  dashed; logical adjacencies (OSPF, BGP, EIGRP, HSRP, VRRP) dotted with their protocol
  as label.
* Port-channels are drawn thicker. The STP state of each end (e.g. blocking) is a link
  property, shown in the detail panel and the link data.

## Interactive HTML viewer

One HTML file with inline SVG and vanilla JavaScript (no CDN, no network request).
It offers: search (device, IP, serial, model); filters by role, discovery certainty,
validation status and confidence; "redundancy links only"; physical/logical/both;
layouts; group by site/role/vendor/family/group with collapse/expand; show or hide
interfaces and management IPs; zoom, pan, fit, drag devices, reset layout and save
positions (downloads a JSON for `--positions`); device and link detail panels
(interfaces, VLANs, port-channel, STP state, evidence);
tables (inventory, physical and logical links, port-channels, redundancy, cross-device
findings, possible risks, unverified devices, warnings); light/dark theme; zoom and pan.
Checked in headless Chromium: no console errors, no external requests.

Security: device data is embedded as JSON inside `<script type="application/json">`
with `<`, `>` and `&` escaped, rendered with `textContent` only (never `innerHTML`), and
the page has a Content-Security-Policy that only allows its own script and style
hashes. A hostile hostname or interface description is displayed as text.

## Topology JSON

`topology.json` has `schema`, `topology_id`, `fingerprint`, `source` (kind, path,
profile; never credentials), `nodes` (id, hostname, role, role_evidence, site, vendor,
model, os, version, serials, addresses, interfaces, collected/discovered), `links`
(kind, a/b ends with interface, speed, duplex, MTU, VLANs, STP state, port-channel,
certainty, operational status, evidence), `warnings` and, when validated, `assurance`.

## Limitations

* Large diagrams (hundreds of devices) are readable in the HTML viewer through search,
  filters and groups; Visio/Draw.io pages with more than ~150 devices need manual
  arrangement.
* Vendor stencils are not shipped (licensing): shapes are generic (rectangle for
  switches, ellipse for routers and access points, hexagon for firewalls and load
  balancers) with the role colour.

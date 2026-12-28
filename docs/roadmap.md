# Roadmap

What is planned and **not** available yet (updated for 0.3.3). Interfaces for some of it exist so that
code can be written against them; they are marked as contracts.

## Done in 0.3.1

Enterprise learn models (STP, EtherChannel, HSRP/VRRP, environment, inventory, NTP,
CDP/LLDP, ...), the semantic comparison engine with counter deltas, environment health
checks, progress bars in CLI and interactive mode, health checks in the activity HTML
and Excel reports. See CHANGELOG.

## 0.3.x follow-ups

- Real-output fixtures and a run against real devices / a virtual lab (see
  docs/testing.md), then raise the evidence level in the support matrix.
- Parsers for `show ip protocols`, `show lacp neighbor|internal`,
  `show ntp associations`, `show switch stack-ports summary`, `show license summary`
  (17.x layout), native `show interfaces counters`, `show spanning-tree detail`.
- Apply the per-command `timeout:` of profiles at execution time (recorded in the plan
  only in 0.3.1).
- Enterprise models for NX-OS (vPC, port-channel, CDP/LLDP, environment) and EOS (MLAG,
  LLDP, environment).
- Log parsing (flapping evidence) so `interfaces.flapping` and `logs.status` can be
  assessed.
- Optional SNMP identification (only with explicitly given credentials).

## v0.4.0 recommendations (from the 0.3.1 work)

- Build the topology from `netfish.topology.evidence.evidence_from_snapshot()`: it
  already exposes CDP, LLDP, EtherChannel, interface, switchport/trunk, ARP, MAC, routing
  neighbor and identity models with provenance, without querying devices.
- Keep using the verified identity (`assurance.identity`) as the node key: a device whose
  identity is MISMATCH must not be merged with the previous node.
- Confirm links only when both ends report each other; CDP/LLDP from one side and
  ARP/MAC hints stay `inferred`.
- Cross-device rules can reuse `semantic.SemanticStatus` and the policy loader for
  thresholds (MTU/speed/duplex consistency, trunk VLAN sets, LACP partners, BGP/OSPF
  reciprocity).
- Diagram export (HTML, draw.io, Visio) as optional extras, so the core keeps no graph
  dependency.

## Done in 0.3.2 (moved forward from 0.4.0)

Topology discovery, diagrams (HTML, VSDX, Draw.io, JSON, GraphML, SVG, Excel) and
cross-device assurance (links, L2, L3, EtherChannel/LACP, redundancy, possible single
points of failure): see docs/topology-discovery.md, docs/network-diagrams.md and
docs/cross-device-assurance.md. Pending for these: tests on real devices, opening the
VSDX in Microsoft Visio and the Draw.io file in draw.io (docs/real-device-testing.md).

## Done in 0.3.3

Hybrid discovery (seed-only, selective, recursive, offline), device classification,
independent states, credential profiles, topology workspace with incremental updates,
offline HTML editor, bulk management, new Excel workbook. Pending for these:

- opening the files in Microsoft Visio and draw.io, and the editor in Edge and Firefox on
  Windows; tests on real devices ([test-report-0.3.3.md](test-report-0.3.3.md));
- a vault integration (only the extension point exists);
- multi-page Visio / Draw.io export from the page itself (today: from the CLI).

## 0.4.0: topology compare, deeper cross-device checks, drift

`netfish drift` still only says that it is planned. Still to do:

- Topology from CDP, LLDP, port-channel/LACP membership, routing neighbors, ARP and MAC
  tables. Confirmed links (both ends agree) are kept apart from inferred links, and no
  link is invented from partial evidence.
- `topology compare` (PRE vs POST topology: links and devices gained or lost).
- Cross-device validation beyond 0.3.2: vPC/MLAG peer-link consistency, VXLAN/EVPN,
  STP root placement.
- Drift against golden snapshots: devices, links, neighbors, configuration, routing,
  VLANs, hardware replacement and software versions.

## 0.5.0: multivendor

`netfish.vendors` already gathers each platform's identification, drivers, discovery and
capability commands, parsers, features and backup command from the existing tables.
0.5.0 will move vendor logic into adapters and extend:

- Priority 2: IOS-XR, EOS, F5 BIG-IP LTM (nodes, pools, members, virtual servers,
  monitors, profiles, persistence, SNAT, VLANs, self IPs, routes, device groups,
  failover, config sync) and BIG-IP DNS (wide IPs, GSLB pools/members/servers/virtual
  servers, data centers, listeners, monitors, topology records, sync groups).
- Priority 3: Junos, FortiOS, PAN-OS, ASA.
- Future: ACI, Aruba, Huawei VRP, Extreme, vendor plugins.

Each level of `netfish support` will only be claimed with the evidence described in
[support-matrix.md](support-matrix.md).

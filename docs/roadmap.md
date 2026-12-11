# Roadmap

What is planned and **not** available in 0.3.0. Interfaces for some of it exist so that
code can be written against them; they are marked as contracts.

## 0.3.x (follow-ups to 0.3.0)

- More learn features, each with a parser, schema, fixtures and tests (for example
  `stp`, `etherchannel`, `hsrp`/`vrrp`, `vpc`, `nve`/`vni`, `environment`, `inventory`,
  `ntp`, `cdp`/`lldp`). Features without a parser are kept as RAW evidence and are not
  listed as supported.
- Parsers for environment and logs, so `netfish health` can assess them (today they are
  `NOT_ASSESSED`).
- CPU/memory parsers for EOS and F5 for `netfish health`.
- An advanced comparison engine for interfaces, routing tables and L2 state (counters
  with tolerances, route churn, per-VLAN membership).
- A progress bar in the interactive mode during discovery and collection; HTML/Excel
  output for health checks.
- Optional SNMP identification (only with explicitly given credentials).

## 0.4.0: topology, cross-device validation, drift

Contracts in `netfish.topology` (data models `Node`, `Link`, `Topology`, protocols
`TopologyBuilder`, `CrossDeviceRule`, models `DriftFinding`). `netfish topology` and
`netfish drift` exist only to say that they are planned.

- Topology from CDP, LLDP, port-channel/LACP membership, routing neighbors, ARP and MAC
  tables. Confirmed links (both ends agree) are kept apart from inferred links, and no
  link is invented from partial evidence.
- `netfish topology --snapshot`, `topology compare`, `topology export -F html,json,graphml`
  and an interactive topology page.
- Cross-device validation: MTU/speed/duplex, VLAN/trunk/port-channel/LACP/STP
  consistency, BGP/OSPF reciprocity, VRFs, HSRP/VRRP/vPC/MLAG peers, VXLAN/EVPN, following
  the intended design rather than assuming identical settings.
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

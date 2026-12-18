# Cross-device assurance (0.3.2)

```bash
netfish topology validate --snapshot out/CHG1/Post_Checks
netfish topology validate -s PRE --only l2 --json l2.json
netfish topology validate -t testbed.yaml --rules topology_rules.yaml -F html,xlsx
```

Each link is validated from **both ends**: a value reported by one device is compared
with the value reported by its neighbor. Results use the semantic statuses:
`PASS`, `WARNING`, `FAIL`, `UNVERIFIED` (an end or a value is not in the evidence:
never `PASS`), `NOT_APPLICABLE`.

## Areas (`--only`)

| Area | Checks |
|---|---|
| `physical` | oper/admin status, speed, duplex, MTU, interface errors |
| `l2` | trunk/access mode, native VLAN, allowed VLANs, VLAN present on both switches |
| `etherchannel` | port-channel on both ends, LACP, members bundled, members landing on the same peer (multi-chassis aware), minimum active members |
| `l3` | subnet of routed links, VRF, OSPF/BGP/EIGRP adjacency seen from both ends, HSRP/VRRP (one active per group) |
| `redundancy` | see [redundancy-validation.md](redundancy-validation.md) |
| `risks` | possible single points of failure from the graph |
| `all` | everything (default) |

`--only` also decides the exit code of `netfish topology validate`: 0 when the area is
PASS (or not applicable), 1 for FAIL, WARNING or CHANGE, 4 for UNVERIFIED (incomplete
evidence), 2 invalid input, 3 collection failure. Lower a check to `PASS` in the rules
file when a known difference must not fail a pipeline. `netfish diagram` and
`topology discover` do not take their exit code from validation.

## Default severities (conservative)

* most mismatches are `WARNING`: not every link must have identical settings;
* `FAIL` by default only for: a port-channel configured on one end only, a routed link
  whose ends are in different subnets, two HSRP/VRRP actives in a group, a
  port-channel with no active member, a device that lost every uplink;
* a one-sided routing adjacency is `WARNING` when the peer's protocol evidence was
  collected, `UNVERIFIED` when it was not;
* graph risks are *possible* risks (`INFO`) and do not change the status unless the
  rules say so.

## Rules file

```yaml
checks:
  mtu: {status: FAIL}            # PASS / CHANGE / WARNING / FAIL, or enabled: false
  allowed_vlans: {enabled: false}
  errors: {threshold: 100}
redundancy:
  min_upstream_devices: 2        # device redundancy (default 1)
  min_uplinks: 2                 # physical redundancy (default 1)
  min_active_members: 2          # per port-channel (default 1)
  groups:
    acc1-uplinks: {device: ACC-01, interfaces: [Te1/1/1, Te2/1/1], min_up: 2}
risks: {status: WARNING}         # INFO (default), WARNING or FAIL
ignore: ["ACC-*:GigabitEthernet1/0/48"]   # device:interface globs
```

Checks: `oper_status`, `admin_status`, `speed`, `duplex`, `mtu`, `errors`,
`trunk_mode`, `native_vlan`, `allowed_vlans`, `vlan_availability`, `port_channel`,
`lacp`, `port_channel_members`, `subnet`, `vrf`, `ospf`, `bgp`, `eigrp`, `hsrp`, `vrrp`,
`evidence`, `conflict`. An unknown key is an error (exit 2), never ignored silently.

## Outputs

Console summary; `assurance` key in `topology.json`; HTML viewer tables (cross-device
findings, redundancy, possible risks); Excel sheets *Cross-Device Validation*,
*Redundancy*, *Topology Findings*; `--json FILE` with the full result.

## Interactive mode

Main menu `[11] Cross-Device Assurance`: Validate All Links, Validate Layer 2
Consistency, Validate Layer 3 Adjacencies, Validate EtherChannel / LACP, Validate
Network Redundancy, Detect Single Points of Failure, Generate Assurance Report.

## Limitations

* Validated with synthetic scenarios (campus, collapsed core, dual-homed, stack,
  multi-member port-channel, failed uplink, degraded redundancy, STP blocking, trunk
  VLAN mismatch, MTU mismatch, incomplete discovery, spine-leaf) and the mock lab;
  not with real devices.
* vPC/MLAG peer-link consistency, VXLAN/EVPN and STP root placement are not validated
  yet.

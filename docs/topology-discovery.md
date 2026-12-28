# Topology discovery (0.3.3)

`netfish topology discover` builds a network topology from read-only evidence: a saved
snapshot, several snapshots combined, or a live collection that uses the same
connection code as `netfish pre`. Nothing is configured on any device.

```bash
# offline, from snapshots already taken (no connection)
netfish topology discover --snapshot out/CHG1/Pre_Checks
netfish topology discover -s site-a/Pre_Checks -s site-b/Pre_Checks -F json,html

# live, read-only collection with the built-in "topology" profile
netfish topology discover -t testbed.yaml -o out
netfish topology discover -hf seeds.txt -u admin --recursive --scope 10.0.0.0/16 \
    --max-depth 2 --max-devices 200

# print an existing topology
netfish topology show --topology out/Topology/topology.json
```

## Sources of evidence

| Evidence | Gives | Command examples |
|---|---|---|
| CDP / LLDP neighbors | physical links, neighbor platform, capabilities, mgmt address | `show cdp neighbors detail`, `show lldp neighbors detail` |
| Interfaces, status, switchport, trunk | speed, duplex, MTU, mode, native/allowed VLANs, admin/oper state | `show interfaces`, `show interfaces status`, `show interfaces trunk` |
| EtherChannel / LACP | port-channel membership, bundled members | `show etherchannel summary`, `show lacp neighbor` |
| Spanning tree | per-port STP state (blocking ports are shown, not hidden) | `show spanning-tree` |
| Routing protocols | OSPF / BGP / EIGRP adjacencies (logical links) | `show ip ospf neighbor`, `show ip bgp summary`, `show ip eigrp neighbors` |
| First-hop redundancy | HSRP / VRRP groups (logical links) | `show standby brief`, `show vrrp brief` |
| Identity | hostname, model, serial, OS, version, stack members | `show version`, `show inventory`, `show switch` |

The `topology` profile (`netfish profiles list`) collects exactly the features above;
every one except `platform` is optional, so a device that does not support a command
still gives a partial topology.

## Link certainty

Every link has a **discovery certainty**, kept separate from its operational state and
from its validation result:

| Certainty | Meaning |
|---|---|
| `CONFIRMED` | both ends were collected and each reports the other on the matching interfaces |
| `INFERRED` | only one end reports the link, and the other end's interface description names the reporter |
| `UNVERIFIED` | only one end reports the link (the other was not collected, or does not report it) |
| `CONFLICT` | the two ends disagree (e.g. different remote interfaces) |

Rules that keep the topology honest:

* links are never created from MAC or ARP tables alone;
* devices are never merged by hostname only or by IP only (serial and identity
  evidence are used; a hostname collision is reported as a warning);
* a neighbor that was not collected appears as a *discovered* node with the data that
  its neighbors advertised (platform, capabilities, address), marked as not collected;
* STP-blocking ports are part of the topology (they are redundancy, not failures).

## Roles

Roles come from, in order: the `--roles FILE` overrides, the device type seen in the
evidence (firewall, load balancer, wireless controller, access point, phone, server,
router/WAN router), the position of each switch in the observed topology (access,
distribution, core; spine, leaf, border-leaf), otherwise `unknown`. The hardware model
alone never decides a role. Each decision is recorded in `role_evidence`.

```yaml
# roles.yaml
devices:
  CORE-01: {role: core, site: HQ, group: core}
patterns:                 # fnmatch on the device name or hostname
  "ACC-*": {role: access, site: HQ}
```

## Discovery modes

| Mode | Who is contacted |
|---|---|
| `--seed-only` (default) | the devices you give; their neighbors are drawn, not contacted |
| `--selective` | also the neighbors you choose, in a menu or with `--select`, `--select-category`, `--select-family`, `--select-all` |
| `--recursive` | also the infrastructure neighbors inside `--scope` / `--allow`, round after round |
| `--snapshot`, `--topology` | nobody (offline) |

In every mode: `--deny` (addresses, CIDRs, name patterns) and `--no-ssh-category`,
`--no-ssh-family`, `--no-ssh-vendor` always win; no device is contacted twice, so loops
end; a device that cannot be accessed stays in the topology with the reason
([device states](device-classification.md#device-states)). `Discovery/Collection_Plan.json`
records every decision. Credentials per device: [credential-profiles.md](credential-profiles.md).

`--include-*` / `--exclude-*` and `--view` only change what is drawn, never who is contacted.

## Recursive discovery

`--recursive` collects, in rounds, the infrastructure neighbors discovered in the
previous round, **only** when their management address is inside a `--scope` CIDR
(repeatable). It never connects to every neighbor automatically: without `--scope`
nothing beyond the seeds is contacted. `--max-depth` (1 to 5, default 1) and
`--max-devices` bound the run. Phones, access points, servers and endpoints are never
collected in this mode. Without credential profiles the same credentials are used; nothing
is stored.

## Output

The project folder is described in [topology-workspace.md](topology-workspace.md).
`Topology/topology.json` (schema in [network-diagrams.md](network-diagrams.md)) plus
every format requested with `-F`. The live collection is a normal snapshot in
`Topology_Checks/`, so it can be re-used offline later
(`netfish topology discover --snapshot .../Topology_Checks`).

## Limitations

* Tested only with synthetic topologies (`netfish.topology.synthetic`) and the mock lab
  (`examples/lab/testbed_topology.yaml`); no real device was used for 0.3.2 or 0.3.3. See
  [real-device-testing.md](real-device-testing.md).
* IOS / IOS-XE evidence is the most complete; NX-OS and EOS give links from CDP/LLDP
  and interfaces, with fewer routing and port-channel details.
* vPC / MLAG / VSS peers are recognized as multi-chassis port-channels when both peers
  are collected; their peer-link consistency is not validated yet.

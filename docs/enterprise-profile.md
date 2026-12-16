# Enterprise profile (`--profile enterprise`, 0.3.1)

A full, **read-only** collection for maintenance windows on enterprise campus networks,
focused on Cisco Catalyst (IOS / IOS-XE). Run it with:

```
netfish pre  -hf hosts.txt -u admin --profile enterprise --dry-run   # plan only
netfish pre  -hf hosts.txt -u admin --profile enterprise -o CHG123
netfish post --pre CHG123/Pre_Checks --reuse-pre -o CHG123 --compare
```

The profile file is `src/netfish/profiles/data/enterprise.yaml`
(`netfish profiles show enterprise`). It also has shorter command lists for NX-OS and
EOS; those platforms only get the learn models listed in the
[support matrix](support-matrix.md).

## Classification

| Class | Meaning in the plan |
|---|---|
| Required | missing evidence makes the device `PARTIAL` |
| Optional | a device that rejects it records `UNSUPPORTED`; the device is not failed |
| Capability dependent | runs only when the capability (`stackwise`, `stp`, `bgp`, `poe`, ...) is `ENABLED` or unknown; a capability known to be disabled gives `NOT_APPLICABLE` |
| High cost | large output or CPU on the device (`show interfaces`, `show mac address-table`, `show ip route`, `show logging`); marked in the plan so it can be dropped on very large devices (the per-command `timeout:` of a profile is recorded in the plan but not applied yet in 0.3.1: use `--timeout`) |
| Sensitive | `show running-config`: stored only as the configuration backup (owner-only file permissions where the OS allows it), secrets masked in every report, never parsed or shown as RAW |
| Unsupported | not executed: not listed in the profile (for example `show stackwise-virtual` on a C9300 is a capability probe, and the device answers `% Invalid input`) |

Equivalent spellings (`show interface status` / `show interfaces status`,
`show interface link` / `show interfaces link`) are executed **once per cycle** by the
command registry; both stay in the plan so you can see who asked for them. A PRE output
is never reused as POST evidence: the cache lives only for one collection cycle.

## Commands (IOS-XE)

Commands 1 to 43 are the list requested for the profile; 44 to 58 are the evaluated
extras that were kept. "Parser candidates" is what the parser selector can use on this
installation (`native` ships with netfish, `ntc` needs `netfish[ntc]`, `genie` needs
`netfish[genie]`). "none: RAW evidence" means the output is kept and compared as text,
never as a structured PASS.

| # | Command | Class | Parser candidates (iosxe) | Learn models fed |
|---|---|---|---|---|
| 1 | `show clock` | Required | ntc | - |
| 2 | `show version` | Required | native, ntc | platform |
| 3 | `show inventory` | Required | native, ntc | inventory |
| 4 | `show switch` | Capability dependent (requires stackwise) | native, ntc | stack |
| 5 | `show module` | Capability dependent (requires modular_hardware) | ntc | - |
| 6 | `show environment all` | Optional | native | environment |
| 7 | `show license summary` | Optional | ntc | - |
| 8 | `show interfaces` | High cost | native, ntc | interface_counters, interface_detail |
| 9 | `show interfaces description` | Required | native, ntc | - |
| 10 | `show interfaces counters` | Optional | ntc | - |
| 11 | `show interfaces counters errors` | Optional | native, ntc | - |
| 12 | `show interface status` | Required | native, ntc | interface_status |
| 13 | `show interfaces switchport` | High cost | native, ntc | switchport |
| 14 | `show ip interface brief` | Required | native, ntc | interface |
| 15 | `show vlan brief` | Required | native, ntc | vlan |
| 16 | `show spanning-tree summary` | Capability dependent (requires stp) | native, ntc | stp |
| 17 | `show spanning-tree root` | Capability dependent (requires stp) | native, ntc | stp |
| 18 | `show interfaces trunk` | Required | native, ntc | trunk |
| 19 | `show interfaces link` | Optional | ntc | - |
| 20 | `show interfaces transceiver detail` | High cost | native, ntc | transceiver |
| 21 | `show interface link` | Optional | ntc | - |
| 22 | `show mac address-table` | High cost | ntc | - |
| 23 | `show mac address-table count` | Required | native, ntc | mac_table |
| 24 | `show ip arp` | Required | native, ntc | arp |
| 25 | `show ip arp inspection interfaces` | Optional | native, ntc | dai |
| 26 | `show ip route` | High cost | native, ntc | routing |
| 27 | `show ip route summary` | Required | ntc | - |
| 28 | `show ip protocols` | Required | none: RAW evidence | - |
| 29 | `show ip bgp summary` | Capability dependent (requires bgp) | native, ntc | bgp |
| 30 | `show cdp neighbors` | Required | ntc | - |
| 31 | `show cdp neighbors detail` | Required | native, ntc | cdp |
| 32 | `show lldp neighbors` | Optional | ntc | - |
| 33 | `show lldp neighbors detail` | Optional | native, ntc | lldp |
| 34 | `show etherchannel summary` | Capability dependent (requires etherchannel) | native, ntc | etherchannel |
| 35 | `show port-security` | Optional | native | port_security |
| 36 | `show power inline` | Capability dependent (requires poe) | native, ntc | poe |
| 37 | `show authentication sessions` | Optional | native, ntc | auth_sessions |
| 38 | `show ip dhcp snooping` | Optional | native | dhcp_snooping |
| 39 | `show ip dhcp snooping binding` | Optional | native, ntc | dhcp_snooping_bindings |
| 40 | `show device-tracking database` | Optional | native | device_tracking |
| 41 | `show processes cpu sorted` | Required | native, ntc | - |
| 42 | `show processes memory sorted` | Required | native, ntc | - |
| 43 | `show running-config` | Sensitive | RAW only | - |
| 44 | `show spanning-tree detail` | Capability dependent (requires stp) | ntc | - |
| 45 | `show spanning-tree inconsistentports` | Capability dependent (requires stp) | ntc | - |
| 46 | `show lacp neighbor` | Capability dependent (requires lacp) | none: RAW evidence | - |
| 47 | `show lacp internal` | Capability dependent (requires lacp) | none: RAW evidence | - |
| 48 | `show ip ospf neighbor` | Capability dependent (requires ospf) | native, ntc | ospf |
| 49 | `show ip ospf interface brief` | Capability dependent (requires ospf) | ntc | - |
| 50 | `show ip eigrp neighbors` | Capability dependent (requires eigrp) | native, ntc | eigrp |
| 51 | `show standby brief` | Capability dependent (requires hsrp) | native, ntc | hsrp |
| 52 | `show vrrp brief` | Capability dependent (requires vrrp) | native, ntc | vrrp |
| 53 | `show vrf` | Optional | ntc | - |
| 54 | `show ntp status` | Optional | native | ntp |
| 55 | `show ntp associations` | Optional | none: RAW evidence | - |
| 56 | `show redundancy` | Optional | ntc | - |
| 57 | `show switch stack-ports summary` | Capability dependent (requires stackwise) | none: RAW evidence | - |
| 58 | `show logging` | High cost | RAW only | - |

## Evaluated extras not added

| Command | Decision |
|---|---|
| `show stackwise-virtual` | capability probe only (StackWise Virtual on C9400/C9500/C9600); not a profile command |
| `show interfaces status err-disabled` | covered by `show interface status` (status `err-disabled`) |
| `show tech-support` | too costly and mostly sensitive for a change window |

## Evidence

Every parser used by the profile is tested with **synthetic** outputs written in the
documented Catalyst format (`tests/fixtures/iosxe/*/synthetic_c9300_stack`, see
`tests/fixtures/iosxe/SYNTHETIC.md`) and the offline lab `examples/lab/mocks/ACC-SW1`.
None of them is a capture from a real device; see [testing.md](testing.md) for the
manual validation procedure on real hardware.

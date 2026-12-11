# Device capabilities

Netfish keeps three levels apart for every capability:

| Level | Source | Example |
|---|---|---|
| hardware | the model family the device reports | a C9300 can be stacked |
| software | the platform (OS) | NX-OS supports vPC |
| operational | a read-only command on the device | `show switch` lists 3 members |

An operational answer always wins. Nothing is assumed from the platform or the family
alone: not every Nexus runs vPC, not every Catalyst 9300 is stacked, not every BIG-IP
has LTM and DNS provisioned.

## States

| State | Meaning |
|---|---|
| `ENABLED` | Running or configured now (with the evidence line) |
| `DISABLED` | Present but turned off (for example an NX-OS feature) |
| `NOT_CONFIGURED` | The device says it is not configured |
| `UNSUPPORTED` | The hardware or software cannot do it (for example vPC on IOS-XE) |
| `SUPPORTED` | Hardware/software can do it; the operational state was not checked |
| `UNKNOWN` | Not enough information |
| `DETECTION_FAILED` | The detection command failed (transport, authorization or privilege error) |

A detection command that fails is `DETECTION_FAILED`, never `NOT_CONFIGURED`.
Authorization and privilege rejections are also `DETECTION_FAILED`. Absence from
`show ip protocols` is `UNKNOWN`, because routing instances that live only in a VRF are
not listed there.

## Capabilities

`switching`, `routing`, `stackwise`, `stack_power`, `stackwise_virtual`, `chassis`,
`modular_hardware`, `redundancy`, `dual_supervisor`, `poe`, `etherchannel`, `lacp`,
`stp`, `vlan`, `trunk`, `vrf`, `ospf`, `bgp`, `eigrp`, `isis`, `hsrp`, `vrrp`, `glbp`,
`vpc`, `vxlan`, `evpn`, `nve`, `fex`, `mlag`, `ntp`, `aaa`, `tacacs`, `radius`, `snmp`,
`ltm`, `gslb`, `bigip_dns`, `sdwan`, `vpn`.

Not every capability has an operational detector yet; those stay at the hardware or
software level (`SUPPORTED`, `UNSUPPORTED` or `UNKNOWN`).

## Operational detectors

| Platform | Command | Capabilities |
|---|---|---|
| ios, iosxe | `show ip protocols` | ospf, bgp, eigrp, isis, routing |
| iosxe | `show switch` | stackwise |
| iosxe | `show stackwise-virtual` | stackwise_virtual |
| ios, iosxe | `show redundancy` | redundancy, dual_supervisor |
| ios, iosxe | `show power inline` | poe |
| ios, iosxe | `show etherchannel summary` | etherchannel, lacp |
| ios, iosxe | `show standby brief`, `show vrrp brief` | hsrp, vrrp |
| ios, iosxe | `show vrf` | vrf |
| ios, iosxe | `show running-config \| include ^aaa new-model\|^ntp \|^snmp-server\|^tacacs\|^radius` | aaa, ntp, snmp, tacacs, radius |
| nxos | `show feature` | bgp, ospf, eigrp, isis, hsrp, vrrp, vpc, lacp, nve, vxlan, tacacs, fex |
| eos | `show mlag`, `show ip bgp summary` | mlag, bgp |
| f5 | `tmsh list sys provision` | ltm, gslb, bigip_dns |

Evidence taken from the running configuration keeps only the keyword
(`snmp-server ...`), so community strings and server keys never reach
`Capabilities.json` or the cache.

## Hardware families

Families are matched from the model string. Families exercised by the synthetic
fixtures in the test suite (`netfish.capabilities.VERIFIED_FAMILIES`): Catalyst 2960,
Catalyst 9300, Catalyst 9400, Catalyst 9500, Nexus 9300, Nexus 9500, ISR, Arista 7000,
BIG-IP. Other families (Catalyst 3650/3850/4500/6500/6800/9200/9600/8000, Nexus
3000/5000/6000/7000, ASR, NCS, ASA, Firepower, Juniper MX/EX/QFX/SRX, FortiGate, Palo
Alto, and virtual platforms such as C8000V, CSR1000V, Nexus 9000v, vEOS and BIG-IP VE)
are recognized from their model naming only. The fixtures are not captures from real
devices.

## Capability-aware profiles

A profile command can declare what it needs:

```yaml
commands:
  iosxe:
  - command: show switch
    optional: true
    requires: [stackwise]
  - command: show stackwise-virtual
    families: ["Catalyst 9500", "Catalyst 9600"]
  - command: show platform hardware chassis active qfp
    models: ["C8*", "ISR4*"]
```

* `requires`: if a capability is `DISABLED`, `NOT_CONFIGURED` or `UNSUPPORTED`, the
  command is skipped as not applicable (recorded in the snapshot's skipped list). If it
  is unknown, the command runs as optional: a rejection is a skip, not a failure.
* `models` / `families`: shell-style patterns; when the model or family is unknown the
  command is skipped and the reason says so.

When a profile uses `requires` and the device has no capabilities yet (no discovery
run), `pre` runs the detectors for that device first. They are read-only. The
`upgrade` and `datacenter` profiles use `requires` for `show switch`, `show vpc`,
`show fex`, `show nve ...` and `show bgp l2vpn evpn summary`.

## Python API

```python
from netfish.capabilities import detect_capabilities, as_states

caps = detect_capabilities("iosxe", identity, run=device.execute)
print(as_states(caps)["stackwise"])   # CapabilityState.ENABLED
print(caps["stackwise"].evidence)     # "3 stack members"
```

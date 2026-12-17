# Supported commands matrix (0.3.2, IOS-XE)

This table is generated from the parser registry (`netfish parser coverage --os iosxe`)
and from parsing the **synthetic** offline lab outputs in `examples/lab/mocks/ACC-SW1`
(hand-written in the shape of a Catalyst 9300 stack running 17.9; not captures from a
real device). It says which parser netfish *would* use and whether that parser handles
the synthetic sample. It is **not** a certification on real hardware or on every
IOS-XE release.

- Commands 1 to 43 are the benchmark list of the `enterprise` profile; 44 to 58 are
  the evaluated extras already in the profile (see [enterprise-profile.md](enterprise-profile.md)).
  `P1` rows are extra commands evaluated for 0.3.2 that are not in the profile.
- **Classification** is the first backend in the default order
  (`user, native, genie_native, plugin, ntc, genie`): `NATIVE` (netfish's own
  parser), `GENIE_DERIVED` (netfish code derived from genieparser, Apache-2.0, no
  Genie install), `NTC` (needs `pip install netfish[ntc]`), `RAW_ONLY` (kept as RAW
  evidence by design and compared line by line or per configuration section), `NO_PARSER`
  (no parser yet: the RAW output is compared line by line, validation `UNVERIFIED`).
- **Schema catalog**: `yes` means the command has a shared netfish schema
  (`parsing/data/schemas.yaml`) so native, Genie-derived and NTC results are
  comparable with each other; `generic` means the result is compared only against a
  result of the *same* parser (a different parser makes the comparison `UNVERIFIED`).
- **Synthetic lab result**: status of the selector on the lab output. `VALID_EMPTY`
  rows are features that are not configured in the lab (BGP, OSPF).
- Without `ntc-templates` installed, rows whose only candidate is `ntc` fall back to
  RAW comparison.

| # | Command | Classification | Parser candidates (in order) | Schema catalog | Synthetic lab result |
|---|---|---|---|---|---|
| 1 | `show clock` | NTC | ntc | yes | PARSED (ntc) |
| 2 | `show version` | NATIVE | native, ntc | yes | PARSED (native) |
| 3 | `show inventory` | NATIVE | native, ntc | yes | PARSED (native) |
| 4 | `show switch` | NATIVE | native, ntc | yes | PARSED (native) |
| 5 | `show module` | NTC | ntc | generic | PARSED (ntc) |
| 6 | `show environment all` | NATIVE | native | generic | PARSED (native) |
| 7 | `show license summary` | GENIE_DERIVED | genie_native, ntc | yes | PARSED (genie_native) |
| 8 | `show interfaces` | NATIVE | native, ntc | generic | PARSED (native) |
| 9 | `show interfaces description` | NATIVE | native, ntc | yes | PARSED (native) |
| 10 | `show interfaces counters` | GENIE_DERIVED | genie_native, ntc | yes | PARSED (genie_native) |
| 11 | `show interfaces counters errors` | NATIVE | native, ntc | generic | PARSED (native) |
| 12 | `show interface status` | NATIVE | native, ntc | yes | PARSED (native) |
| 13 | `show interfaces switchport` | NATIVE | native, ntc | yes | PARSED (native) |
| 14 | `show ip interface brief` | NATIVE | native, ntc | yes | PARSED (native) |
| 15 | `show vlan brief` | NATIVE | native, ntc | yes | PARSED (native) |
| 16 | `show spanning-tree summary` | NATIVE | native, ntc | generic | PARSED (native) |
| 17 | `show spanning-tree root` | NATIVE | native, ntc | yes | PARSED (native) |
| 18 | `show interfaces trunk` | NATIVE | native, ntc | generic | PARSED (native) |
| 19 | `show interfaces link` | GENIE_DERIVED | genie_native, ntc | yes | PARSED (genie_native) |
| 20 | `show interfaces transceiver detail` | NATIVE | native, ntc | generic | PARSED (native) |
| 21 | `show interface link` | GENIE_DERIVED | genie_native, ntc | yes | PARSED (genie_native) |
| 22 | `show mac address-table` | NTC | ntc | generic | PARSED (ntc) |
| 23 | `show mac address-table count` | NATIVE | native, ntc | generic | PARSED (native) |
| 24 | `show ip arp` | NATIVE | native, ntc | yes | PARSED (native) |
| 25 | `show ip arp inspection interfaces` | NATIVE | native, ntc | generic | PARSED (native) |
| 26 | `show ip route` | NATIVE | native, ntc | generic | PARSED (native) |
| 27 | `show ip route summary` | NTC | ntc | generic | PARSED (ntc) |
| 28 | `show ip protocols` | NO_PARSER | - | generic | NO_PARSER |
| 29 | `show ip bgp summary` | NATIVE | native, ntc | generic | VALID_EMPTY |
| 30 | `show cdp neighbors` | NTC | ntc | generic | PARSED (ntc) |
| 31 | `show cdp neighbors detail` | NATIVE | native, ntc | yes | PARSED (native) |
| 32 | `show lldp neighbors` | NTC | ntc | generic | PARSED (ntc) |
| 33 | `show lldp neighbors detail` | NATIVE | native, ntc | yes | PARSED (native) |
| 34 | `show etherchannel summary` | NATIVE | native, ntc | yes | PARSED (native) |
| 35 | `show port-security` | NATIVE | native | generic | PARSED (native) |
| 36 | `show power inline` | NATIVE | native, ntc | generic | PARSED (native) |
| 37 | `show authentication sessions` | NATIVE | native, ntc | yes | PARSED (native) |
| 38 | `show ip dhcp snooping` | NATIVE | native | generic | PARSED (native) |
| 39 | `show ip dhcp snooping binding` | NATIVE | native, ntc | yes | PARSED (native) |
| 40 | `show device-tracking database` | NATIVE | native | yes | PARSED (native) |
| 41 | `show processes cpu sorted` | NATIVE | native, ntc | generic | PARSED (native) |
| 42 | `show processes memory sorted` | NATIVE | native, ntc | generic | PARSED (native) |
| 43 | `show running-config` | RAW_ONLY - sensitive or declared RAW evidence (registry); compared per configuration section | - | generic | RAW_ONLY |
| 44 | `show spanning-tree detail` | NTC | ntc | generic | PARTIALLY_PARSED (ntc) |
| 45 | `show spanning-tree inconsistentports` | NTC | ntc | generic | VALID_EMPTY (ntc) |
| 46 | `show lacp neighbor` | GENIE_DERIVED | genie_native | yes | PARSED (genie_native) |
| 47 | `show lacp internal` | GENIE_DERIVED | genie_native | yes | PARSED (genie_native) |
| 48 | `show ip ospf neighbor` | NATIVE | native, ntc | generic | VALID_EMPTY (ntc) |
| 49 | `show ip ospf interface brief` | NTC | ntc | generic | VALID_EMPTY (ntc) |
| 50 | `show ip eigrp neighbors` | NATIVE | native, ntc | yes | PARSED (native) |
| 51 | `show standby brief` | NATIVE | native, ntc | yes | PARSED (native) |
| 52 | `show vrrp brief` | NATIVE | native, ntc | generic | PARSED (native) |
| 53 | `show vrf` | NTC | ntc | generic | PARSED (ntc) |
| 54 | `show ntp status` | NATIVE | native | generic | PARSED (native) |
| 55 | `show ntp associations` | GENIE_DERIVED | genie_native | yes | PARSED (genie_native) |
| 56 | `show redundancy` | NTC | ntc | generic | PARSED (ntc) |
| 57 | `show switch stack-ports summary` | GENIE_DERIVED | genie_native | yes | PARSED (genie_native) |
| 58 | `show logging` | RAW_ONLY - sensitive or declared RAW evidence (registry) | - | generic | RAW_ONLY |
| P1 | `show stack-power detail` | NTC | ntc | generic | no fixture |
| P1 | `show power inline detail` | NTC | ntc | generic | no fixture |
| P1 | `show access-session` | NATIVE | native, ntc | generic | no fixture |
| P1 | `show device-tracking policies` | GENIE_DERIVED | genie_native | yes | no fixture |
| P1 | `show policy-map interface` | NTC | ntc | generic | no fixture |

## Known gaps

- `show ip protocols`: no parser. The genieparser `ShowIpProtocols` class was evaluated
  but not adapted (about 900 lines, depends on `netaddr`/`xmltodict` and on routing
  protocol sub-parsers); it is compared as RAW (validation `UNVERIFIED`).
- `show spanning-tree detail`: the NTC template parses only part of the lab output
  (`PARTIALLY_PARSED`); the RAW output is compared as well.
- `show device-tracking policies`, `show access-session`, `show stack-power detail`,
  `show power inline detail`, `show policy-map interface`: a parser exists but there
  is no lab fixture, so they are untested in netfish.
- `show running-config` and `show logging` are RAW only by design (sensitive / volatile).
- NX-OS, EOS and the other platforms keep the 0.3.1 coverage (see
  [support-matrix.md](support-matrix.md)); the Genie-derived parsers are IOS-XE (and
  IOS where noted) only.

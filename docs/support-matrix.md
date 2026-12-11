# Support matrix

## Support levels (0.3.0)

`netfish support` prints the level of every platform and `netfish support --json` the
evidence for each level. The levels are cumulative steps, and a platform is never
described as fully supported because a session can be opened:

| Level | Meaning | Evidence used |
|---|---|---|
| DISCOVERY | the platform can be identified | fingerprint + identity; "tested with fixtures" or "pattern only" |
| CONNECT | a connection driver is mapped | Netmiko driver name (not verified on every model/release) |
| EXECUTE | read-only commands can be sent | snapshot read-only command filter |
| RAW | raw collection | raw outputs saved in snapshots |
| PARSE | structured parsers | native parser routes |
| LEARN | operational feature models | learn features for the platform |
| VALIDATE | validation rules | rules evaluate learned features |
| ASSURANCE | verified PRE/POST workflow | PRE/POST/compare/report exercised in the test suite (mock lab) |

| Platform | Highest level in 0.3.0 | Notes |
|---|---|---|
| IOS-XE | ASSURANCE (mock-tested) | |
| Arista EOS | ASSURANCE (mock-tested) | |
| IOS, NX-OS | VALIDATE | parsers and features tested with fixtures |
| F5 BIG-IP | VALIDATE | `pool` feature only (TTP template) |
| IOS-XR, ASA, Junos, FortiOS, PAN-OS | RAW | identification pattern and driver mapping only: no parsers or features yet |

None of these levels has been verified by the project against real devices of every
model and software release; fixtures are samples in the documented output format.

## Features per platform

What `device.learn()` / `netfish pre|post -f ...` can collect per platform, and the
evidence behind each parser. "Native" parsers ship with netfish and need neither Genie
nor pyATS (they work the same on Windows). Genie is used only as a fallback for commands
without a native parser, when `netfish[genie]` is installed.

| Feature | IOS / IOS-XE | EOS | NX-OS | F5 |
|---|---|---|---|---|
| `interface` | native | native | native | |
| `platform` | native | native | native | |
| `routing` | native | native | native | |
| `bgp` | native | native | native | |
| `ospf` | native | native | native | |
| `vlan` | native | native | native | |
| `arp` | native | native | native | |
| `acl` | native | native | native | |
| `pool` | | | | native (TTP template) |

`netfish features list` and `netfish parsers list` print what the installed version
supports.

## Evidence

Every parser is tested against sample outputs in `tests/fixtures/` (parser level) and
`tests/learn_fixtures/` (feature level). These samples follow the documented output
format of each platform, but they are **not** captures from production devices, so a
real device can still print something the samples do not cover (another release, a rare
column value). When a parser does not understand a line, the item is reported as
`PARSE_ERROR` or `MISSING_DATA`, never as "no changes", and the raw output is kept in
the snapshot so it can be re-parsed later with `netfish reparse`.

NX-OS: on the same sample text, the `arp`, `bgp`, `ospf` and `routing` features built from
the native parsers are equal to those built from Genie's parsers
(`tests/test_nxos_native.py`, run in CI with Genie installed). Known, intentional
differences:

- `vlan`: Genie reports the `suspend` status of a VLAN without ports as a port named
  `pend`; the native parser reports no ports.
- `acl`: Genie drops named ports (`eq bgp`); the native parser keeps the entry text as
  printed by the device.

To raise the evidence level for your network, add sanitized captures from your devices
under `tests/learn_fixtures/<os>/` with a test case, or send them upstream.

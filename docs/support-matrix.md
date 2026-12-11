# Support matrix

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

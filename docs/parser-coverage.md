# Parser coverage

Netfish parses command output with its own native parsers and, when `netfish[genie]`
is installed, with the Genie parser library (without pyATS). Everything else is saved
as RAW evidence: it can be diffed as text but is never presented as parsed data.

## `netfish parsers list`

All native parsers per platform.

## `netfish parsers audit`

```console
netfish parsers audit --os iosxe -cf commands.txt [--json audit.json] [--min-coverage 80]
```

Nothing is executed on any device. For each command:

| Status | Meaning |
|---|---|
| `NATIVE` | A Netfish parser exists (module shown) |
| `GENIE` | No native parser; a Genie parser exists (genie installed) |
| `RAW_ONLY` | No parser: the output is kept as raw evidence only |
| `RAW_ONLY?` | No native parser and genie is not installed, so Genie was not checked |
| `REJECTED` | Not a read-only command; snapshots never run it |

The audit also shows which learn features use each command. `--min-coverage` exits 1
when the parsed share of the read-only commands is below the given percent.

## `netfish parsers test`

```console
netfish parsers test --os iosxe -c "show version" -f output.txt [--json out.json] [--genie]
```

Runs the parser on a saved output and prints the parsed data.

| Exit | When |
|---|---|
| 0 | The parser produced data |
| 1 | The output is a device error (`% Invalid input`, authorization...), is empty, or failed to parse or validate |
| 2 | The file cannot be read, or `--genie` without genie installed |
| 4 | No parser exists for the command |

## Native parsers added in 0.3.0

| Platform | Command | Notes |
|---|---|---|
| ios, iosxe | `show processes cpu [sorted]` | Utilization summary line only |
| ios, iosxe | `show processes memory [sorted]` | Pool summary lines only |
| nxos | `show system resources` | Load, processes, CPU states, memory; not per-CPU lines |

Each has a golden test in `tests/fixtures/<os>/<command>/`. To add a parser, add a
module under `src/netfish/parsers/<os>/` and a golden case folder with `input.txt` and
`expected.json`.

## Parser selection (0.3.1)

Every executed command goes through the parser selector, in this order (change it with
`--parser-order` or `NETFISH_PARSER_ORDER`):

1. `native` - parsers shipped with netfish;
2. `plugin` - third-party parsers registered with the `netfish.parsers` entry point;
3. `ntc` - NTC TextFSM templates (`netfish[ntc]`), stored as `{"rows": [...]}`;
4. `genie` - Genie parser library without pyATS (`netfish[genie]`);
5. RAW - no parser: kept and compared as text, never presented as parsed.

Learn models use only the schema-compatible candidates (`native`, `plugin`, `genie`).

| Status | Meaning |
|---|---|
| `PARSED` | a parser produced data (table outputs: at least 60 % of the rows found, heuristic) |
| `PARTIALLY_PARSED` | data, but rows of the output are missing from it, or no entries in a long output |
| `VALID_EMPTY` | the output has no data lines and a parser recognized it, or the device says the feature is not enabled (`% BGP not active`, ...) |
| `NO_PARSER` | no candidate for this platform and command |
| `PARSE_ERROR` | candidates exist and all failed on an output with data |
| `RAW_ONLY` | sensitive or declared RAW-only in the command registry (`show running-config`, `show logging`) |

A command the device **rejects** (`% Invalid input`) is `UNSUPPORTED` at collection
level and is counted apart: it is never a parse error.

## `netfish parsers coverage --snapshot` (0.3.1)

What a saved snapshot actually parsed: per device and platform, executed vs unsupported
vs failed commands, the parser outcomes above, model completeness, which models are
compared with semantic rules / counter deltas / plain diff, and a "where to extend" list.
`--json FILE` writes it as JSON. It also appears in the HTML/Excel reports.

## Coverage matrix: enterprise profile on the synthetic C9300 lab

Real result of `netfish parsers coverage -s` on a PRE of `examples/lab`
(`--profile enterprise`, 58 commands executed, 1 rejected by the device):

| Outcome | Commands |
|---|---|
| PARSED | 45 |
| PARTIALLY_PARSED | 2 (`show interfaces counters` - NTC template, `show spanning-tree detail` - NTC template) |
| VALID_EMPTY | 4 (`show ip bgp summary` with BGP not active, empty OSPF outputs, ...) |
| NO_PARSER | 5 (`show ip protocols`, `show lacp neighbor`, `show lacp internal`, `show ntp associations`, `show switch stack-ports summary`) |
| PARSE_ERROR | 1 (`show license summary`: the NTC template does not match the 17.x layout of the sample) |
| RAW_ONLY | 1 (`show logging`; `show running-config` is the backup) |
| UNSUPPORTED | 1 (`show stackwise-virtual` capability probe on a C9300) |
| Parse coverage | 86 % |

All 30 learn models of the profile were built COMPLETE on this lab. These numbers come
from **synthetic** outputs (see `tests/fixtures/iosxe/SYNTHETIC.md`); a real device can
print variants the samples do not cover. Run `netfish parsers coverage -s` on your own
snapshots to see the real coverage.

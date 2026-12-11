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

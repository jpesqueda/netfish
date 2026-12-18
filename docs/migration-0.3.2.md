# Upgrading from 0.3.1 to 0.3.2

0.3.2 keeps the 0.3.1 commands, options, profiles, snapshots (schema 2, additive keys)
and reports. What changes for you:

1. **A command file without a profile now means "only these commands".**
   `netfish pre -t tb.yaml -cf commands.txt` no longer adds the default features
   (`interface`, `platform`). Learn models that the listed commands can feed are still
   built (marked `auto`). To keep the 0.3.1 behavior add `-f interface platform`, or use
   a profile.
2. **`netfish post --pre DIR`** with no `-ho`/`-hf`/`-t` now implies `--reuse-pre` and
   writes the POST next to the PRE. Giving hosts or a testbed works as before.
3. **Parser order** is now `user, native, genie_native, plugin, ntc, genie`. Commands
   that 0.3.1 parsed with NTC or not at all are now parsed by the Genie-derived parsers:
   `show lacp internal`, `show lacp neighbor`, `show interfaces link`,
   `show interfaces counters`, `show ntp associations`,
   `show switch stack-ports summary`, `show license summary`,
   `show device-tracking policies`. Their `parsed/` data has the Genie shape instead of
   NTC rows. These commands are in the schema catalog, so a 0.3.1 PRE (NTC) and a 0.3.2
   POST (Genie-derived) are still compared field by field. For other commands, run
   `netfish parser reparse --snapshot OLD_PRE` to re-parse the old PRE offline.
   `--parser-order native,plugin,ntc,genie` restores the 0.3.1 order.
4. **Parse statuses**: new `UNSUPPORTED` (the device answered with a CLI error). An
   empty parser result for text that is not an empty table is now `PARSE_ERROR`
   (0.3.1 could call it `VALID_EMPTY`). Parser coverage excludes `RAW_ONLY` and
   `UNSUPPORTED` from the denominator (formula printed in the report).
5. **Comparison**: a new `Command comparison` block and `Command comparison status:`
   line. As in 0.3.1, the exit code can only get stricter: a command `FAIL` gives 1,
   an `UNVERIFIED` command turns an otherwise clean comparison into 4. Pipelines that
   compare snapshots with commands that have no parser and differ will see `CHANGE`
   (exit 1, as any change) with validation `UNVERIFIED`.
6. **Reports**: HTML *Command comparison* section, Excel sheets *Command comparison*,
   *Object changes*, *RAW differences*, *Coverage summary*, JSON keys
   `command_comparison` and `command_status`.
7. **`netfish parser test`** (alias of `netfish parsers test`) now uses the hybrid
   selector and prints the candidates tried; exit 0 parsed, 1 parse error, 4 no parser
   or partial. `netfish parsers ...` keeps working.
8. **Interactive mode**: PRE asks Default / Custom Commands / Profile-based; POST asks
   Reuse PRE / Custom Commands / Profile-based; Parser Tools has Find, Coverage and
   Register entries. Scripts that fed answers to the menu by position need updating.
9. **Policy**: `--assurance-policy` files accept a `commands:` section
   (see [snapshot-comparison.md](snapshot-comparison.md)); 0.3.1 files load unchanged.
10. **Snapshots**: `netfish parser reparse` adds a `reparse` manifest key; older netfish
    versions ignore it.

11. **`netfish topology` and `netfish diagram`** are now real commands (0.3.1 printed
    "planned"). Scripts that relied on their exit code 2 must be updated. The
    `netfish.topology` contracts of 0.3.1 (`Node`, `Link`, `Topology`, protocols) are
    kept; the new models are `NetworkTopology`, `DeviceNode`, `TopologyLink`.
    `netfish drift` is still planned (0.4.0).
12. **Main menu**: new entries `[10]` and `[11]`; Parser Tools has the 0.3.2 layout
    (1–7) and the previous tools under `[8] More Parser Tools`.
13. **Per-command timeouts** from profiles and command files are now applied (0.3.1
    only recorded them). An explicit `timeout:` replaces the registry's recommended
    value; otherwise the larger of `--timeout` and the recommendation is used.
14. New built-in profile `topology`; new activity phase folder `Topology_Checks`.

No new required dependency. The diagram exporters use only the standard library;
Excel needs `[excel]`, PNG needs `cairosvg`. NTC (`[ntc]`) and Genie (`[genie]`) stay optional.

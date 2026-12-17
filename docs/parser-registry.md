# Hybrid parser engine and parser registry (0.3.2)

Netfish parses a command output **once it has been collected**: parsing never runs a
command again, and every backend receives the same RAW text.

## Backends and default order

| Order | Backend | Where it comes from | Extra install |
|---|---|---|---|
| 1 | `user` | parser directories you registered (`netfish parser register DIR`) | none (`textfsm` for TextFSM definitions) |
| 2 | `native` | `netfish.parsers` (netfish's own code) | none |
| 3 | `genie_native` | `netfish.genie_derived`: parsers derived from genieparser, adapted to `parse(raw_output)` | none (no pyATS / Genie / Unicon) |
| 4 | `plugin` | third-party packages declaring the `netfish.parsers` entry point | the plugin |
| 5 | `ntc` | NTC Templates (TextFSM) | `pip install netfish[ntc]` |
| 6 | `genie` | the real `genie.libs.parser` | `pip install netfish[genie]` (optional) |
| - | RAW | when nothing parses: the RAW output is kept and compared line by line | none |

Change the order with `--parser-order user,native,ntc` (collection and `parser
reparse`) or `$NETFISH_PARSER_ORDER`. Unknown names are rejected.

## Parse statuses

| Status | Meaning |
|---|---|
| `PARSED` | a parser returned a non-empty model |
| `PARTIALLY_PARSED` | the parser left part of the output unparsed (the RAW is compared too) |
| `VALID_EMPTY` | the output is a legitimately empty answer (empty table with headers, "feature not enabled") |
| `NO_PARSER` | no backend has a parser for this platform/command |
| `PARSE_ERROR` | every candidate failed, or returned an empty result for text that is not an empty table |
| `RAW_ONLY` | declared RAW evidence in the command registry (sensitive or volatile) |
| `UNSUPPORTED` | the device answered with a CLI error (`% Invalid input ...`) |

An empty `{}` or `[]` is **not** success by itself: it is `VALID_EMPTY` only when the
output looks like an empty table or a known "not enabled" answer.

## Registry metadata

`netfish parser list --json` and `netfish parser find --os OS -c CMD` show, per parser:
ID, command, canonical command and aliases (from the command registry), vendor, OS,
platforms, backend, parser version, schema and schema version, primary key, fields,
source module or template, license, priority, tested fixtures, limitations and, for
Genie-derived parsers, the provenance (genieparser file, class, revision and the list
of modifications).

## Schemas and comparability

Every successful result is normalized (`netfish.normalize`, `parsing/schemas.py`):
interface names are expanded (`Gi1/0/1` -> `GigabitEthernet1/0/1`), MAC addresses
become `aa:bb:cc:dd:ee:ff`, states map to `up`/`down`, numbers and speeds become
integers; a missing value stays `None` (never `0`). Commands in the schema catalog
(`parsing/data/schemas.yaml`) map every backend to one schema, so a PRE parsed by NTC
and a POST parsed natively are still compared field by field. Other commands get a
`generic:<parser>` schema: they compare only with the same parser, otherwise the
comparison is `UNVERIFIED` with a hint to run `netfish parser reparse`.

## CLI

```
netfish parser list     [--os iosxe] [--backend genie_native] [--all] [--json FILE]
netfish parser find     --os iosxe -c "show lacp internal"
netfish parser test     --os iosxe -c "show lacp neighbor" --raw output.txt [--backend ntc]
netfish parser coverage --os iosxe -cf commands.txt          # theoretical
netfish parser coverage --snapshot ./out/Pre_Checks          # what really happened
netfish parser reparse  --snapshot ./out/Pre_Checks [-o DIR] [--parser-order ...]
netfish parser register DIR [--trust-python] | unregister DIR | dirs | schemas
```

`netfish parsers ...` still works. None of these commands connects to a device.

## Coverage formula

`parser coverage = (PARSED + VALID_EMPTY + PARTIALLY_PARSED) / eligible`, where
`eligible` = successful collections minus `RAW_ONLY` and `UNSUPPORTED` outputs. The
report also gives the totals (requested, successful and failed collections, each
status) and breakdowns by backend, model and command.

## Offline re-parse

`netfish parser reparse --snapshot DIR` writes a **new** snapshot (the original is not
touched unless `--overwrite`) with the same RAW files and checksums, re-parsed with the
current parsers, and records under `reparse` in the manifest: when, the source
snapshot, netfish/parser versions, parser order and, per command, the original and new
status, parser, parser version and schema.

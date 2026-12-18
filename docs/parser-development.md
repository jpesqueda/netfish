# Parser development guide (0.3.2)

## 1. User-defined parsers (no netfish code change)

Create a directory with YAML definitions and register it:

```yaml
# ~/netfish-parsers/acme.yaml
parsers:
  - id: acme.widgets
    command: show widgets
    aliases: [show widget]
    platforms: [iosxe]
    type: regex                       # regex | textfsm | python
    record: '^(?P<name>\S+)\s+(?P<count>\d+)$'
    types: {count: int}
    primary_key: [name]
    schema: acme.widgets.v1           # optional
```

```
netfish parser register ~/netfish-parsers
netfish parser test --os iosxe -c "show widgets" --raw sample.txt
```

- `regex` and `textfsm` parsers return `{"rows": [...]}`; `primary_key` identifies a
  row in comparisons.
- `type: python` (`module:` + `class:` with `parse(output) -> dict`) runs arbitrary
  code, so it is loaded **only** from a directory registered with
  `netfish parser register DIR --trust-python`. Python definitions found anywhere else
  are reported and ignored. Nothing is ever loaded from the current directory or from
  a snapshot.
- Commands must be read-only; templates and modules must live inside the directory.
- Directories: `netfish parser register` (stored in `~/.netfish/parsers.yaml` or
  `$NETFISH_CONFIG_DIR`), `$NETFISH_PARSER_DIRS` and `--parser-dir`.
- User parsers are first in the default order, so they override a built-in parser.

## 2. Native parsers

See "Adding a parser" in the README: a `BaseParser` subclass with `os`, `commands`
(placeholders like `{vlan}` allowed), a pydantic `schema` and `parse(output)`; add a
fixture pair under `tests/fixtures/<os>/<command>/` and, for comparison across
backends, an entry in `src/netfish/parsing/data/schemas.yaml`.

## 3. Genie-derived parsers

`src/netfish/genie_derived/` holds parsers adapted from genieparser (Apache-2.0):

1. Copy the class logic, not the pyATS plumbing: `cli(output=...)` becomes
   `parse(output)`, `self.device.execute` is never called, `MetaParser` is replaced by
   `GenieDerivedParser`.
2. Keep the header: original file, classes, genieparser revision (commit + date),
   the copyright line and the Apache-2.0 reference; list every change in the
   class's `modifications` tuple.
3. Keep the Genie schema in `genie_schema` (validated with `netfish.genie_compat`) so
   the output stays Genie compatible; fill `tested_on` and `limitations` honestly.
4. Add a fixture and a test; add the command to the schema catalog when it should be
   comparable with NTC or native results.
5. Do not copy genieparser test outputs taken from real devices into netfish without
   checking they carry no customer data.

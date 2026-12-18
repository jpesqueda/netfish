# Snapshot comparison (0.3.2)

`netfish compare --pre PRE --post POST` (or `netfish post ... --compare`) compares
offline, without connecting. On top of the 0.3.1 output (RAW diff, semantic
comparison of learn models, identity verification) 0.3.2 adds a **command
comparison** per device and command.

## How each command is compared

1. **Execution**: both sides must have succeeded. A command missing or failed on one
   side is `UNVERIFIED` ("missing evidence"); unsupported on both sides is
   `NOT_APPLICABLE`. A command collected only as evidence for a learn feature is
   reused and parsed at comparison time.
2. **Structured** (method `STRUCTURED`): when both sides parsed and normalize to the
   same schema, objects are matched by their primary key (interface, VLAN, MAC+VLAN,
   neighbor, peer ...) - never by row order - and each field is classified:
   - `volatile` (clock, ages, timers): recorded, never a change;
   - `counter`: a decrease means a reset -> `WARNING`;
   - `error_counter` (CRC, input/output errors, drops ...): an increase above
     `error_counter_threshold` (default 0) -> `WARNING`;
   - `uptime`: a decrease means a reload or flap -> `WARNING`;
   - catalog `critical` transitions (for example `oper_status up -> down`) -> `WARNING`;
   - objects removed from a neighbor table (CDP/LLDP/LACP/NTP peers) -> `WARNING`;
     other removals and additions -> `CHANGE`.
   Results from two different parsers with one schema are compared on their common
   fields only (`strict_fields: true` compares all of them).
3. **RAW fallback** (method `RAW`): `NO_PARSER`, `PARSE_ERROR`, `RAW_ONLY` or
   incompatible schemas. Outputs are normalized conservatively (line endings, ANSI,
   `--More--`, trailing spaces, command echo and prompt; the original stays in the
   snapshot) and diffed. Identical -> `PASS`, different -> `CHANGE`; the validation is
   always `UNVERIFIED`. `PARTIALLY_PARSED` results are compared structurally *and* as
   RAW.
4. **Configuration** (method `CONFIG`): `show running-config` is split into sections
   (interfaces, VLANs, routing, ACLs, route-maps, prefix-lists, lines, AAA ...).
   ACL/route-map/prefix-list entries are order sensitive (a reorder is reported);
   secrets are masked before comparing; volatile lines (`! Last configuration change`,
   `ntp clock-period`) are ignored.

## Statuses

`PASS`, `CHANGE`, `WARNING`, `FAIL` (only from an explicit rule), `UNVERIFIED`,
`NOT_APPLICABLE`. Each result also keeps the execution status (PRE/POST), the parser
status/parser/schema (PRE/POST) and the validation status (`VERIFIED`, `UNVERIFIED`,
`NOT_EVALUATED`, `PASS`, `FAIL`) separately.

Exit code: the command comparison can only make the exit code stricter: a `FAIL`
gives 1, an `UNVERIFIED` result turns an otherwise clean comparison into 4
(incomplete). See [exit-codes.md](exit-codes.md).

## Policy (`--assurance-policy policy.yaml`)

```yaml
commands:
  error_counter_threshold: 10
  ignore:                      # command:object:field (fnmatch)
    - "show interfaces counters:*:in_octets"
  dynamic:                     # extra field policies
    "show ip arp": {age: volatile}
  rules:
    - command: show interfaces status
      object: "GigabitEthernet1/0/48"
      field: oper_status
      expect: up
      status: FAIL
  raw_rules: []                # regex rules applied before the RAW diff
  strict_fields: false
```

## Reports

`--report html,json,xlsx` adds a **Command comparison** section: per device and per
command (collapsible) the execution, parser information, structured differences,
validation, PRE/POST RAW and PRE/POST parsed data; filters by device, command,
backend, parser status, comparison status and "changed only"; expand/collapse all.
The HTML is self-contained (no external assets, CSP), all device text is escaped, and
secrets are masked. Sensitive commands (`show running-config`) are never shown as RAW
in reports. Excel adds the sheets *Command comparison*, *Object changes*, *RAW
differences* and *Coverage summary*.

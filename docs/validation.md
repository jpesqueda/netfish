# Validation rules and expected changes

`netfish post --validate` (or `netfish validate` later, offline) checks a POST snapshot
against two YAML files:

- **rules** (`--rules/-r`): what must be true after the change;
- **expected changes** (`--expected/-e`): what the change is supposed to modify.

Passing `--rules` or `--expected` to `post` turns validation on. When a PRE snapshot
exists, the PRE/POST comparison is part of the validation: every difference is either
declared (EXPECTED), unexpected (CHANGE, WARNING or FAIL, per policy) or a declared change
that did not happen (FAIL).

Rules are data. They select values by path and apply one operator from a closed list;
nothing in a rules file is executed (no `eval`).

## Rules file

```yaml
version: 1
policy:
  unexpected_changes: change      # change | warning | fail
  critical:                       # unexpected differences under these paths are FAIL
    interface: ["*.oper_status"]
rules:
  - name: Interfaces that were up stay up
    feature: interface            # feature name, see `netfish features list`
    select: "*"                   # objects inside the feature (dot path, * wildcards)
    where: {oper_status: up}      # filter (on the PRE object when the operator needs PRE)
    field: oper_status            # value inside each selected object
    operator: unchanged
    devices: ["*"]                # device name patterns (default: all)
    platforms: []                 # e.g. [iosxe, nxos] (default: all)
    severity: fail                # fail | warning
    optional: false               # nothing to check -> SKIP instead of PARTIAL
```

| Operator | Needs PRE | Parameters | Passes when |
|---|---|---|---|
| `equals` / `not_equals` | no | `value` | the value is (not) equal; `1500` equals `"1500"` |
| `greater_than`, `less_than`, `greater_or_equal`, `less_or_equal` | no | `value` | numeric comparison (`"75%"` is 75) |
| `contains` / `not_contains` | no | `value` | substring, list item or mapping key |
| `exists` / `not_exists` | no | – | the value is present / absent |
| `regex` | no | `value` | `re.search` matches |
| `subset` / `superset` | no* | `value` | the keys/items are a subset/superset of `value` (*or of PRE when `value` is omitted) |
| `unchanged` | yes | – | PRE value == POST value |
| `added` / `removed` | yes | `value` (optional) | keys/items were added/removed (the listed ones, if given) |
| `increased` / `decreased` | yes | – | the number went up / down |
| `delta` | yes | `min` and/or `max`, `counter`, `counter_bits` | POST − PRE is within bounds |
| `percentage_delta` | yes | `min` and/or `max` | (POST − PRE) / PRE × 100 is within bounds |

With `counter: true`, a counter that went down is a reset (reload, `clear counters`): the
rule passes with a WARNING. With `counter_bits: 32|64` and a PRE value near the maximum,
it is treated as a rollover.

## Expected changes file

```yaml
change_id: CHG12345
expected_changes:
  R1:
    interface:
      Loopback0:
        enabled: {before: true, after: false}   # either side may be omitted
      added: [Loopback100]                      # keys added at this level
    config:                                     # running-config lines (needs -b)
      added: ["ntp server 192.0.2.10"]
      removed: ["ntp server 192.0.2.1"]
```

A rule broken by a declared change (for example "interfaces stay up" and an interface
that is expected to go down) is reported as EXPECTED, not FAIL.

## Results

| Result | Meaning | Exit code |
|---|---|---|
| PASS | rule satisfied / no difference | 0 |
| EXPECTED | declared change happened as declared | 0 |
| SKIP | not applicable (optional rule, feature not supported on the platform) | 0 |
| WARNING | `severity: warning` rule failed, counter reset, or policy `warning` | 0 (1 with `--strict`) |
| CHANGE | unexpected difference (policy `change`) | 1 |
| FAIL | rule failed, critical path changed, declared change missing or different | 1 |
| PARTIAL / UNSUPPORTED | the data needed was not collected or not comparable | 4 |
| ERROR | device not reachable | 3 |

Validation never passes on missing data: a feature that failed to collect, a field that
is not in the parsed output, or an operator that needs a PRE snapshot without one gives
PARTIAL (SKIP with `optional: true`). The overall exit code follows
[exit-codes.md](exit-codes.md).

## Coverage (0.3.0)

Every validation with a rule set prints, and stores in the JSON, HTML, Excel and JUnit
reports, how much of the rule set was really evaluated:

```text
====================================================================
                        VALIDATION COVERAGE
====================================================================

    Total rules          : 5
    Required rules       : 4
    Optional rules       : 1

    Executed             : 2
    Passed               : 1
    Failed               : 1
    Skipped              : 1
    Unmatched            : 0
    Unsupported          : 0
    Missing data         : 2

    Required coverage    : 50.00%
====================================================================
```

Each rule ends in exactly one bucket, so
`total = executed + skipped + unmatched + unsupported + missing_data` and
`executed = passed + failed`:

- **unmatched**: no device name matches `devices` (`DEVICE_NOT_FOUND`) or none is on
  `platforms` (`PLATFORM_NOT_MATCHED`). A required rule gives `PARTIAL`, an optional one
  `SKIP`. In 0.2.0 such rules disappeared without a trace.
- **failed**: at least one object was evaluated and failed. A known failure is reported
  even if other devices had missing data.
- **missing_data**: otherwise, some device or object could not be evaluated
  (`FEATURE_NOT_COLLECTED`, `REQUIRED_DATA_MISSING`, `OBJECT_NOT_MATCHED`).
- **unsupported**: otherwise, the feature is unsupported on the platform.
- **passed**: otherwise, at least one object was evaluated (`PASS`, `WARNING`,
  `EXPECTED`).
- **skipped**: only `SKIP` results.

A rule that found data and was evaluated counts as *executed* whatever its result.
**Required coverage** = executed required rules / required rules (100% when there are
none); optional rules never lower it.

A rule set where **no rule could be evaluated** always adds an `INSUFFICIENT_COVERAGE`
result (`PARTIAL`, exit 4). `--min-coverage PCT` (or `validate(..., min_coverage=)`) adds
the same result when the required coverage is lower than `PCT`. A validation where every
check is `SKIP`, or that has no checks at all, is `PARTIAL`, never `PASS`.

## Waiting for convergence

After a reload or a routing change the network may need minutes to settle. With
`--wait-convergence`, `post` collects again until the validation passes:

```powershell
netfish post -hf hosts.csv -u admin --change CHG12345 -r rules.yaml -e expected.yaml `
    --wait-convergence --convergence-interval 30 --convergence-timeout 900 --convergence-attempts 20
```

| Option | Default | Meaning |
|---|---|---|
| `--wait-convergence` | off | retry while the validation exit code is not 0 (needs `-r` and/or `-e`) |
| `--convergence-interval` | 30 s | wait between collections |
| `--convergence-timeout` | 600 s | no new collection starts after this |
| `--convergence-attempts` | 10 | maximum number of collections |

Every attempt is kept as evidence in
`<CHANGE>/Convergence/<UTC timestamp>/attempt_NN/` with `attempt_NN_validation.json`. The
last attempt becomes `Post_Checks` and is validated as usual; if it never converged, the
exit code is the one of that last validation (1, 3 or 4), and the summary says
`NOT converged`.

Reports are written to `<CHANGE>/Validations/validation_<UTC timestamp>.json|.txt`, and
`--json FILE` writes a copy.

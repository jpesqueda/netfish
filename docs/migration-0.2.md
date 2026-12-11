# Migrating from 0.1.x to 0.2.0

0.2.0 keeps the 0.1.x Python API and CLI commands. The changes below can affect scripts
and pipelines that relied on the old behavior. Most of them exist because 0.1.x could
report "no changes" when data was in fact missing.

## Exit codes of `learn` and `diff`

| Situation | 0.1.x | 0.2.0 |
|---|---|---|
| everything captured, no changes | 0 | 0 |
| changes found | 1 | 1 |
| invalid arguments or configuration | 2 | 2 |
| devices unreachable or authentication failed | **0** | 3 |
| some commands or parsers failed, data missing on one side | **0** | 4 |
| unexpected internal error | Python traceback, exit code 1 | 5 |

If a pipeline treated any non-zero code as "changes", check for `1` explicitly. See
[exit-codes.md](exit-codes.md).

## `compare()` / `netfish diff`

- Only items captured successfully on both sides are compared. Failures are listed in
  `ComparisonReport.issues`, and `ComparisonReport.status` is `PARTIAL` or `ERROR`.
  `bool(report)` still means "at least one change was found", as before.
- The checksums of a 0.2.0 snapshot are verified before comparing. A modified or
  truncated snapshot raises `SnapshotIntegrityError` (exit code 4). Use
  `verify=False` / `--no-verify` only for a snapshot you know was edited on purpose.
- Snapshots written by 0.1.x load and compare as before, without checksums (you get a
  warning).
- Console output is in English: `2 change(s)` / `no changes` instead of
  `2 cambio(s)` / `sin cambios`. Scripts that parse the text should use `--json` instead.

## `Snapshot.save()`

`save(directory)` raises `SnapshotExistsError` when `directory` already holds a snapshot.
Pass `overwrite=True` (CLI: `--overwrite`) or use a new folder (CLI: `--timestamp`). A
non-empty folder that is not a snapshot is never overwritten. Writes are atomic, and
files from the previous snapshot no longer linger.

## Exceptions

- `CommandError` is now a subclass of `DeviceConnectionError` (it was a `NetfishError`)
  and takes `CommandError(command, output="", pattern="", message=None)`. Existing
  `except DeviceConnectionError` handlers now also catch command failures, so check the
  order of your `except` clauses.
- New exceptions: `AuthenticationError`, `ConnectionTimeoutError`, `CommandTimeoutError`
  (all of them `DeviceConnectionError`), `SnapshotError`, `SnapshotExistsError`,
  `SnapshotIntegrityError`, and `MissingOutputError`.
- The mock backend raises `CommandError`, instead of `DeviceConnectionError`, for a
  command with no recorded output.

## Defaults

- `take_snapshot()` uses 20 parallel workers (was 8). Use `workers=` / `-w` to change it.
- `Feature.learn()` stores the raw output (`feature.outputs`) and the exceptions
  (`feature.failures`) of every command. A device answer such as `% Invalid input` is now
  a command error, not a parser error.

## Optional dependencies

- NX-OS features no longer need Genie: native parsers are used first. Genie stays an
  optional fallback for commands without a native parser.
- Excel reports need `pip install "netfish[excel]"`. The native SSH backend needs
  `netfish[ssh]`.

## Recommended new workflow

Replace hand-written `learn` + `diff` pairs with a change activity:

```powershell
netfish pre  -t testbed.yaml --change CHG12345 --profile upgrade -b
netfish post -t testbed.yaml --change CHG12345 --profile upgrade -b -r rules.yaml -e expected.yaml --report html
```

See the [README](../README.md), [validation.md](validation.md), [reports.md](reports.md)
and [golden.md](golden.md).

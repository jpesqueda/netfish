# Exit codes and status model

Netfish never reports success when it could not check something. Every device,
feature and command in a snapshot carries a **capture status**, and comparisons
only diff data that was captured successfully on both sides.

## Exit codes

Used by `netfish learn`, `netfish diff` and every command added in 0.2.0.

| Code | Meaning | Typical cause |
|---|---|---|
| 0 | All required checks passed | Everything captured, no changes |
| 1 | Unexpected changes or validation failure | `diff` found changes |
| 2 | Invalid arguments or configuration | Bad flags, invalid testbed, `--output` already holds a snapshot |
| 3 | Connection or collection failure | A device could not be reached, authentication failed, connection timeout |
| 4 | Incomplete snapshot or insufficient data | A command or parser failed, a device or item is missing on one side, corrupt or tampered snapshot |
| 5 | Internal application error | A bug in netfish (run with `-vv` for the traceback) |

When several conditions apply, the most severe one wins:
3 (collection failure) > 4 (incomplete) > 1 (changes) > 0.

`netfish exec` and `netfish run` keep their 0.1.0 behaviour (0 success, 1 failure,
2 usage error).

### Changes from 0.1.0

| Situation | 0.1.0 | 0.2.0 |
|---|---|---|
| `learn` with devices that failed to connect | 0 | 3 |
| `learn` with failed commands or parsers | 0 | 4 |
| `diff` where PRE and/or POST failed | 0 ("nothing to compare") | 3 or 4 |
| `diff` on a snapshot whose files were modified | 0 or 1 | 4 (`--no-verify` to skip the check) |
| `learn -o DIR` where DIR already holds a snapshot | overwritten in place | 2, unless `--overwrite` or `--timestamp` |

## Capture status (`netfish.status.CaptureStatus`)

| Status | Meaning |
|---|---|
| `SUCCESS` | Captured and parsed |
| `PARTIAL` | Some of the commands of a feature, or some items of a device, failed |
| `CONNECTION_ERROR` | The device could not be reached |
| `AUTHENTICATION_ERROR` | The device rejected the credentials |
| `TIMEOUT` | Connection or command timeout |
| `COMMAND_ERROR` | The command failed or the device rejected it (`% Invalid input`) |
| `PARSE_ERROR` | The output could not be parsed or failed schema validation |
| `UNSUPPORTED` | No parser or feature for this platform |
| `MISSING_DATA` | Nothing was captured (not requested on one side, parser found no data) |

A legitimately empty command output is `SUCCESS` with an empty file; a failed
command is never stored as an empty output.

## Comparison status (`netfish.status.ResultStatus`)

`compare()` returns a `ComparisonReport` whose `status` is:

| Status | When | Exit code |
|---|---|---|
| `PASS` | Everything compared, no changes | 0 |
| `CHANGE` | Everything compared, changes found | 1 |
| `PARTIAL` | Some items could not be compared (see `report.issues`) | 4 |
| `ERROR` | A device failed to connect in PRE or POST | 3 |

`EXPECTED`, `WARNING`, `FAIL`, `SKIP` and `UNSUPPORTED` are used by the validation
engine (planned for 0.2.0, phase 4).

## Snapshot integrity

Snapshots written by 0.2.0 use manifest schema v2:

- `snapshot_id` (UUID), `schema_version`, `netfish_version`, `taken_at` (UTC), `duration`,
  `change_id`, `profile`, `label`.
- `expected` devices, features and commands, and a `captures` record with the status,
  error and duration of every device, feature and command.
- `files`: SHA-256 of every data file. `Snapshot.load()` and `netfish diff` verify them and
  refuse a snapshot with missing or modified files. Files not listed in the manifest are
  never loaded.

Snapshots are written to a temporary directory and moved into place in one step, so an
interrupted capture never leaves a half-written snapshot, and files from an older snapshot
are never mixed in. A non-empty directory that is not a netfish snapshot is never
overwritten, even with `--overwrite`.

Snapshots written by netfish 0.1.x (schema v1) still load; they carry no checksums, so
the comparison report includes a warning that their integrity cannot be verified.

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
| `AUTHORIZATION_ERROR` | 0.3.0: the device refused the command for this user (`% Authorization failed`, `Command not authorized`, `Permission denied`, `Access denied`) |
| `COMMAND_NOT_SUPPORTED` | 0.3.0: the device does not know the command (`% Invalid input detected`, `% Unknown command`, `syntax error`) |
| `PRIVILEGE_ERROR` | 0.3.0: the command needs a higher privilege level |
| `EMPTY_OUTPUT` / `INCOMPLETE_OUTPUT` | 0.3.0: reserved for parsers and backends that can tell an empty or truncated reply |
| `SESSION_ERROR` | 0.3.0: the CLI session broke after login |
| `DETECTION_ERROR` | 0.3.0: discovery could not determine the platform reliably |

CLI errors are recognised only in the **first three non-empty lines** of an output
(after the IOS caret marker), so an error string inside a log, a banner or a
configuration never turns a good capture into a failure. `% Incomplete` and
`% Ambiguous command` stay `COMMAND_ERROR`; `% Invalid input` was `COMMAND_ERROR` in 0.2.0
and is `COMMAND_NOT_SUPPORTED` in 0.3.0.

Optional profile commands are skipped only when the device does not know them
(`COMMAND_NOT_SUPPORTED`, `COMMAND_ERROR`, `UNSUPPORTED`). An authorization, privilege,
timeout or session error is always reported, never hidden as a skip.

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
engine (see [validation.md](validation.md)).

### Results that are never PASS (0.3.0)

| Scenario | Result |
|---|---|
| All required checks passed | `PASS` |
| Required checks missing / required data not collected | `PARTIAL` |
| All checks skipped, or no check executed | `PARTIAL` |
| Device unreachable | `ERROR` |
| Required rule matched no device or platform | `PARTIAL` (`DEVICE_NOT_FOUND`, `PLATFORM_NOT_MATCHED`) |
| Optional rule matched nothing | `SKIP` |
| Unexpected change on a critical path | `FAIL` |
| Declared change that did not happen | `FAIL` |
| PRE and POST are the same snapshot | refused by the CLI; `PARTIAL` through the API |
| Field absent from both PRE and POST for `unchanged` | `PARTIAL` (`REQUIRED_DATA_MISSING`) |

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

### Manifest validation (0.3.0)

Before a snapshot is used, `Snapshot.load()` also checks:

- the required metadata (`schema_version`, `snapshot_id` as a UUID, `taken_at` as
  ISO-8601, `netfish_version`, `captures`, `layout`, `files`);
- that **every file named in the layout is covered by the checksum table** and stays
  inside the snapshot directory;
- that every feature captured as `SUCCESS`/`PARTIAL` has its data file.

`--strict-integrity` (on `compare`, `post`, `validate`, `report`, `golden compare`) also
fails on files that the manifest does not list, on schema v1 snapshots, and on unsigned
manifests when `NETFISH_SNAPSHOT_KEY` is set.

### Authenticity: HMAC signatures

SHA-256 checksums detect corruption and accidental edits, **not deliberate tampering**:
anyone who can edit a data file can also rewrite the checksum table. For audits, set
`NETFISH_SNAPSHOT_KEY` (keep it outside the snapshot, e.g. in a vault). Snapshots are then
signed with HMAC-SHA256 over the whole manifest, and the signature is verified on every
load; a modified manifest or a wrong key is an integrity error. A signed snapshot loaded
without the key is accepted with a warning that the signature was not verified.

### PRE/POST compatibility (0.3.0)

`netfish compare`, `post --compare`, `validate --pre` and `report --pre` apply the
**activity** policy and refuse pairs that should not be compared:

| Check | activity | golden | drift |
|---|---|---|---|
| same snapshot UUID | refused (cannot be forced) | refused | refused |
| different change IDs | refused | allowed | allowed |
| POST taken before PRE | refused | warning | warning |
| different profiles | refused | warning | warning |
| device platform changed | refused | refused | warning |
| device identity (serial) changed | refused | warning | warning |
| different capture scope / schema / netfish version | warning | warning | warning |

`--force --force-reason "..."` compares a refused pair anyway; the override and its
reason are stored in the comparison (`compatibility` in the JSON) and shown as `FORCED:`
warnings. `--force` never affects integrity errors or missing data, which still keep the
result away from `PASS`. A software upgrade changes the version, not the serial number, so
it is never refused. `golden compare` uses the golden policy.

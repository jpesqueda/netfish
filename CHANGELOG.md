# Changelog

Format based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Fixed (0.2.1 reliability and security)
- Validation false positives: a validation where every check is `SKIP`, or that has no
  checks, is now `PARTIAL` (exit 4) instead of passing. A rule set where no rule could be
  evaluated adds an `INSUFFICIENT_COVERAGE` result.
- A required rule whose `devices`/`platforms` filter matched no device is reported as
  `PARTIAL` (`DEVICE_NOT_FOUND` / `PLATFORM_NOT_MATCHED`) instead of disappearing.
- `unchanged` on a field absent from both PRE and POST is `PARTIAL`, not `PASS`.
- Comparing a snapshot with itself is never `PASS`; the CLI refuses it.
- Redaction patterns no longer span line breaks (a `key 1` line followed by
  `key-string 7 ...` could leak the key string).

### Added
- Validation coverage (`ValidationCoverage`): total, required, optional, executed,
  passed, failed, skipped, unmatched, unsupported and missing-data rules, required
  coverage percentage and reason codes, in the console, JSON, HTML, Excel and JUnit.
  `--min-coverage PCT`.
- PRE/POST compatibility policy (`netfish.assurance.compat`): the activity policy refuses
  different change IDs, POST older than PRE, different profiles, platform or device
  identity changes; `--force --force-reason` records an override. Golden and drift
  policies.
- Manifest validation: required metadata, layout-to-checksum coverage, captured features
  without data files; `--strict-integrity`; optional HMAC-SHA256 manifest signatures with
  `NETFISH_SNAPSHOT_KEY`.
- Finer CLI error classification: `AUTHORIZATION_ERROR`, `COMMAND_NOT_SUPPORTED`,
  `PRIVILEGE_ERROR` (plus `EMPTY_OUTPUT`, `INCOMPLETE_OUTPUT`, `SESSION_ERROR`,
  `DETECTION_ERROR`). Authorization errors on optional commands are never skipped.
- `netfish.redaction`: more secrets masked (TACACS+/RADIUS keys, SNMPv3 keys, key chains,
  OSPF keys, IPsec PSKs, BGP passwords, bearer tokens, PEM private keys) and
  `netfish report --sanitize` to anonymize hostnames, addresses and serial numbers.
  `docs/security.md`.
- JUnit reports carry an "overall activity status" case and coverage properties.

### Changed
- `% Invalid input detected` is classified `COMMAND_NOT_SUPPORTED` (was `COMMAND_ERROR`).
- `Snapshot` stores `identities` and `discovery` metadata (empty unless discovery ran).

## [0.2.0] - 2026-12-11

Network Change Assurance: PRE/POST change activities with validation, reports and golden
baselines, without false positives. Upgrade notes: [docs/migration-0.2.md](docs/migration-0.2.md).

### Added
- Change activities: `netfish pre`, `netfish post [--compare]`, `netfish compare` and the
  `<CHANGE>/Pre_Checks|Post_Checks|Diffs|Validations|Convergence|Reports|Logs` layout.
  Devices come from `-ho/--host`, `-hf/--host-file` (TXT or CSV, validated before
  connecting) or `-t/--testbed`. Options: `--platform`, `-cf/--command-file`,
  `--workers` (20), `--conn-timeout`, `--timeout` (per command), `--backup-timeout`,
  `--retries`, `--backend` and `--dry-run`.
- Credentials for inventories from a prompt, `NETFISH_PASSWORD` /
  `NETFISH_ENABLE_PASSWORD`, or `-p` with a warning. Credentials are never written to
  snapshots, logs or reports. Log files are written per step, with secrets masked.
- Status model (`netfish.status`): `CaptureStatus` (SUCCESS, PARTIAL, CONNECTION_ERROR,
  AUTHENTICATION_ERROR, COMMAND_ERROR, PARSE_ERROR, UNSUPPORTED, MISSING_DATA, TIMEOUT),
  `ResultStatus` (PASS, EXPECTED, CHANGE, WARNING, FAIL, ERROR, PARTIAL, SKIP,
  UNSUPPORTED) and `ExitCode` (0 pass, 1 changes or failure, 2 invalid input,
  3 collection failure, 4 incomplete data, 5 internal error). See
  `docs/exit-codes.md`.
- Snapshot schema v2: UUID, schema and netfish versions, change ID, per-item status and
  duration, SHA-256 checksums verified before comparing, and atomic writes. Snapshots
  from 0.1.x still load.
- The raw output of every command behind a feature is saved, even when parsing fails.
  `netfish reparse` / `reparse()` rebuild a snapshot offline into a new one.
- Connection retries with exponential backoff. Authentication errors are never retried.
- 17 activity profiles (`netfish profiles list|show`, `--profile NAME|FILE`), with
  read-only, per-platform commands. Unsupported features and rejected optional commands
  are reported as skipped, not as failures.
- Running-configuration backups (`-b`), compared line by line while ignoring volatile
  header lines.
- Validation (`netfish validate`, `post -r rules.yaml -e expected.yaml`, `--strict`):
  - 20 operators from a closed table (no `eval`), with paths, wildcards, `where` filters
    and device/platform filters;
  - handling of counter resets and rollovers;
  - expected changes, a policy for unexpected changes, and critical paths.
- `post --wait-convergence` (`--convergence-interval|timeout|attempts`) keeps every
  attempt as evidence.
- Reports (`netfish report`, `post --report`):
  - JSON;
  - a self-contained HTML page with no JavaScript, a CSP and escaped values;
  - Excel, through the new `excel` extra, safe against formula injection;
  - JUnit XML.
  Secrets are masked in every format.
- Golden snapshots (`netfish golden create|list|compare|export|import|delete`). Imports
  are checked for path traversal, links, size and integrity.
- Stateful CLI sessions (`netfish.session`, own design inspired by Unicon):
  - prompt detection, `enable`/`disable`/`goto`, dialogs, error detection and paging;
  - a `native` backend over SSH (`ssh` extra) or Telnet, including terminal-server
    consoles;
  - `Device.reload()`, HA `switchover()`, `execute(reply=)`, and `connect(retries=)`;
  - a simulated device in the mock backend.
- Features `routing`, `bgp`, `ospf`, `vlan`, `arp` and `acl` for IOS/IOS-XE, EOS and
  NX-OS; `interface` and `platform` for NX-OS. All parsers are native, so Genie is not
  needed. On the sample outputs, the NX-OS `arp`, `bgp`, `ospf` and `routing` features
  equal the Genie-based result. See `docs/support-matrix.md`.
- `netfish features list`, `netfish parsers list`, `netfish --version`, and
  `learn --workers/--overwrite/--timestamp/--change`.
- Mock failure simulation: `fail_auth`, `fail_timeout` and `timeout_commands`.
- Docs: `docs/exit-codes.md`, `validation.md`, `reports.md`, `golden.md`,
  `support-matrix.md`, `migration-0.2.md`. The README is now in English.

### Changed
- `learn` and `diff` use the new exit codes: 3 for a collection failure and 4 for
  incomplete data. `exec` and `run` are unchanged.
- `compare()` only diffs items captured successfully on both sides. Everything else is
  listed in `ComparisonReport.issues`, and the status is PARTIAL or ERROR.
- `Snapshot.save()` raises `SnapshotExistsError` on an existing snapshot unless
  `overwrite=True` is given.
- `take_snapshot()` uses 20 workers by default (was 8).
- `CommandError` is now a subclass of `DeviceConnectionError`. The mock backend raises it
  for a command with no recorded output.
- Console output of `learn`, `diff` and the new commands is in English.

### Fixed
- A failed capture is no longer reported as "no changes". In 0.1.0, `learn` and `diff`
  exited with 0 even when every device failed to connect.
- Saving over an existing snapshot no longer leaves stale files behind.
- Device, feature and command names can no longer write outside the snapshot folder.
  Windows reserved names and case collisions are handled.
- Scrapli responses flagged as failed now raise `CommandError`.

## [0.1.0] - 2026-12-09

Primera versión publicada como **Netfish**.

### Añadido
- Testbed YAML con `%ENV{}`, `%KEYRING{}` y `%ASK{}`.
- Conexiones Netmiko, Scrapli y mock (`Device.connect/execute/configure`).
- Parsers nativos Pydantic para IOS-XE, Arista EOS y F5 (TTP), con Genie como respaldo.
- `device.learn()` (interface, platform, pool), snapshots y diff.
- Runner tipo aetest con reportes HTML, JUnit y JSON.
- Plugin de pytest (`--testbed`, `connect`, `nf_device`).
- CLI `netfish` (alias `nf`): list, parse, exec, learn, diff, run.

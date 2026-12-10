# Changelog

Formato basado en [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/) y
[Semantic Versioning](https://semver.org/lang/es/).

## [Unreleased]

Network Change Assurance (0.2.0), phase 1: core reliability.

### Fixed
- A failed capture can no longer be reported as "no changes". `compare()` only diffs
  items captured successfully on both sides; failures, partial features and devices or
  items missing on one side are listed in `ComparisonReport.issues`.
- `netfish learn` and `netfish diff` no longer exit with 0 when devices failed to connect
  or both snapshots are empty.
- Saving a snapshot over an existing directory no longer leaves files from the previous
  snapshot that `Snapshot.load()` would then pick up.
- Device, feature and command names can no longer write outside the snapshot directory
  (path traversal); Windows reserved names (`CON`, `NUL`...) and case collisions are handled.
- Scrapli responses flagged as failed (`% Invalid input`...) now raise `CommandError`.

### Added
- `netfish.status`: `CaptureStatus`, `ResultStatus` and `ExitCode`.
- Snapshot manifest schema v2: UUID, netfish version, change ID, expected/connected/failed
  devices, per-item status and duration, SHA-256 checksums verified before comparing.
- Atomic snapshot writes; `Snapshot.save(overwrite=...)`.
- `netfish learn --workers/-w`, `--overwrite`, `--timestamp`, `--change`;
  interactive confirmation before overwriting; per-device status table.
- `netfish diff --no-verify`; `netfish --version`.
- Exceptions `AuthenticationError`, `ConnectionTimeoutError`, `CommandError`,
  `CommandTimeoutError`, `SnapshotError`, `SnapshotExistsError`, `SnapshotIntegrityError`
  (connection/command ones subclass `DeviceConnectionError`).
- Mock backend failure simulation: `fail_auth`, `fail_timeout`, `timeout_commands`.
- `docs/exit-codes.md`.

### Changed
- Exit codes of `learn` and `diff` follow the table in `docs/exit-codes.md` (3 = collection
  failure, 4 = incomplete). `exec` and `run` are unchanged.
- `Snapshot.save()` raises `SnapshotExistsError` instead of writing into an existing snapshot.
- `take_snapshot()` default parallelism is 20 workers (was 8) and is configurable.
- Comparison and `learn` console output is in English.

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

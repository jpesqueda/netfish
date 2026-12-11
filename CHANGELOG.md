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

Phase 2: PRE/POST activities.

- `netfish pre`, `netfish post [--compare]` and `netfish compare` with the
  `<CHANGE>/Pre_Checks|Post_Checks|Diffs|Logs` layout. Devices from `-ho/--host`,
  `-hf/--host-file` (TXT or CSV) or `-t/--testbed`; `--platform`, `-cf/--command-file`,
  `--conn-timeout`, `--timeout`, `--retries`, `--backend`, `--dry-run`.
- `netfish.inventory`: TXT/CSV inventories validated before connecting (addresses,
  hostnames, duplicates, unsupported platforms, all reported at once).
- Credentials for inventories: interactive prompt, `NETFISH_PASSWORD`
  (`NETFISH_ENABLE_PASSWORD`), or `-p` with a warning. Never written to snapshots or logs.
- Only read-only commands (`show`, `display`, `dir`, `ping`, `traceroute`,
  `tmsh show/list`) are accepted in snapshots.
- Raw output of every command behind a feature is saved (`<device>/raw/`), even when its
  parser fails. `netfish reparse` / `netfish.snapshot.reparse()` rebuild features offline
  into a new snapshot and never modify the original.
- Connection retries with exponential backoff (`take_snapshot(retries=, backoff=)`);
  authentication errors are never retried.
- Log files per activity step with secret redaction (`netfish.logging_setup`).

Phase 2b: profiles and configuration backups.

- `netfish.profiles`: 17 built-in activity profiles (`full`, `upgrade`, `reload`, `routing`,
  `switching`, `interface`, `vlan`, `bgp`, `ospf`, `tacacs`, `aaa`, `datacenter`, `vpc`,
  `vxlan`, `health`, `config`, `custom`) with per-platform read-only commands for IOS,
  IOS-XE, NX-OS and EOS. `--profile NAME|FILE.yaml`; profiles are schema-validated
  before connecting. Optional commands rejected by a device and features not supported on
  its platform are *skipped* (listed per device), not failed. Profile commands are saved as
  evidence and not diffed unless `compare: true`.
- `-b/--backup` and `--backup-timeout` (600 s): running configuration saved in the snapshot
  (`<device>/backup/running-config.txt`) and compared line by line, ignoring volatile header
  lines (`Current configuration`, `Last configuration change`, `!Time:` ...).
- `--timeout` is applied per command (Netmiko `read_timeout`, Scrapli `timeout_ops`) via
  `Device.command_kwargs`; `take_snapshot(command_timeout=, backup_timeout=)`.
- `netfish profiles list|show`, `netfish features list`, `netfish parsers list`.
- Per-item collection failures are logged at INFO (log file) instead of WARNING (console).

Phase 4: validation rules and expected changes.

- `netfish.validation`: YAML rules with 20 operators (`equals`, `not_equals`,
  `greater_than`, `less_than`, `greater_or_equal`, `less_or_equal`, `contains`,
  `not_contains`, `exists`, `not_exists`, `regex`, `unchanged`, `added`, `removed`,
  `increased`, `decreased`, `delta`, `percentage_delta`, `subset`, `superset`) from a closed
  table (no `eval`); path selection with `*` wildcards, `where` filters, device and
  platform filters, `severity`, `optional`; counter reset/rollover handling.
- Expected changes YAML (`{before, after}`, `added`/`removed`, running-config lines).
  Differences are classified EXPECTED / CHANGE / WARNING / FAIL with a policy and
  critical paths; a declared change that did not happen is FAIL; missing data is PARTIAL.
- `netfish validate` and `netfish post --validate -r rules.yaml -e expected.yaml`
  (`--strict`, `--json`); results in `<CHANGE>/Validations/` and `Logs/validation.log`.
- `docs/validation.md`, `examples/change/rules.yaml`, `examples/change/expected.yaml`.
- `netfish post --wait-convergence` (`--convergence-interval`, `--convergence-timeout`,
  `--convergence-attempts`): collects again until the validation passes; every attempt and
  its validation are kept in `<CHANGE>/Convergence/<UTC timestamp>/`.

Phase 5: reports.

- `netfish report` (`--change` or `-s/--pre`, `-F json,html,xlsx,junit`, `--dest`,
  `--title`, `--validation`) and `netfish post --report FORMATS`. Files in
  `<CHANGE>/Reports/`; the exit code is the activity's.
- `netfish.reports`: one report model, rendered as JSON, a self-contained HTML page (no
  JavaScript or external resources, CSP, escaped values), Excel (new `excel` extra,
  formula-injection safe) and JUnit XML. Secrets are masked in every format.
- Validation JSON files record the PRE and POST snapshot IDs; a report only includes a
  validation of the same POST snapshot.
- `docs/reports.md`.

Phase 6: golden snapshots.

- `netfish golden create|list|compare|export|import|delete` and
  `netfish.assurance.golden.GoldenStore`: named baselines in `--store`,
  `$NETFISH_GOLDEN_DIR` or `~/.netfish/golden`. Only complete, verified snapshots become
  goldens (unless `--allow-partial`); imports are checked for path traversal, links, size
  and integrity; deletes need confirmation or `--yes`.
- `docs/golden.md`.

Phase 3: native NX-OS parsers.

- Native NX-OS parsers for `show version`, `show interface brief`,
  `show ip interface brief [vrf all]`, `show ip route [vrf all]`,
  `show bgp vrf all all summary` (and `show ip bgp summary`), `show ip ospf neighbors`,
  `show vlan`, `show ip arp [vrf all]` and `show access-lists`. All NX-OS features
  (`interface`, `platform`, `routing`, `bgp`, `ospf`, `vlan`, `arp`, `acl`) now work without
  Genie, including on Windows. Genie stays optional.
- `interface` and `platform` support NX-OS.
- On the sample outputs, `arp`, `bgp`, `ospf` and `routing` built from the native parsers
  equal the ones built from Genie's parsers (checked when Genie is installed). For `vlan`
  and `acl` the native result differs on purpose: Genie reads the `suspend` status of a
  VLAN without ports as a port named `pend`, and drops named ports such as `eq bgp`.
- `docs/support-matrix.md`.

Learn features (#2).

- Features `routing`, `bgp`, `ospf`, `vlan`, `arp` y `acl` para `device.learn()`
  en IOS-XE/IOS y EOS (parsers nativos) y NX-OS (parsers de Genie).
- Parsers nativos IOS-XE compatibles con Genie: `show ip route`, `show ip bgp summary`,
  `show ip ospf neighbor`, `show vlan brief`, `show ip arp` y `show access-lists`.
- Parsers nativos EOS: `show ip route`, `show ip bgp summary`, `show ip ospf neighbor`,
  `show vlan`, `show ip arp` y `show ip access-lists`.
- `Feature.learn(outputs=...)` usa los parsers de Genie cuando no hay parser nativo.

Unicon-style sessions (#1).

- `netfish.session`: sesiones CLI con máquina de estados (estilo Unicon, diseño propio):
  detección de prompt, `enable`/`disable`/`goto`, diálogos (`Dialog`, `Statement`),
  detección de errores, paginado, `learn_hostname`.
- Backend `native` sobre SSH (Paramiko, extra `ssh`) o Telnet propio (sin `telnetlib`),
  con consola por terminal server (`console: true`).
- `Device.reload()` con respuestas automáticas y reconexión (consola o SSH).
- Conexiones HA con `a`/`b`: roles activo/standby y `Device.switchover()`.
- `Device.execute(..., reply=...)`, `Device.state`, `Device.reconnect()`, `connect(retries=)`.
- Sesión con estados también sobre Netmiko (`reply=`, `enable()`, `reload()`).
- Mock con `simulate`: equipo y chasis HA simulados para probar todo sin red.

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

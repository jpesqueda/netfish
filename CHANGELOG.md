# Changelog

Format based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and
[Semantic Versioning](https://semver.org/).

## [0.3.4] - 2026-12-31

**Netfish v0.3.4 — Configuration Assurance & Arista EOS Fabric.**

- Compare running-configuration backups as hierarchical sections; nested routing
  context and ordered ACL/route-map entries are preserved, and removals/replacements
  are warnings by default. Explicit assurance policy rules can flag failures or
  expected section-level changes. Original evidence remains private and unchanged.
- Configuration report tab, PRE / POST changes, Excel sheet, missing evidence
  UNVERIFIED. Known secrets are masked after comparing their original values.
- Native Arista EOS parsers for LLDP detail/summary, interface status/description,
  interface error counters, MLAG, port-channel, MAC, VRF and VXLAN VTEP/VNI.
- EOS LLDP-based offline fabric topology, including existing custom snapshots.
- Includes the earlier four-workflow refactor, Enterprise report, counter policies,
  Catalyst/Nexus expansion and topology viewer/export improvements.
- New synthetic regression tests; real EOS hardware/software variants still need
  production-like read-only lab validation.

## [0.3.3] - 2026-12-28

**Netfish v0.3.3 — Hybrid Network Discovery & Interactive Topology Editor.** Backwards
compatible with 0.3.2 snapshots and topology files; behavior changes are listed in
[docs/migration-0.3.3.md](docs/migration-0.3.3.md).

### Added
- Discovery modes: `--seed-only` (default), `--selective` (menu, or `--select*` options),
  `--recursive` with `--scope` / `--allow`, and offline. `--deny` and `--no-ssh-*` always
  win. `Discovery/` records the inventory, the access status and every decision.
- Device classification (category, family, vendor, model, platform) with confidence, source
  and evidence; `--classification` for your own rules
  ([docs/device-classification.md](docs/device-classification.md)).
- Independent access, collection, identity, validation, operation and discovery states: a
  failed login is not an outage, and nothing passes without evidence.
- Credential profiles with a deterministic precedence, `connection_allowed: false` and an
  extension point for secret stores
  ([docs/credential-profiles.md](docs/credential-profiles.md)).
- Topology workspace: the original evidence, your edits and the result in separate files,
  with change history, undo, schema migration and incremental updates that keep the edits
  (`netfish topology update`; [docs/topology-workspace.md](docs/topology-workspace.md)).
- Offline HTML topology editor: manual devices and links, properties, groups, layouts,
  alignment, lock, mini-map, undo/redo, save and reopen, Visio / Draw.io / Excel / SVG /
  JSON export from the page (`netfish topology edit`;
  [docs/topology-editor.md](docs/topology-editor.md)).
- Bulk hide, remove, exclude and restore by category, family, vendor, role, site, name,
  subnet..., with lasting rules, and saved views (`netfish topology bulk` / `views`;
  [docs/bulk-management.md](docs/bulk-management.md)).
- `netfish topology export`: edited topology, by scope or view, without dangling links.
- `--include-*`, `--exclude-*` and network views in `netfish diagram`; layouts `dual-core`,
  `hub-and-spoke`, `mesh` and `manual`.
- Host lists from Excel (`-hf devices.xlsx`).
- `examples/topology_benchmark.py`; results in [docs/benchmarks.md](docs/benchmarks.md).

### Changed
- Interactive menu `[10] Network Diagrams & Topology`: nine new entries; it stays open
  until `Q`, which returns to the main menu.
- Topology Excel workbook rewritten: up to 25 sheets, only those with data, as tables with
  links ([docs/excel-export.md](docs/excel-export.md)). **Sheets renamed**: Summary →
  Overview, Interface Details → Interfaces, Port-channels → Port Channels, Cross-Device
  Validation and Topology Findings → Findings.
- `netfish topology discover` also writes `Discovery/`, `Workspace/` and `Editor/`
  (`--no-workspace` to skip them).
- Topology JSON schema 2; schema 1 is read and migrated.

### Fixed
- Discovery of a testbed used the first device's credentials on every device. Each device
  now uses only its own.
- An OSPF or EIGRP neighbor on a point-to-point link appeared as a second, unknown device
  next to the CDP/LLDP neighbor of the same interface.
- Two collections started within the same second could ask for the same snapshot folder.
- `--name` could write an export outside the output folder.

### Not verified
- No real device, Microsoft Visio, draw.io application, Edge or Firefox was used: see
  [docs/test-report-0.3.3.md](docs/test-report-0.3.3.md).

## [0.3.2] - 2026-12-18

**Netfish v0.3.2 — Hybrid Parser Engine, Network Topology & Enterprise Assurance.** Backwards
compatible with 0.3.1 snapshots (schema 2, additive keys); behavior changes are listed in
[docs/migration-0.3.2.md](docs/migration-0.3.2.md).

### Added
- Network topology (`netfish.topology`): `netfish topology discover|validate|show` and
  `netfish diagram`, from snapshots (one or several), a topology JSON or a live
  read-only collection (new `topology` profile). Links from CDP/LLDP, interfaces,
  port-channels, STP, OSPF/BGP/EIGRP and HSRP/VRRP, each with a discovery certainty
  (`CONFIRMED`, `INFERRED`, `UNVERIFIED`, `CONFLICT`) kept apart from its operational
  state and validation; never from MAC/ARP alone; no merge by hostname or IP only.
  Role detection (core, distribution, access, spine, leaf, border-leaf, routers,
  firewalls, …) with `--roles` overrides; recursive discovery only inside `--scope`
  CIDRs, bounded by `--max-depth` / `--max-devices`.
  See [docs/topology-discovery.md](docs/topology-discovery.md).
- Diagram exporters written with the standard library: interactive HTML (offline,
  CSP-locked, search, filters, groups, layouts, details, tables, dark mode), Microsoft
  Visio `.vsdx` (pages, Shape Data, glued connectors, groups, structural check),
  Draw.io (pages, layers, metadata, containers), JSON, GraphML, SVG, Excel (`[excel]`),
  PNG (with `cairosvg`); `--redact` for shareable copies; 8 layouts; saved positions.
  See [docs/network-diagrams.md](docs/network-diagrams.md),
  [docs/visio-export.md](docs/visio-export.md), [docs/drawio-export.md](docs/drawio-export.md).
- Cross-device assurance: both ends of every link (state, speed, duplex, MTU, errors,
  trunk mode, native/allowed VLANs, VLAN presence, port-channel/LACP/members, subnet,
  VRF, OSPF/BGP/EIGRP reciprocity, HSRP/VRRP), redundancy (physical, device,
  port-channel, groups) and possible single points of failure; `--only AREA`, rules
  file, conservative defaults. See [docs/cross-device-assurance.md](docs/cross-device-assurance.md)
  and [docs/redundancy-validation.md](docs/redundancy-validation.md).
- Interactive mode: main menu `[10] Network Diagrams & Topology` and
  `[11] Cross-Device Assurance`; Parser Tools reorganized (List, Find, Test, Analyze
  Command Coverage, Re-parse Snapshot, Register Custom Parser, Parser Compatibility
  Matrix, More Parser Tools).
- `netfish parser matrix`: backends per command and platform, with evidence level and
  compatibility status; registry entries expose `normalization_version`,
  `evidence_level`, `compatibility_status`.
- Per-command timeouts are applied at execution time (`timeout:` in profiles and YAML
  command files: `- {command: show logging, timeout: 300}`); an explicit value wins over
  the registry recommendation; recorded per command in the evidence and the manifest;
  `post --reuse-pre` restores them. Command files' checksums recorded;
  `--use-current-files` to re-read changed files.
- `netfish reparse` can limit to devices / commands.
- PRE/POST HTML: quick filter (changed only, failed only, missing evidence only, parser
  failures only) and PRE/POST RAW side by side per command.
- Normalizers: VRF, admin status, duplex, MTU, power (W), optical power (dBm),
  timestamps (ISO 8601).
- Semantic status `EXPECTED` (blue) in the command comparison roll-up.
- Synthetic topology scenarios (`netfish.topology.synthetic`) and the mock lab
  `examples/lab/testbed_topology.yaml` (synthetic outputs, not real captures).
- Benchmarks (`benchmarks/bench.py`, measured results in [docs/benchmarks.md](docs/benchmarks.md)).
- Custom Commands Mode: `netfish pre -hf hosts.txt -cf commands.txt -u admin` collects
  only the listed read-only commands (no profile, change ID or YAML needed);
  `netfish post --pre DIR` reuses the PRE hosts and commands without storing or reading
  passwords; interactive PRE/POST menus (Default / Custom Commands / Profile-based,
  Reuse PRE).
- Hybrid parser engine: order `user, native, genie_native, plugin, ntc, genie`, RAW
  fallback; `--parser-order` / `$NETFISH_PARSER_ORDER`; new parse status `UNSUPPORTED`;
  an empty result is success only for an empty table; aliases resolved through the
  command registry; schema, normalization version and provenance recorded per result.
- Genie-derived native parsers (`netfish.genie_derived`, Apache-2.0, adapted from
  genieparser 909afac, no pyATS/Genie needed): `show lacp internal`,
  `show lacp neighbor`, `show interfaces link`, `show interfaces counters`,
  `show ntp associations`, `show switch stack-ports summary`, `show license summary`,
  `show device-tracking policies` (IOS-XE). Attribution in each module,
  `genie_derived/NOTICE`, `genie_derived/LICENSE-genieparser.txt`,
  [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
- Parser registry with metadata (ID, command, aliases, vendor, OS, platforms, backend,
  versions, schema, primary key, fields, source, license, priority, fixtures,
  limitations, provenance) and `netfish parser list|find|test|coverage|reparse|register|
  unregister|dirs|schemas` (`netfish parsers` still works).
- User-defined parsers (regex, TextFSM, Python) loaded only from registered directories;
  Python only from directories registered with `--trust-python`; read-only commands only.
- Common data models: `netfish.normalize` (interfaces, MAC, IP, VLAN, booleans, states,
  numbers, speed, memory, temperature, durations; missing stays `None`) and a schema
  catalog (`parsing/data/schemas.yaml`, 27 commands) mapping native, Genie-derived and
  NTC results to one schema; incompatible schemas give `UNVERIFIED`.
- Command comparison (`netfish.assurance.commands`): per device, command, object and
  field, matched by stable keys; dynamic field policies (volatile, counter,
  error_counter, uptime, gauge); critical transitions and lost neighbors are `WARNING`;
  `FAIL` only from explicit policy rules; execution, parser, comparison and validation
  statuses kept separately; `commands:` section in `--assurance-policy`.
- RAW fallback with conservative normalization (`netfish.rawnorm`) and validation
  `UNVERIFIED`; hierarchical `show running-config` comparison (`netfish.config_tree`):
  sections, order-sensitive ACLs/route-maps/prefix-lists, secrets masked.
- Offline re-parse with traceability (`reparse` manifest key: original vs new status,
  parser, version, schema per command).
- Reports: HTML *Command comparison* section (per device/command collapsible PRE/POST
  RAW, parsed data, differences, execution, parser and validation; filters;
  expand/collapse all; escaped and redacted), parser coverage summary with documented
  denominator; Excel sheets *Command comparison*, *Object changes*, *RAW differences*,
  *Coverage summary*; JSON `command_comparison`.
- Docs: parser registry, supported commands matrix, platform matrix, custom commands,
  snapshot comparison, parser development guide, third-party notices, migration guide,
  CLI examples.

### Changed
- A command file without a profile no longer adds the default features.
- Parser coverage excludes `RAW_ONLY` and `UNSUPPORTED` from the denominator.
- `netfish parser test` uses the hybrid selector.

### Known limitations
- Topology, diagrams and cross-device assurance were tested only with synthetic
  scenarios and the mock lab. The VSDX file passes the structural check and renders in
  LibreOffice Draw, but was **not opened in Microsoft Visio**; the Draw.io file was not
  opened in draw.io. Both visual checks are pending
  ([docs/real-device-testing.md](docs/real-device-testing.md)).
- vPC/MLAG peer-link consistency, VXLAN/EVPN and STP root placement are not validated.
- `drift` stays planned for 0.4.0.
- All parser and workflow tests use synthetic outputs (the offline lab and inline
  samples), not captures from real devices; no real device was used for 0.3.2.
- `show ip protocols` has no parser (RAW comparison only); `show spanning-tree detail`
  is only partially parsed (NTC).
- The optional real Genie backend (`[genie]`) was not installed or tested for this
  release; Windows is covered only by the CI matrix (windows-latest), not by a manual run; the suite was run locally on Linux with Python 3.10 and 3.13.
- The Genie-derived parsers cover IOS-XE layouts; `show license summary` supports the
  Smart Licensing Using Policy (17.3+) layout only.

## [0.3.1] - 2026-12-16

**Netfish v0.3.1 — Intelligent Collection & Enterprise Network Assurance.** Backwards
compatible with 0.3.0 (snapshot schema 2 with additive keys). Upgrade notes:
[docs/migration-0.3.1.md](docs/migration-0.3.1.md).

### Added
- Discovery confidence (`HIGH` / `MEDIUM` / `LOW` / `UNKNOWN`) and `verified` flag in
  discovery results, the discovery table and the CSV export.
- Identity verification between PRE and POST (`netfish.assurance.identity`):
  `VERIFIED`, `PARTIALLY_VERIFIED`, `MISMATCH`, `UNVERIFIED`; stack aware (switchover is
  not a mismatch, member changes are); expected hardware changes accepted only through
  the assurance policy (`accepted_by_policy`, never VERIFIED).
- Command registry (`collection/data/commands.yaml`, `--command-registry`) with
  equivalent spellings, sensitive/RAW-only flags and the read-only filter; collection
  plan per device stored in the snapshot and printed by `--dry-run`; per-cycle RAW
  cache (equivalent commands run once, PRE never reused as POST); evidence records
  (run/snapshot/device ID, phase, requested/executed command, timestamp, duration,
  status, checksum); command statuses `SUCCESS`, `UNSUPPORTED`, `NOT_APPLICABLE`,
  `TIMEOUT`, `AUTH_ERROR`, `CONNECTION_ERROR`, `AUTHORIZATION_ERROR`, `COMMAND_ERROR`,
  `PARSE_ERROR`, `SKIPPED`.
- Parser selector native -> plugin -> NTC -> Genie -> RAW with statuses `PARSED`,
  `PARTIALLY_PARSED`, `NO_PARSER`, `PARSE_ERROR`, `RAW_ONLY`, `VALID_EMPTY`
  (`--parser-order`); "feature not enabled" answers (`% BGP not active`, ...) are
  `VALID_EMPTY`; parsed outputs saved under `parsed/`.
- Auto learn detection: learn models built from the commands that were executed
  (`--no-auto-learn`), and `netfish features detect --os X -cf FILE` offline.
- 25 enterprise learn models with schema version, evidence references, supported and
  missing fields and completeness; native IOS-XE parsers for the enterprise commands
  (environment, stack, transceivers, EtherChannel, CDP/LLDP detail, port security,
  802.1X sessions, DHCP snooping, DAI, device tracking, PoE, NTP, HSRP/VRRP, ...).
- `enterprise` profile (58 IOS-XE commands: the 43 requested plus evaluated extras;
  shorter NX-OS and EOS lists), classified Required / Optional / Capability dependent /
  High cost / Sensitive. Profile commands accept `cost`, `sensitive`, `timeout`.
- Semantic comparison (`netfish.semantic`): PASS / CHANGE / WARNING / FAIL / UNVERIFIED
  / NOT_APPLICABLE per feature and object, reload detection, counter delta engine
  (reset, reboot, rollover, missing, units; a decrease is never an improvement; YAML
  thresholds per counter and interface), `--assurance-policy`.
- Health checks: `hardware.power_supplies`, `hardware.fans`, `hardware.temperature`,
  `hardware.stack`, `interfaces.errors`, `interfaces.flapping` (NOT_ASSESSED without
  evidence), `interfaces.optics`, `l2.stp`, `l2.etherchannel`, `system.ntp`,
  `poe.budget`; all run offline from a snapshot.
- Progress bars shared by CLI and interactive mode (Rich optional, plain fallback,
  `--no-progress`); `--resume` from per-device checkpoints; `--retry-failed [SNAPSHOT]`
  (bounded, authentication failures skipped unless `--retry-auth`; real timestamps kept
  and `outside_original_window` flagged); `--command-retries N` (timeouts only, max 3);
  `post --reuse-pre`.
- `netfish parsers coverage --snapshot` (unsupported commands never mixed with parse
  errors).
- Interactive mode: plan preview, profile list, auto learn detection, discovery and
  command retries in Advanced Options, retry failed devices after a run, PRE reuse from
  the manifest in a new session, snapshot parser coverage.
- Reports: *Network assurance* section (device identity, collection summary,
  validation summary, interfaces, STP, EtherChannel, VLAN, routing, BGP, OSPF, CDP,
  LLDP, hardware, environment, security, counter deltas, health checks, configuration
  changes, RAW evidence, parser coverage, unsupported commands, unverified results) with
  filters by device, feature, result, severity and changed objects; WARNING orange,
  UNVERIFIED / NOT_APPLICABLE gray; Excel sheets and JUnit `assurance.<device>` suites;
  JSON keys `assurance`, `assurance_status`, `parser_coverage`, `collection`.
- `netfish.topology.evidence`: adjacency models read from a snapshot for the 0.4.0
  topology builder (no new dependency).
- `netfish[ntc]` extra; offline enterprise lab `examples/lab/testbed_enterprise*.yaml`
  (synthetic C9300 stack, before/after a simulated failure);
  `examples/policies/assurance-policy.yaml`.

### Changed
- `netfish compare` prints `Semantic comparison:` and `Assurance status:`; the exit
  code can only become stricter (semantic FAIL -> 1, UNVERIFIED -> 4 when the 0.3.0
  result is PASS). Reports follow the same rule.
- The health placeholder `environment.status` is replaced by the hardware checks.
- HTML reports: WARNING is orange (was yellow).
- Discovery CSV: new last column `confidence`.

### Security
- Collection stays read-only (configuration commands are rejected by the registry).
- Passwords are never written to manifests, checkpoints, logs or reports; the PRE
  settings stored for `--reuse-pre` hold the username only.
- `show running-config` is stored only as the backup (owner-only permissions where the
  OS allows it) and masked in every report; RAW outputs are HTML-escaped and the HTML
  keeps its strict Content-Security-Policy.

### Known limitations
- Tested only with synthetic outputs and mock devices: **no real device and no
  real-output fixture** was used for 0.3.1 (see docs/testing.md for the manual
  validation procedure). Fixtures for C9400/C9500, IOSv/IOSvL2, N9K and EOS enterprise
  commands are pending.
- No parser yet for `show ip protocols`, `show lacp neighbor|internal`,
  `show ntp associations`, `show switch stack-ports summary`; `show license summary`
  (17.x layout) fails the NTC template: they stay RAW evidence.
- The per-command `timeout:` of a profile is recorded in the plan but not applied yet.
- Interface flapping and logs are `NOT_ASSESSED`.
- Enterprise models are IOS / IOS-XE only; NX-OS and EOS keep the 0.3.0 models.

## [0.3.0] - 2026-12-11

Intelligent device discovery and network assurance. Includes the 0.2.1 reliability and
security fixes. Upgrade notes: [docs/migration-0.3.md](docs/migration-0.3.md).

### Not in this release (see docs/roadmap.md)
- The large set of new learn features (STP, EtherChannel, HSRP/VRRP, vPC, NVE/VNI,
  environment, inventory, NTP, CDP/LLDP, ...): commands without a parser stay RAW
  evidence and are not listed as supported.
- The advanced interface/routing/L2 comparison engine, SNMP identification, a progress
  bar in the interactive mode, HTML/Excel health reports.
- Topology, cross-device validation and drift (0.4.0) and multivendor adapters (0.5.0):
  only contracts exist.
- Discovery, capability and health logic is tested with synthetic outputs in each OS's
  documented format, not with captures from real devices.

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
- Device discovery (`netfish discover`, `netfish.discovery`): Netmiko `SSHDetect`
  proposes a driver and Netfish verifies it with the device's own identification output;
  inventory, `--platform`, PRE snapshot and cache answers are verified the same way.
  Writes `Inventory.csv/json`, `Capabilities.json`, a `testbed.yaml` that references the
  password (`%ENV`, `%KEYRING`, `%ASK`), redacted `RAW/` outputs and `discovery.log`.
  Platforms: ios, iosxe, nxos, iosxr, asa, eos, junos, f5, fortios, panos (identification
  only; see the support matrix). Docs: `docs/discovery.md`, `docs/inventory.md`.
- Device identity with provenance (hostname, vendor, model, family, version, serial,
  stack members) and hardware family detection from the model string.
- Capability engine (`netfish.capabilities`): hardware, software and operational levels;
  states SUPPORTED, ENABLED, DISABLED, NOT_CONFIGURED, UNSUPPORTED, UNKNOWN and
  DETECTION_FAILED, with the evidence line. `docs/device-capabilities.md`.
- Discovery cache (`~/.netfish/discovery-cache.json`, 7-day TTL, no credentials or
  outputs), `--refresh`, `--no-cache`, `--cache-file`, and `netfish inventory
  list|show|clear-cache`.
- `netfish health` (live with the `health` profile, or offline with `--snapshot`): CPU,
  memory, interfaces, BGP/OSPF neighbors and VLANs; a transparent weighted score and
  coverage; missing data is `UNKNOWN`; a failed critical check fails the device and caps
  its score. Environment and logs are collected but not assessed yet.
  `docs/health-check.md`.
- `netfish parsers audit` (native / Genie / RAW-only per command, with the features that
  use it) and `netfish parsers test` (parse a saved output). `docs/parser-coverage.md`.
- Native parsers: IOS/IOS-XE `show processes cpu [sorted]` and `show processes memory
  [sorted]`, NX-OS `show system resources`.
- Interactive mode: `netfish` with no arguments on a terminal, `netfish interactive` or
  `nf`. Nine menus (PRE, POST, compare, validate, health, golden, reports, parser tools,
  testbeds/discovery) that run the same code as the direct commands; B/Q navigation,
  safe Ctrl+C, no blocking without a terminal, session memory without writing
  credentials. Rich is optional (`netfish[interactive]`). `docs/interactive-mode.md`.
- HTML report version 2: executive summary with separate device / validation / change
  counters, an expandable activity tree (device, feature, object, raw commands,
  configuration), search, status/platform/model filters, side-by-side and unified diffs,
  light and dark mode, network health of the POST snapshot (informational). Still one
  offline file; the only script is allowed by its SHA-256 hash in the CSP.
  `docs/html-reports.md`.
- The report model gains `tree`, `summary` and `health`, shared by every format.
- `netfish support`: support level per platform (DISCOVERY, CONNECT, EXECUTE, RAW, PARSE,
  LEARN, VALIDATE, ASSURANCE) with the evidence for each level.
- Contracts for 0.4/0.5 (not implemented): `netfish.topology` data models and protocols
  for topology, cross-device rules and drift; `netfish.vendors` adapter registry derived
  from the existing tables. `netfish topology` and `netfish drift` only report that they
  are planned. `docs/roadmap.md`.
- Profiles accept `required_features` as an alias of `features`.
- CI: coverage threshold (90%), CLI smoke tests, wheel and sdist install tests on Windows
  and Linux, `pip-audit` of the runtime dependencies.
- Profile commands accept `requires`, `models` and `families`; profiles accept
  `optional_features`. The `upgrade` and `datacenter` profiles skip vPC/FEX/NVE/EVPN and
  stack commands when the device reports the capability as not configured.

### Changed
- The `health` profile also learns `interface`, plus `bgp`, `ospf` and `vlan` when the
  device has them (optional features).
- `% Invalid input detected` is classified `COMMAND_NOT_SUPPORTED` (was `COMMAND_ERROR`).
- `Snapshot` stores `identities`, `discovery` and `capabilities` metadata (empty unless
  discovery ran).
- `pre` no longer needs `--platform` or `os:`: devices without a platform are detected
  first; IOS-XE is never assumed. An unidentified device is recorded as
  `DETECTION_ERROR` and is not contacted again (exit 3). Inventories generated by
  `build_testbed` use `os: unknown` instead of `iosxe`.
- The IOS `show version` parser accepts chassis lines with `NNNK bytes of memory`
  without a second value (classic IOS switches such as the 2960-X).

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


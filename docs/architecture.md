# Architecture (0.3.1)

```
                 +-------------------- netfish CLI / interactive mode ---------------------+
                 |  pre/post (--dry-run, --discover, --resume, --retry-failed, --reuse-pre)  |
                 |  compare / report / health / parsers coverage / features detect          |
                 +---------------------------------+----------------------------------------+
                                                   |
   inventory / testbed --> discovery (identity, confidence) --> capabilities
                                                   |
                                   collection plan (per device)
                  profile + command files + learn features + capabilities + registry
                                                   |
                          CollectionContext (one cycle, one device)
             command registry (aliases, equivalence keys, sensitive, read-only filter)
             RAW cache: equivalent commands executed once; failures replayed, not retried
             statuses SUCCESS / UNSUPPORTED / NOT_APPLICABLE / TIMEOUT / AUTH_ERROR / ...
                                                   |
                     parser selector: native -> plugin -> ntc -> genie -> RAW
                     PARSED / PARTIALLY_PARSED / VALID_EMPTY / NO_PARSER / PARSE_ERROR / RAW_ONLY
                                                   |
                learn models (ops/*.py, ops/enterprise.py) + auto learn detection
                schema version, evidence refs, supported/missing fields, completeness
                                                   |
                   Snapshot (manifest v2 + additive keys, raw/, parsed/, backup/)
                   checkpoints per device (resume), attempts, device_runs (retries)
                                                   |
        +-----------------------+------------------+------------------+---------------------+
        |                       |                  |                  |                     |
  compare (0.3.0 diff)   semantic engine     health engine     parser coverage     topology (0.3.2)
  + compat policy        identity verify     offline checks    analyzer            build, roles, layout,
                                                                                   cross-device validation,
                                                                                   exporters
                         rules per feature
                         counter deltas
        +-----------------------+------------------+------------------+
                                                   |
                    report model --> HTML (offline, CSP, escaped RAW) / Excel / JSON / JUnit
```

## Modules

| Module | Role |
|---|---|
| `netfish.discovery` | identifies platform/model/serial; `DiscoveryResult.confidence` (HIGH/MEDIUM/LOW/UNKNOWN) and `verified` |
| `netfish.capabilities` | detects stackwise, stp, poe, bgp, ospf, lacp, ... from probes; drives capability-dependent commands |
| `netfish.collection.registry` | command registry (`collection/data/commands.yaml`, extendable with `--command-registry`): aliases, equivalence keys, sensitive/RAW-only flags, read-only check, `detect_features` |
| `netfish.collection.plan` | collection plan per device (`RUN`, `NOT_APPLICABLE`, `UNSUPPORTED`, `SKIPPED`), deduplication, stored in the snapshot, printed by `--dry-run` |
| `netfish.collection.context` | the per-cycle RAW cache and evidence records (timestamps, duration, checksum, attempts) |
| `netfish.collection.progress` | `ProgressTracker` + Rich/plain renderers shared by CLI and interactive mode |
| `netfish.collection.checkpoint` | per-device checkpoints for `--resume` (atomic, owner-only, no credentials) |
| `netfish.parsing.selector` | parser selection and parse statuses; `parsing.coverage` the snapshot analyzer |
| `netfish.ops.enterprise` | 25 enterprise learn models (interface detail/counters/status, switchport, trunk, transceiver, STP, EtherChannel, MAC table, CDP, LLDP, inventory, stack, environment, HSRP, VRRP, EIGRP, NTP, PoE, port security, 802.1X sessions, DHCP snooping, bindings, DAI, device tracking) |
| `netfish.assurance.identity` | identity verification (VERIFIED / PARTIALLY_VERIFIED / MISMATCH / UNVERIFIED) and policy for expected hardware changes |
| `netfish.semantic` | status model, rules per feature, counter delta engine, assurance policy (YAML) |
| `netfish.health` | health checks on a snapshot, offline |
| `netfish.reports` | one report model rendered as HTML/Excel/JSON/JUnit |
| `netfish.topology.evidence` | reads CDP/LLDP/EtherChannel/interface/identity models from a snapshot |
| `netfish.topology.build` / `models` / `roles` | (0.3.2) topology builder (`build_topology`), models (`NetworkTopology`, `DeviceNode`, `TopologyLink`, `LinkEnd`), link certainty, role detection with overrides |
| `netfish.topology.validation` / `graph` | (0.3.2) cross-device validation, redundancy, possible single points of failure (articulation points, bridges) |
| `netfish.topology.layout` | (0.3.2) 8 layouts, saved positions |
| `netfish.topology.exporters` | (0.3.2) HTML viewer, VSDX (+ structural check), Draw.io, JSON, GraphML, SVG, Excel, PNG; redaction; standard library only |
| `netfish.topology.synthetic` | (0.3.2) synthetic scenarios for tests and benchmarks (never presented as real data) |
| `netfish.topology.classify` / `states` / `filters` | (0.3.3) device classification with evidence; independent states; filters and network views |
| `netfish.topology.discovery` / `picker` / `credentials` | (0.3.3) discovery modes and policy, selection menu, credential profiles |
| `netfish.topology.workspace` / `update` / `identity` | (0.3.3) editable overlay over the evidence, incremental updates, device matching |
| `netfish.topology.exporters.editor` + `assets/` | (0.3.3) offline HTML editor (vanilla JavaScript; the model and exporters also run in Node for the tests) |
| `netfish.cli_workspace` | (0.3.3) `netfish topology edit/update/export/views/bulk/credentials` |
| `netfish.cli_topology` | (0.3.2) `netfish topology discover/validate/show` and `netfish diagram` |
| `netfish.parsing.registry` | (0.3.2) parser registry and metadata across all backends; theoretical coverage |
| `netfish.parsing.schemas` | (0.3.2) schema catalog (`parsing/data/schemas.yaml`), normalization of any backend result to netfish objects, compatibility, field policies |
| `netfish.parsing.user` | (0.3.2) user-defined parsers from registered directories (regex / TextFSM / trusted Python) |
| `netfish.genie_derived` | (0.3.2) parsers adapted from genieparser (Apache-2.0) that parse a RAW string without pyATS/Genie |
| `netfish.normalize` | (0.3.2) normalizers (interfaces, MAC, IP, VLAN, VRF, admin/oper states, duplex, MTU, numbers, speed, memory, temperature, power, optical dBm, durations, timestamps) |
| `netfish.assurance.commands` | (0.3.2) PRE/POST comparison per device, command, object and field; RAW and configuration fallbacks |
| `netfish.rawnorm` / `netfish.config_tree` | (0.3.2) conservative RAW normalization; hierarchical running-config parsing and comparison |

## Principles

* **Read-only**: the registry rejects configuration commands; collection never sends
  configuration. Reload/config helpers of the session API are not used by pre/post.
* **No PASS without evidence**: missing or partial models are UNVERIFIED; empty parser
  results on outputs with data are PARSE_ERROR, never "no changes".
* **No secrets at rest**: passwords are never written (manifest, checkpoints, logs,
  reports); `show running-config` is the backup only, masked in reports.
* **Bounded retries**: command retries only for timeouts (max 3), never for
  authentication errors; `--retry-failed` skips devices that failed authentication
  unless `--retry-auth` is given, to avoid account lockouts.
* **Additive schema**: manifest schema 2 with new keys; 0.3.0 snapshots keep working.
* **No new required dependencies**: Rich, NTC templates and Genie stay optional; the
  topology engine and diagram exporters (0.3.2) use only the standard library (graph
  algorithms, layouts, ZIP/XML for VSDX and Draw.io).

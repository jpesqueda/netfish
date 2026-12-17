# Health check

`netfish health` assesses device health from a snapshot: one it collects now with the
`health` profile, or any saved snapshot.

```console
netfish health -t testbed.yaml                        # live
netfish health -hf devices.csv -u admin -o Health
netfish health --snapshot CHG1/Pre_Checks --json h.json   # offline
```

Live runs save the snapshot under `<output>/<change or Health>/Health_<UTC timestamp>/`
together with `health.json`; the log goes to `<output>/<change or Health>/Logs/`. Offline runs never change the snapshot. All the collection
options of `pre` apply (`--platform`, `--profile`, `-c`, `--workers`, `--dry-run`,
discovery cache options, ...).

## Checks

| Check | Category | Severity | Data source |
|---|---|---|---|
| `device.reachable` | system | critical | capture record |
| `system.cpu` | system | major | IOS/IOS-XE `show processes cpu [sorted]` (5-minute average); NX-OS `show system resources` (instantaneous, 100 - idle) |
| `system.memory` | system | major | IOS/IOS-XE processor pool of `show processes memory [sorted]`; NX-OS `show system resources` |
| `interfaces.enabled_down` | interfaces | minor | `interface` feature: enabled interfaces whose status or line protocol is not up |
| `routing.bgp_sessions` | routing | critical | `bgp` feature: every neighbor established |
| `routing.ospf_adjacencies` | routing | critical | `ospf` feature: every neighbor FULL or 2WAY |
| `l2.vlans` | l2 | minor | `vlan` feature: every VLAN active |
| `hardware.power_supplies` | hardware | critical | `environment` model (`show environment all`): every present PSU in a good state (0.3.1) |
| `hardware.fans` | hardware | major | `environment` model: every present fan OK |
| `hardware.temperature` | hardware | major | `environment` model: the **device's own** sensor state (green/yellow/red); no universal threshold |
| `hardware.stack` | hardware | major | `stack` model (`show switch`): every member Ready |
| `interfaces.errors` | interfaces | minor | `interface_counters` or parsed `show interfaces counters errors`: interfaces with error counters > 0 (a single snapshot shows totals, not deltas; use compare for deltas) |
| `interfaces.flapping` | interfaces | - | `NOT_ASSESSED` unless there is evidence (logs/last-flap); never guessed |
| `interfaces.optics` | interfaces | major | `transceiver` model: Rx/Tx outside the device's own alarm/warning thresholds |
| `l2.stp` | l2 | major | `stp` model: inconsistent/blocked-by-error ports |
| `l2.etherchannel` | l2 | major | `etherchannel` model: members not bundled, bundles down |
| `system.ntp` | system | minor | `ntp` model: synchronized |
| `poe.budget` | system | minor | `poe` model: used/available power (WARNING from 80 %, FAIL from 95 % of the budget; `HealthPolicy.poe_warn` / `poe_fail`) |
| `logs.status` | logs | - | collected as raw evidence; **not assessed yet** |

All checks run offline on a saved snapshot (`netfish health -s <snapshot>`), without
connecting to the devices again; when a model is missing from the snapshot it is rebuilt
from the RAW evidence if possible, otherwise the check is `NOT_ASSESSED`. The `health`
profile collects the commands these checks need.

Thresholds (percent, `warn <= value < fail` is WARNING): `--cpu-warn 70 --cpu-fail 90
--memory-warn 80 --memory-fail 90`.

BGP neighbors that are administratively shut (`Idle (Admin)`) are listed in the message
and not counted. A device with no neighbors is `NOT_APPLICABLE` for that check.

## Statuses

| Status | Meaning | Scored | In coverage |
|---|---|---|---|
| `PASS` | Healthy | 1 | yes |
| `WARNING` | Degraded | 0.5 | yes |
| `FAIL` | Unhealthy | 0 | yes |
| `UNKNOWN` | Data missing from the snapshot, failed or unparseable | 0 | yes (not evaluated) |
| `NOT_APPLICABLE` | The function is not present on the device | no | no |
| `NOT_ASSESSED` | No parser for the platform yet, or a function not assessed yet (environment, logs) | no | no |

Missing data is never `PASS`: a snapshot taken without the `health` profile usually
lacks CPU and memory data, so those checks are `UNKNOWN` and the run exits 4. `NOT_ASSESSED` checks are listed in the report so the
gaps are visible; for example CPU and memory on EOS and F5 have no parser yet.

## Score

```
score = 100 * sum(weight * credit) / sum(weight)     over PASS/WARNING/FAIL/UNKNOWN checks
weight: critical 5, major 3, minor 1
credit: PASS 1, WARNING 0.5, FAIL 0, UNKNOWN 0
```

A failed **critical** check makes the device `FAIL` and caps its score at 40, so it
cannot be averaged away by healthy checks. Coverage is the share of applicable checks
(PASS/WARNING/FAIL/UNKNOWN) that could be evaluated.

The device status is the worst of: `FAIL` (any failed check), `UNKNOWN` (any unknown
check, or nothing evaluated), `WARNING`, `PASS`. The overall status is the worst device
status; the report shows the mean and the lowest device score.

## Exit codes

| Code | When |
|---|---|
| 0 | PASS or WARNING |
| 1 | A check failed, or the lowest score is below `--min-score` |
| 3 | A device could not be collected (live) |
| 4 | Data missing (`UNKNOWN`) and nothing failed |

## JSON

`health.json` holds the policy, the scoring constants, and for each device its status,
score, coverage, failed critical checks, per-category status and every check with its
message, value and source command or feature.

# Upgrading from 0.2.x to 0.3.0

0.3.0 keeps every 0.2 command and option. Snapshots written by 0.2.x load and compare
as before. The changes below are stricter on purpose: each one removes a way to get a
PASS without evidence.

## Behaviour changes

| Area | 0.2.x | 0.3.0 |
|---|---|---|
| Validation with only SKIP results, or no checks | PASS | PARTIAL (exit 4) |
| Rule whose `devices`/`platforms` filter matches nothing | silently ignored | PARTIAL with `DEVICE_NOT_FOUND` / `PLATFORM_NOT_MATCHED` (SKIP for optional rules) |
| `unchanged` on a field missing on both sides | PASS | PARTIAL |
| Comparing a snapshot with itself | PASS | refused (exit 2); cannot be forced |
| PRE/POST of different change IDs or profiles, POST older than PRE, device identity changed | compared | refused (exit 2) unless `--force --force-reason "..."`; the override is recorded |
| `% Invalid input detected` | `COMMAND_ERROR` | `COMMAND_NOT_SUPPORTED` |
| Authorization / privilege errors | `COMMAND_ERROR` | `AUTHORIZATION_ERROR` / `PRIVILEGE_ERROR`, never skipped on optional commands |
| `pre` without `--platform` or `os:` | error | the platform is detected; unidentified devices are `DETECTION_ERROR` (exit 3) |
| Generated testbeds (`build_testbed`) without a platform | `os: iosxe` | `os: unknown` (detected) |
| HTML report | no JavaScript | one inline script allowed by its SHA-256 hash in the CSP |
| `health` profile | platform + raw commands | also `interface`, optional `bgp`/`ospf`/`vlan` |
| `upgrade` / `datacenter` profiles | always ran stack/vPC/FEX/NVE/EVPN commands | skip them when the device reports the capability as not configured |

## New options

- `--min-coverage PCT` (validate, post), `--strict-integrity`, `--force`,
  `--force-reason` (post, validate, report, compare), `report --redact|--sanitize`.
- Discovery cache: `--refresh`, `--no-cache`, `--cache-file` on `pre`/`post`/`discover`.
- `NETFISH_SNAPSHOT_KEY`: sign manifests with HMAC-SHA256 and verify the signature.
- `NETFISH_CACHE_DIR`: where the discovery cache lives.

## New commands

`netfish` (interactive, on a terminal), `netfish interactive`, `netfish discover`,
`netfish inventory list|show|clear-cache`, `netfish health`, `netfish parsers
audit|test`, `netfish support`.

## Python API

- `Snapshot` has new fields `identities`, `discovery`, `capabilities` (empty unless
  discovery ran). `ValidationReport` has `coverage`; `CheckResult` has `reason` and
  `rule_id`; `ComparisonReport` has `compatibility`.
- `compare(..., policy="activity", force=False, force_reason=None)`;
  `Snapshot.load(..., strict_integrity=False)`.
- The report model gains `tree`, `summary` and `health`.
- New packages: `netfish.discovery`, `netfish.capabilities`, `netfish.health`,
  `netfish.interactive`, `netfish.redaction`, `netfish.support`, and contracts in
  `netfish.topology` and `netfish.vendors`.

## Scripts and pipelines

If a pipeline compared a snapshot with itself, or relied on all-SKIP validations being
PASS, it now gets exit 2 or 4. That is the intended fix: those runs never verified
anything.

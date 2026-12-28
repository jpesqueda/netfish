# Testing

What was tested for 0.3.3, and what was not: [test-report-0.3.3.md](test-report-0.3.3.md).

`python -m pytest` runs everything offline (no device, no network). Genie tests are
skipped unless `netfish[genie]` is installed; the editor tests need `node`, and its browser
tests `playwright` plus Chrome (`NETFISH_CHROME` to choose it).

## Categories

| Category | Where | What it proves |
|---|---|---|
| Unit | `tests/test_031_collection.py`, `tests/test_031_assurance.py`, `tests/test_health.py`, ... | registry, plan, cache, parser statuses, identity states, counter engine, policy validation, rules, health checks |
| Parser (synthetic fixtures) | `tests/fixtures/<os>/<command>/<case>/` via `tests/test_parsers_golden.py` | each parser against an expected JSON |
| Integration (mock lab) | `tests/test_031_cli.py`, `tests/test_interactive.py`, `tests/test_reports.py`, `tests/test_activity.py` | PRE/POST/compare/report/health/coverage/retry/resume/reuse-pre end to end with `protocol: mock` devices |
| Synthetic outputs | `examples/lab/mocks*/ACC-SW1`, `tests/fixtures/iosxe/*/synthetic_c9300_stack` | hand-written C9300 2-member stack in the documented format; **not real captures** (`tests/fixtures/iosxe/SYNTHETIC.md`) |
| Topology 0.3.3 | `tests/test_033_*.py` | classification, states, discovery modes, workspace, 500-device scenario, exports, CLI and menu; the editor in Node and in Chrome |
| Real-output fixtures | none added in 0.3.1 | - |
| Real devices | **not run** for 0.3.1 | - |

## Pending tests (not done for 0.3.1)

* Real-output fixtures (anonymized captures) for Catalyst 9300, 9400 and 9500 on 17.x,
  IOSv / IOSvL2, Nexus 9000 and EOS for every enterprise command.
* A run against real devices or a CML/EVE-NG lab (IOSv, IOSvL2, Cat9kv, NX-OSv, cEOS).
* Windows 10/11 end-to-end run with Netmiko against a lab (the test suite itself is
  OS independent and runs on Windows; it was run on Linux for this release).
* Account lockout behaviour against a real AAA server (the logic never retries
  authentication errors; that was tested with mock devices only).

## Manual validation procedure on real hardware

Use a lab or a maintenance window with read-only credentials.

1. `netfish discover -hf hosts.txt -u <ro-user>`: check platform, model, serial and
   `confidence` HIGH for every device.
2. `netfish pre -hf hosts.txt -u <ro-user> --profile enterprise --dry-run`: review the
   plan (commands, NOT_APPLICABLE/UNSUPPORTED decisions).
3. `netfish pre ... --profile enterprise -o LAB1`: every device SUCCESS or PARTIAL with a
   reason; no device AUTH_ERROR; the AAA accounting log shows only `show` commands.
4. `netfish parsers coverage -s LAB1/Pre_Checks --json cov.json`: list every
   `PARSE_ERROR` / `PARTIALLY_PARSED`; compare the RAW in `raw/` with the JSON in
   `parsed/` for at least `show interfaces`, `show etherchannel summary`,
   `show environment all`, `show switch`, `show cdp/lldp neighbors detail`.
5. Without changing anything, `netfish post --pre LAB1/Pre_Checks --reuse-pre -o LAB1
   --compare`: expected assurance PASS or CHANGE only (counters, MACs); any FAIL or
   UNVERIFIED must be explained.
6. Make a controlled change (shut a lab port, remove a port-channel member, pull a
   redundant PSU cable) and run POST again: the semantic comparison must report FAIL on
   that object, and nothing unrelated.
7. `netfish report --snapshot LAB1/Post_Checks --pre LAB1/Pre_Checks --format html,xlsx`:
   open the HTML offline; check that `show running-config` secrets are masked.
8. Send the anonymized RAW outputs that failed to parse as new fixtures
   (`tests/fixtures/<os>/<command>/<case>/`, with a provenance note).

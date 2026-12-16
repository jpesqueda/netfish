# Upgrading from 0.3.0 to 0.3.1

0.3.1 is backwards compatible: existing commands, options, profiles, snapshots and
reports keep working. What changes for you:

1. **Snapshots** gain additive manifest keys (`plans`, `evidence`, `models`, `parsing`,
   `collection`, `attempts`, `run_id`) and a `parsed/` folder per device. 0.3.0
   snapshots load as before; compare a 0.3.0 PRE with a 0.3.1 POST normally (the new
   semantic layer uses what both sides have, and says UNVERIFIED for the rest).
   `--reuse-pre` and `--retry-failed` need a PRE taken with 0.3.1.
2. **Comparison output** has two new lines: `Semantic comparison:` (findings) and
   `Assurance status:`. The `Overall status` is computed as in 0.3.0. The exit code can
   only get stricter: with a 0.3.0 result of PASS, a semantic FAIL now exits 1 and
   UNVERIFIED exits 4. CI pipelines that relied on exit 0 for unchanged-but-broken
   evidence (for example a feature collected on PRE and missing on POST) will now see 4.
3. **Reports** have a new *Network assurance* section (HTML), new sheets (Excel:
   Assurance, Assurance models, Counter deltas, Health, Parser coverage, Unsupported
   commands), a new `assurance.<device>` JUnit suite and new JSON keys (`assurance`,
   `assurance_status`, `parser_coverage`, `collection`). In HTML, WARNING is now orange
   (it was yellow, like CHANGE).
4. **Health**: `environment.status` (a 0.3.0 placeholder) is replaced by
   `hardware.power_supplies`, `hardware.fans`, `hardware.temperature`,
   `hardware.stack`, plus `interfaces.errors`, `interfaces.optics`, `l2.stp`,
   `l2.etherchannel`, `system.ntp` and `poe.budget`. Checks without data are
   `NOT_ASSESSED`. The `health` profile collects the extra commands.
5. **Discovery** CSV export has a new last column `confidence`.
6. **Packaging**: new extra `netfish[ntc]` (NTC templates as a parser candidate).
   No new required dependency; Rich stays optional (`netfish[interactive]`) and the
   progress display falls back to plain text without it.
7. **Profiles**: profile commands accept `cost`, `sensitive` and `timeout`; the new
   `enterprise` profile is built in.

Nothing needs to be migrated by hand.

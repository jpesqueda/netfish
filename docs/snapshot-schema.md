# Snapshot schema (0.3.1)

`schema_version` stays **2**. Everything added in 0.3.1 is an *additive* key of
`manifest.json`: 0.3.0 can still read a 0.3.1 snapshot (it ignores the new keys), and
0.3.1 reads 0.3.0 snapshots (the new keys are empty). Every file is covered by the
SHA-256 integrity list, as before.

## Layout (`layout: "parsed"`)

```
Pre_Checks/
  manifest.json
  <device>/
    <feature>.json          learn models (one per feature)
    raw/<command>.txt       RAW outputs of every executed command
    parsed/<command>.json   structured output of each parsed command (parser selector)
    backup/running-config.txt   configuration backup (sensitive; owner-only where possible)
```

## New manifest keys

| Key | Content |
|---|---|
| `run_id` | UUID of the collection run (also on every evidence record) |
| `plans` | per device: requested features/commands, decision per command (`RUN`, `NOT_APPLICABLE`, `UNSUPPORTED`, `SKIPPED`), classification, deduplicated aliases, counts |
| `evidence` | per device, one record per executed command: run/snapshot/device ID, phase, `requested` and `executed` command, `started_at`, `duration`, `status` (`SUCCESS`, `UNSUPPORTED`, `NOT_APPLICABLE`, `TIMEOUT`, `AUTH_ERROR`, `CONNECTION_ERROR`, `AUTHORIZATION_ERROR`, `COMMAND_ERROR`, `PARSE_ERROR`, `SKIPPED`), `checksum` (sha256 of the output), `size`, `attempts`, `served` (requests answered from the cycle cache), `sensitive`, `stored_as` |
| `models` | per device and feature: `schema_version`, `category`, `platform`, `collected_at`, `completeness` (`COMPLETE`/`PARTIAL`), `objects`, `supported_fields`, `missing_fields`, `evidence` (commands and checksums the model was built from), `auto` (built by auto learn detection) |
| `parsing` | per device and command: parser status (`PARSED`, `PARTIALLY_PARSED`, `NO_PARSER`, `PARSE_ERROR`, `RAW_ONLY`, `VALID_EMPTY`), parser and version, coverage, warnings, candidates tried |
| `collection` | settings needed by `post --reuse-pre` and `--retry-failed`: testbed path or inventory records, username, profile, command files, CLI options, validation files, `device_runs` (retries/resumes, with `outside_original_window`). **Never passwords.** |
| `attempts` | list of collection attempts (`initial`, `retry`, `resumed-from-checkpoint`) with run ID, start/end times and devices |
| `identities` | per device identity (0.3.0) plus `stack_serials` / `stack_members` from `show version` |
| `discovery` | per device discovery result, now with `verified` and `confidence` (`HIGH`/`MEDIUM`/`LOW`/`UNKNOWN`) |

## Rules kept by the writer

* passwords, enable secrets and tokens are never written (testbeds keep `%ENV{...}`
  references; the manifest stores the username only);
* `show running-config` is written only as the backup and masked in reports;
* a PRE output is never reused as POST evidence (the RAW cache lives for one cycle);
* evidence collected by `--retry-failed` or `--resume` keeps its real timestamps; a
  device collected outside the original window is flagged `outside_original_window`.

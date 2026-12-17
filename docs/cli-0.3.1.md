# CLI additions in 0.3.1

All options are additive; 0.3.0 command lines keep working.

## `netfish pre` / `netfish post`

| Option | Meaning |
|---|---|
| `--profile enterprise` | built-in enterprise profile ([enterprise-profile.md](enterprise-profile.md)) |
| `--dry-run` | print the collection plan per device (decision and class of every command, deduplicated aliases) and exit; nothing is executed. With `--discover` it connects only to identify the platform |
| `--discover` | run discovery first (identity + confidence); platform `auto` devices get their platform from it |
| `--no-progress` | no progress bars (plain summary only) |
| `--no-auto-learn` | do not build extra learn models from the executed commands |
| `--command-retries N` | retry a command that **timed out** up to N times (0-3, default 0); authentication errors are never retried |
| `--parser-order LIST` | parser candidates in order (`native,plugin,ntc,genie`) |
| `--command-registry FILE` | extra command registry YAML (repeatable) |
| `--resume` | continue an interrupted run from its per-device checkpoints |
| `--retry-failed [SNAPSHOT]` | collect again only the failed/incomplete devices of a snapshot and merge them (real timestamps kept, `outside_original_window` flagged) |
| `--retry-auth` | with `--retry-failed`: also retry devices that failed authentication |
| `--reuse-pre` (post) | take inventory, profile, command files, options and validation files from the PRE manifest (`--pre`); the password is asked again |
| `--assurance-policy YAML` | identity / reload / semantic / counter thresholds ([semantic-comparison.md](semantic-comparison.md)) |

Examples:

```
netfish pre -hf hosts.txt -u admin --profile enterprise --dry-run
netfish pre -hf hosts.txt -u admin --profile enterprise -o CHG123 --change CHG123
netfish pre -hf hosts.txt -u admin --profile enterprise -o CHG123 --retry-failed CHG123/Pre_Checks
netfish post --pre ./CHG123/Pre_Checks --reuse-pre -o CHG123 --compare --report html,xlsx
netfish compare --pre CHG123/Pre_Checks --post CHG123/Post_Checks --assurance-policy policy.yaml
```

## Other commands

| Command | Meaning |
|---|---|
| `netfish parsers coverage -s SNAPSHOT [--json FILE]` | parser coverage of a saved snapshot |
| `netfish features detect --os iosxe -cf commands.txt [--json]` | learn models a command file can build (complete or partial), offline |
| `netfish health -s SNAPSHOT` | health checks from a saved snapshot, without connecting |
| `netfish discover ...` | table and CSV now include the discovery `confidence` |

## Exit codes

Unchanged ([exit-codes.md](exit-codes.md)); the semantic layer can only make them
stricter (FAIL -> 1, UNVERIFIED -> 4 when the 0.3.0 result is PASS).

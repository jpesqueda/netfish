# Reports

`netfish report` builds reports of a change activity from the saved snapshots, offline:

```powershell
netfish report --change CHG12345 -F html,xlsx,junit,json
netfish report -s CHG12345\Post_Checks --pre CHG12345\Pre_Checks -F html --dest C:\reports
netfish post ... -r rules.yaml -e expected.yaml --report html,xlsx   # right after the POST
```

Files go to `<CHANGE>/Reports/report_<UTC timestamp>.<ext>` unless `--dest` is given. The
command exits with the activity's exit code (see [exit-codes.md](exit-codes.md)), so it
can gate a pipeline.

| Format | File | Notes |
|---|---|---|
| `json` | `.json` | the report model; every other format is rendered from it |
| `html` | `.html` | one self-contained file (version 2): dashboard, expandable activity tree, filters, search, side-by-side and unified diffs, light/dark mode. See [html-reports.md](html-reports.md) |
| `xlsx` | `.xlsx` | sheets Summary, Devices, Validation, Changes, Not compared. Needs `pip install "netfish[excel]"`. Text that Excel would read as a formula (`=`, `+`, `-`, `@`, tab, CR) is written with a leading apostrophe |
| `junit` | `.junit.xml` | one test suite per device; FAIL/CHANGE are failures, ERROR/PARTIAL/UNSUPPORTED are errors, SKIP is skipped |

What a report contains:

- overall status and exit code. A POST capture that is incomplete makes the report at least
  PARTIAL, and an unreachable device makes it ERROR, whatever the validation says;
- PRE and POST snapshot metadata (path, ID, time, status) and a per-device table;
- the validation results, when a validation of **that same POST snapshot** exists (the
  latest one in `<CHANGE>/Validations/`, or `--validation FILE`). A validation of an
  older POST is never attached;
- every PRE/POST difference (features, raw commands, running-config lines) and every item
  that could not be compared.

Secrets are masked in every format with the same rules as the log files (passwords,
`secret`/`key` lines, SNMP communities, tokens).

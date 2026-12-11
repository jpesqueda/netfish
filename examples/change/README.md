# PRE/POST change activity example

Offline, with the mock lab (no devices needed):

```powershell
netfish pre  -t examples\lab\testbed_mock.yaml       --change CHG12345 -c "show clock"
netfish post -t examples\lab\testbed_mock_after.yaml --change CHG12345 -c "show clock" --compare
netfish compare --change CHG12345
netfish reparse --snapshot CHG12345\Pre_Checks
```

Against real devices (the password is prompted, or read from `NETFISH_PASSWORD`):

```powershell
netfish pre  -hf examples\change\hosts.csv -u admin --change CHG12345 -cf examples\change\commands.txt
# ... change window ...
netfish post -hf examples\change\hosts.csv -u admin --change CHG12345 -cf examples\change\commands.txt --compare
```

With a profile and a configuration backup:

```powershell
netfish profiles list
netfish pre  -hf examples\change\hosts.csv -u admin --change CHG12345 --profile upgrade -b
netfish post -hf examples\change\hosts.csv -u admin --change CHG12345 --profile upgrade -b --compare
```

Profile commands are saved as evidence (and can be reparsed later); the structured
comparison comes from the profile's features and the configuration diff. Copy
`custom.yaml` (`netfish profiles show custom`) to write your own.

With validation rules and expected changes ([docs/validation.md](../../docs/validation.md)):

```powershell
netfish pre  -t examples\lab\testbed_mock.yaml       --change CHG12345 -f interface platform
netfish post -t examples\lab\testbed_mock_after.yaml --change CHG12345 -f interface platform `
    -r examples\change\rules.yaml -e examples\change\expected.yaml
netfish validate --change CHG12345 -r examples\change\rules.yaml   # without expectations: FAIL
```

Reports (HTML, Excel, JUnit, JSON; see [docs/reports.md](../../docs/reports.md)):

```powershell
netfish report --change CHG12345 -F html,xlsx,junit
```

Result:

```text
CHG12345/
├── Pre_Checks/      manifest.json + <device>/<feature>.json, commands/, raw/
├── Post_Checks/
├── Diffs/           compare_<UTC timestamp>.json / .txt
├── Validations/     validation_<UTC timestamp>.json / .txt
├── Reports/         report_<UTC timestamp>.html / .xlsx / .junit.xml / .json
└── Logs/            pre.log, post.log, comparison.log, validation.log (secrets redacted)
```

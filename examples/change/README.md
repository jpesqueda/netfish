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

Result:

```text
CHG12345/
├── Pre_Checks/      manifest.json + <device>/<feature>.json, commands/, raw/
├── Post_Checks/
├── Diffs/           compare_<UTC timestamp>.json / .txt
└── Logs/            pre.log, post.log, comparison.log (secrets redacted)
```

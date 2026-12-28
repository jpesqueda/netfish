# CLI examples (0.3.3)

```powershell
# 1. Discover. Only the given devices are contacted; their neighbors are drawn.
netfish topology discover -ho 10.0.0.1 -u admin -o HQ
netfish topology discover -hf hosts.csv -u admin -o HQ          # txt, csv or xlsx
netfish topology discover -t testbed.yaml -o HQ

# choose the neighbors to collect: menu, or options for scripts
netfish topology discover -ho 10.0.0.1 -u admin -o HQ --selective
netfish topology discover -ho 10.0.0.1 -u admin -o HQ --selective --select-category switch

# collect neighbors inside an authorized range only
netfish topology discover -ho 10.0.0.1 -u admin -o HQ --recursive --scope 10.0.0.0/16 `
    --deny "10.0.9.0/24,PROD-FW*" --no-ssh-category firewall --max-depth 2 --max-devices 100

# 2. Look
netfish topology show --workspace HQ
netfish topology edit --workspace HQ

# 3. Edit in bulk
netfish topology bulk hide --workspace HQ --category ip-phone,access-point --persistent
netfish topology bulk remove --workspace HQ --hostname "LAB-*" --reason "lab, not in scope"
netfish topology bulk exclude --workspace HQ --category server --formats vsdx,drawio
netfish topology bulk restore --workspace HQ --device SRV-01

# 4. Export
netfish topology export --workspace HQ -F vsdx,drawio,xlsx
netfish topology export --workspace HQ --scope selected --select CORE-01,CORE-02 -F svg
netfish topology export --workspace HQ --scope original -F json

# 5. Weeks later
netfish topology update --workspace HQ -hf hosts.csv -u admin
```

| Command | Purpose |
|---|---|
| `topology discover` | collect or read evidence, write the project |
| `topology edit` | write and open the editor ([topology-editor.md](topology-editor.md)) |
| `topology update` | merge new evidence, keep the edits ([topology-workspace.md](topology-workspace.md)) |
| `topology export` | diagrams and Excel of the edited topology |
| `topology views` / `bulk` | [bulk-management.md](bulk-management.md) |
| `topology credentials` | check [credential-profiles.md](credential-profiles.md) |
| `topology show` / `validate`, `diagram` | as in 0.3.2, plus filters and `--workspace` |

Exit codes: [exit-codes.md](exit-codes.md).

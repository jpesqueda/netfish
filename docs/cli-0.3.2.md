# CLI examples (0.3.2)

```bash
# Custom Commands Mode: only these commands, no profile, no change ID
netfish pre  -hf hosts.txt -cf commands.txt -u admin
netfish post --pre ./Pre_Checks -u admin                 # reuses hosts + commands
netfish compare --pre ./Pre_Checks --post ./Post_Checks --assurance-policy policy.yaml

# Profile plus extra commands, reports
netfish pre  -t tb.yaml --profile enterprise -cf extra.txt --change CHG1 -o out
netfish post -t tb.yaml --change CHG1 -o out --compare --report html,json,xlsx

# Parser tools (offline)
netfish parser list --os iosxe --backend genie_native
netfish parser find --os iosxe -c "show lacp neighbor"
netfish parser test --os iosxe -c "show ntp associations" --raw ntp.txt
netfish parser coverage --os iosxe -cf commands.txt            # before the window
netfish parser coverage --snapshot out/CHG1/Pre_Checks          # after collecting
netfish parser reparse --snapshot out/CHG1/Pre_Checks --parser-order user,native,ntc
netfish parser register ~/netfish-parsers [--trust-python]
netfish parser schemas
netfish parser matrix --os iosxe,nxos --profile enterprise --json matrix.json
netfish reparse -s out/CHG1/Pre_Checks --device SW1 -c "show lacp neighbor" --backend genie_native

# Per-command timeouts (YAML command file)
#   commands:
#     - show clock
#     - {command: show logging, timeout: 300}
netfish pre -t tb.yaml -cf commands.yaml --change CHG2

# Topology and diagrams (read-only)
netfish topology discover --snapshot out/CHG1/Pre_Checks -F json,html
netfish topology discover -hf seeds.txt -u admin --recursive --scope 10.0.0.0/16 --max-depth 2
netfish topology validate --snapshot out/CHG1/Post_Checks --only etherchannel --json ec.json
netfish topology validate -s POST --rules topology_rules.yaml -F html,xlsx
netfish topology show --topology out/CHG1/Topology/topology.json
netfish diagram --snapshot out/CHG1/Pre_Checks -F all --group-by site --dest diagrams
netfish diagram --topology topology.json -F vsdx,drawio --view physical --layout spine-leaf
netfish diagram --snapshot PRE -F html --redact            # shareable copy
```

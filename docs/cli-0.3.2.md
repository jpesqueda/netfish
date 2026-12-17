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
```

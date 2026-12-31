# Netfish 0.3.4 — configuration assurance and Arista EOS

The four workflows and existing PRE/POST labels remain unchanged.

## PRE/POST configuration assurance

Enable configuration backup in Create Snapshot, or use `--backup` (`-b`).
Compare both snapshots using Compare Snapshots. The comparison includes a
Configuration view and an Excel sheet with section-level PRE/POST evidence.
Added sections or statements are changes; removed/replaced statements and
order changes in order-sensitive sections are warnings. Missing or failed
captures are unverified, not a clean pass. Known credential values are masked
in reports; keep original snapshots protected as they may contain secrets.
The hierarchical comparison is not a full vendor-specific configuration
validator or automatic rollback engine.

## Arista EOS pilot

Use automatic platform detection. Create a command file, one command per line.
Start with a small authorized subset of leaf and spine devices.

```text
show version
show interfaces status
show interfaces description
show interfaces counters errors
show ip interface brief
show vlan
show lldp neighbors
show lldp neighbors detail
show port-channel summary
show mlag
show mlag interfaces
show mac address-table
show vrf
show ip arp
show ip route
show ip bgp summary
show ip ospf neighbor
show vxlan vni
show vxlan vtep
```

Some commands depend on EOS version and enabled features. Inspect parser
status and RAW evidence when a format is unsupported. For a Windows pilot:

```powershell
netfish snapshot -hf .\hosts_arista.txt -u admin -cf .\cmd_arista.txt -b --change CHG-EOS-PILOT --label PRE -w 5
netfish snapshot -hf .\hosts_arista.txt -u admin -cf .\cmd_arista.txt -b --change CHG-EOS-PILOT --label POST -w 5
netfish diagram --snapshot "PATH_TO_PRE_SNAPSHOT" -F html,vsdx,drawio,json --dest .\EOS_Topology --layout spine-leaf
```

Choose the actual snapshot directory containing manifest.json. LLDP is used
for physical connectivity; reciprocal observations strengthen verification.
There is no need to change production configurations or enable extra protocols
to try the collection. The EOS parser fixtures and modeled topology are
synthetic; production output variants need further validation.

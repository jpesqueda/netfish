# Excel export of a topology (0.3.3)

Needs `pip install "netfish[excel]"`.

```powershell
netfish topology export --workspace HQ -F xlsx
netfish diagram --snapshot PRE -F xlsx
```

Only sheets with data are written, as Excel tables with filters, frozen headers, status
colors and links from *Overview*:

Overview, Device Inventory, Device Categories, Device Families, Vendors, Interfaces,
Physical Links, Logical Links, Port Channels, VLANs, Trunks, STP, Routing Neighbors,
Redundancy, Access Status, Collection Status, Unverified Devices, Manual Devices, Manual
Links, Hidden Devices, Removed Devices, Export Exclusions, Change History, Evidence,
Findings.

*Device Inventory* and the link sheets have the devices of the export; *Hidden Devices*,
*Removed Devices* and *Export Exclusions* say what was left out and why. With `--redact`
those audit sheets are not written.

Text that Excel would run as a formula is written as text.

*Device Inventory*, `Discovery/Inventory.csv`, or your own workbook with `name`, `ip` and
`platform` columns can be the next host list: `netfish topology discover -hf devices.xlsx -u admin`.

The editor's own Excel export has fewer sheets (overview, inventory, categories, links and
the audit lists).

# Third-party notices

## genieparser (Cisco Systems) - Apache License 2.0

`src/netfish/genie_derived/` contains parsers derived from
[genieparser](https://github.com/CiscoTestAutomation/genieparser),
Copyright (c) 2021 Cisco Systems, Inc. and/or its affiliates, licensed under the
Apache License, Version 2.0. The full license text ships with the package as
`netfish/genie_derived/LICENSE-genieparser.txt`, together with
`netfish/genie_derived/NOTICE`.

Source revision: `909afaccc19c9bcfd02de49d6fafd2e831a9631f` (2026-12-04).

| netfish module | genieparser file | Classes |
|---|---|---|
| `genie_derived/iosxe/show_lacp.py` | `src/genie/libs/parser/iosxe/show_lag.py` | `ShowLacpInternal`, `ShowLacpNeighbor` |
| `genie_derived/iosxe/show_interfaces_link.py` | `src/genie/libs/parser/iosxe/show_interface.py` | `ShowInterfacesLink` |
| `genie_derived/iosxe/show_interfaces_counters.py` | `src/genie/libs/parser/iosxe/show_interface_counters.py` | `ShowInterfacesCountersPort` |
| `genie_derived/iosxe/show_ntp.py` | `src/genie/libs/parser/iosxe/show_ntp.py` | `ShowNtpAssociations` |
| `genie_derived/iosxe/show_switch_stack_ports.py` | `src/genie/libs/parser/iosxe/show_switch.py` | `ShowSwitchStackPortsSummary` |
| `genie_derived/iosxe/show_license.py` | `src/genie/libs/parser/iosxe/show_license.py` | `ShowLicenseSummary` |
| `genie_derived/iosxe/show_device_tracking.py` | `src/genie/libs/parser/iosxe/show_device_tracking.py` | `ShowDeviceTrackingPolicies` |

Each module states in its header that it was modified, and every class lists its
modifications in `modifications` (also shown by `netfish parser find`). The main
changes: the parser receives the RAW output (no pyATS, Genie, Unicon or device
access), interface names are normalized, and a few upstream bugs are fixed.

During development the derived parsers were run against genieparser's own golden
outputs for these classes at that revision (not shipped with netfish): the
`ShowLacpInternal`, `ShowLacpNeighbor`, `ShowInterfacesLink`, `ShowNtpAssociations`
(3 samples), `ShowSwitchStackPortsSummary` and `ShowDeviceTrackingPolicies` results
were identical; `ShowLicenseSummary` (4 samples) and `ShowInterfacesCountersPort`
differ only by the documented key changes (license key = name + tag; counters under
`interfaces` with full interface names).

## NTC Templates (optional)

`pip install netfish[ntc]` installs [ntc-templates](https://github.com/networktocode/ntc-templates)
(Apache License 2.0) as a separate package; netfish does not ship its templates.

## Genie / pyATS (optional)

`pip install netfish[genie]` installs `genie.libs.parser` from PyPI under its own
license; netfish never requires it.

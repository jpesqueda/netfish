# Interactive mode

```console
netfish                # on a terminal, with no arguments
netfish interactive
nf
```

A menu-driven front end for the same operations as the direct CLI. Every option builds
the same arguments as the equivalent command and runs it through the same code, so the
results, files and exit codes are identical. The direct commands (`netfish pre ...`)
are unchanged.

It runs in a conventional terminal: PowerShell, CMD or Linux. With
`pip install "netfish[interactive]"` it uses Rich for colours and tables; without Rich
it uses plain text. Textual is not used.

Without a terminal (pipelines, CI, redirected input), `netfish` with no arguments and
`netfish interactive` print an error and exit 2 instead of waiting for input.

## Main menu

```text
 [1] PRE Activity Snapshot        [7]  Generate Reports
 [2] POST Activity Snapshot       [8]  Parser Tools
 [3] Compare Snapshots            [9]  Manage Testbeds
 [4] Validate Network State       [10] Network Diagrams & Topology
 [5] Network Health Check         [11] Cross-Device Assurance
 [6] Golden Snapshots             [Q]  Quit
```

* Every operation returns to its menu; the program only ends with `Q` (or end of input).
* `B` goes back to the previous menu (`Q` in *Network Diagrams & Topology*, which stays
  open until then).
* `Ctrl+C` cancels the current operation and returns to the menu.
* Enter accepts the value in brackets; `-` clears an optional value.
* Menus are loops, not recursive calls.

## What each menu does

| Menu | Options | Runs |
|---|---|---|
| PRE | device source (host, host file, testbed, saved discovery testbed), credentials, platform (auto), profile (the available profiles are listed), command file, backup, change ID, output; execution plan with **[3] Preview Collection Plan** (dry run, nothing executed) and **[4] Detect Learn Models from Command File** (auto learn detection); Advanced Options (features, backend, workers, timeouts, retries, timestamp/overwrite, discovery cache, discovery before collecting, auto learn detection, command retries after a timeout); after the run, offers to **retry the failed devices** (authentication failures are not retried) | `netfish pre`, `netfish pre --dry-run`, `netfish features detect`, `netfish pre --retry-failed` |
| POST | finds the PRE snapshot; when this session has no memory of it (a new session), offers to reuse the settings **stored in the PRE manifest** (`--reuse-pre`; no password is stored, it is asked again); otherwise offers to reuse its settings (inventory, profile, command file, backup, workers, timeouts), asks for the password again, compare, rules, expected changes, convergence, reports; warns when the profile differs from PRE | `netfish post` |
| Compare | numbered list of snapshots found under a folder (path, date, devices, profile, collection status, change); PRE cannot be chosen again as POST; integrity, strict compatibility (overriding asks for a reason), HTML/Excel | `netfish compare`, `netfish report` |
| Validate | POST; PRE/POST; expected changes; against a golden | `netfish validate`, `netfish golden compare` |
| Health | live; existing snapshot; compare two snapshots (score per device before/after) | `netfish health` |
| Golden | create, list, compare, export, import, delete (confirmation before deleting or overwriting) | `netfish golden ...` |
| Reports | HTML, Excel, JSON, JUnit or all; PRE/POST, change, title, destination, validation file, redacted or sanitized | `netfish report` |
| Parser tools | [1] List Parsers, [2] Find Parser, [3] Test Parser, [4] Analyze Command Coverage, [5] Re-parse Snapshot, [6] Register Custom Parser, [7] Parser Compatibility Matrix, [8] More Parser Tools (list features, coverage audit, parse a RAW file, snapshot parser coverage, detect learn models, ...) | `netfish parser ...`, `netfish parse`, `netfish reparse`, `netfish features detect` |
| Network Diagrams & Topology | [1] Discover from Seed IP, [2] from Host List, [3] from Testbed (seed only, selective or recursive; credential profiles optional), [4] Generate from Existing Snapshots, [5] Open Interactive Topology Editor, [6] Update Existing Topology, [7] Export Diagram, [8] View Discovery Inventory, [9] Manage Credential Profiles (check a file) | `netfish topology discover \| edit \| update \| export \| show \| credentials`, `netfish diagram` |
| Cross-Device Assurance | [1] Validate All Links, [2] Validate Layer 2 Consistency, [3] Validate Layer 3 Adjacencies, [4] Validate EtherChannel / LACP, [5] Validate Network Redundancy, [6] Detect Single Points of Failure, [7] Generate Assurance Report | `netfish topology validate [--only AREA]` |
| Manage testbeds | discovery; view `Inventory.csv`; generate a testbed YAML from an inventory file **without connecting** (platforms left empty become `auto`); validate a testbed (no connection); test connectivity (discovery without capabilities, cache or RAW); discovery cache list/show/clear; export the discovery files; view a device's cached capabilities | `netfish discover`, `netfish inventory ...` |

## Session memory and passwords

During a session Netfish remembers the last inventory, username, profile, command file,
output folder, PRE and POST snapshots, workers and timeouts, rules and expected-changes
files, and the discovery folder. Nothing is written to disk.

Passwords are asked for each operation. After typing one you can choose to keep it in
memory until you quit; it is never written to disk, never shown, and erased when the
session ends. It is handed to the operation through the `NETFISH_PASSWORD` variable of
the Netfish process only for the duration of that operation, never on a command line.

## Progress

* Progress bars (0.3.1) are shared with the CLI: with `rich` installed
  (`netfish[interactive]`) discovery and collection show live bars (devices, commands,
  parsing, models); without it, plain progress lines. `--no-progress` turns them off.

## Not implemented yet

* A standalone HTML/Excel report for `netfish health` (health writes `health.json`; the
  activity reports include the health checks of the POST snapshot since 0.3.1).

# Netfish

**Network change assurance and test automation, 100 % native on Windows 10/11.** No WSL,
Docker or Cygwin, and no `fcntl`, `pty` or `termios`. Netfish is an original design,
inspired by pyATS/Genie, that does not copy their code and does not need them.

Netfish takes a PRE snapshot before a change and a POST snapshot after it. It compares
the two, validates the result against your rules and the changes you expected, and
writes reports for the change ticket. A capture failure is never reported as "no
changes".

| pyATS/Genie piece               | In netfish                                                         |
|---------------------------------|--------------------------------------------------------------------|
| `testbed.yaml` + `%ENV{}`       | `load_testbed()` with `%ENV{}`, `%KEYRING{}` and `%ASK{}`          |
| Unicon (connect/execute/config) | `Device.connect/execute/configure` over Netmiko, Scrapli, native SSH/Telnet or mock |
| `device.parse()`                | native Pydantic parsers, Genie's as an optional fallback          |
| `device.learn()` (Genie Ops)    | `device.learn("bgp" \| "ospf" \| "routing" \| ...)`                  |
| `genie diff`                    | `netfish pre` / `post` / `compare` / `validate` / `report`         |
| aetest + easypy                 | `netfish.runner` + `netfish run` (HTML, JUnit, JSON)               |
| pyATS pytest                    | `pytest --testbed tb.yaml` plugin                                  |

## Installation

```powershell
py -m pip install netfish                    # core (pydantic + PyYAML)
py -m pip install "netfish[netmiko,keyring]" # SSH via Netmiko, Windows Credential Manager
py -m pip install "netfish[ssh]"             # native backend (states, reload, HA) over SSH
py -m pip install "netfish[excel]"           # Excel reports
py -m pip install "netfish[interactive]"     # colours and tables in the interactive mode (Rich)
py -m pip install "netfish[ntc]"             # NTC Templates as an extra parser candidate
py -m pip install "netfish[all]"             # + scrapli, nornir, TTP/TextFSM, genie, excel
```

Python 3.10 or later. Upgrading: [docs/migration-0.3.3.md](docs/migration-0.3.3.md)
(from 0.3.2), [docs/migration-0.3.md](docs/migration-0.3.md) (from 0.2.x),
[docs/migration-0.2.md](docs/migration-0.2.md) (from 0.1.x).

## New in 0.3.3: Hybrid Network Discovery & Interactive Topology Editor

```powershell
netfish topology discover -ho 10.0.0.1 -u admin -o HQ     # collect, classify, draw
netfish topology edit --workspace HQ                       # edit in the browser, offline
netfish topology export --workspace HQ -F vsdx,drawio,xlsx
```

- **Discovery you control** ([docs/topology-discovery.md](docs/topology-discovery.md)): only
  the devices you give (default), the neighbors you choose, or an authorized range. A device
  that cannot be accessed stays in the diagram, with the reason.
- **Topology editor** ([docs/topology-editor.md](docs/topology-editor.md)): one HTML file;
  add manual devices and links, move, group, undo, save, and export to Visio, Draw.io, Excel
  and SVG. The collected evidence is never modified
  ([docs/topology-workspace.md](docs/topology-workspace.md)).
- **Bulk management** ([docs/bulk-management.md](docs/bulk-management.md)): hide or remove
  hundreds of phones or access points at once, by category, family, vendor, role...
- **Classification and states**
  ([docs/device-classification.md](docs/device-classification.md)), **credential profiles**
  ([docs/credential-profiles.md](docs/credential-profiles.md)), a richer **Excel** workbook
  ([docs/excel-export.md](docs/excel-export.md)).
- Examples: [docs/cli-0.3.3.md](docs/cli-0.3.3.md). Upgrade notes:
  [docs/migration-0.3.3.md](docs/migration-0.3.3.md). Tested with synthetic networks only;
  what is pending: [docs/test-report-0.3.3.md](docs/test-report-0.3.3.md).

## New in 0.3.2: Hybrid Parser Engine, Network Topology & Enterprise Assurance

- **Network topology and diagrams** ([docs/topology-discovery.md](docs/topology-discovery.md),
  [docs/network-diagrams.md](docs/network-diagrams.md)): from a snapshot, a topology JSON
  or a live read-only collection, with each link's certainty (confirmed, inferred,
  unverified, conflict) and detected roles. Export to an **interactive HTML** page
  (offline), **Microsoft Visio** `.vsdx` ([docs/visio-export.md](docs/visio-export.md)),
  **Draw.io** ([docs/drawio-export.md](docs/drawio-export.md)), JSON, GraphML, SVG and
  Excel, with no extra dependency (Excel needs `[excel]`).

  ```powershell
  netfish diagram --snapshot CHG1\Pre_Checks -F html,vsdx,drawio
  netfish topology discover -t testbed.yaml -F all
  ```
- **Cross-device assurance** ([docs/cross-device-assurance.md](docs/cross-device-assurance.md),
  [docs/redundancy-validation.md](docs/redundancy-validation.md)): both ends of every
  link (speed, duplex, MTU, VLANs, trunks, port-channels/LACP, subnets, routing and
  HSRP/VRRP adjacencies), redundancy and possible single points of failure:
  `netfish topology validate --snapshot CHG1\Post_Checks [--only l2]`.
- **Interactive mode**: new menus `[10] Network Diagrams & Topology` and
  `[11] Cross-Device Assurance`; Parser Tools with the compatibility matrix.
- **Per-command timeouts** applied during collection (`- {command: show logging, timeout: 300}`).
- Measured performance: [docs/benchmarks.md](docs/benchmarks.md). Visio/Draw.io visual
  checks and real-device tests are pending: [docs/real-device-testing.md](docs/real-device-testing.md).

- **Custom Commands Mode** ([docs/custom-commands.md](docs/custom-commands.md)):
  `netfish pre -hf hosts.txt -cf commands.txt -u admin` collects only your read-only
  commands, no profile or YAML needed; `netfish post --pre ./Pre_Checks -u admin` reuses
  the hosts and commands (passwords are never stored).
- **Hybrid parser engine** ([docs/parser-registry.md](docs/parser-registry.md)): user
  parsers, native, **Genie-derived native parsers** (adapted from genieparser under
  Apache-2.0, no pyATS/Genie install, see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)),
  plugins, NTC Templates, optional Genie, then RAW. Commands are never re-executed to
  try another parser.
- **Structured comparison** ([docs/snapshot-comparison.md](docs/snapshot-comparison.md)):
  per device, command, object and field, matched by stable keys, with dynamic-field
  policies (uptime, counters, error counters), RAW fallback (`UNVERIFIED`, never a fake
  PASS) and section-aware `show running-config` comparison with secrets masked.
- **Parser tools**: `netfish parser list|find|test|coverage|reparse|register`, user
  parsers in regex/TextFSM/trusted Python ([docs/parser-development.md](docs/parser-development.md)).
- **Reports**: per-command collapsible PRE/POST RAW, parsed data and differences with
  filters; coverage summary with its formula.
- What is parsed for the enterprise command list: [docs/supported-commands.md](docs/supported-commands.md);
  OS support: [docs/platform-matrix.md](docs/platform-matrix.md); upgrade notes:
  [docs/migration-0.3.2.md](docs/migration-0.3.2.md). Tested with synthetic outputs only.

## New in 0.3.1: Intelligent Collection & Enterprise Network Assurance

- **Enterprise profile** ([docs/enterprise-profile.md](docs/enterprise-profile.md)):
  `--profile enterprise` collects 58 read-only commands for Catalyst campus networks
  (identity, L1/L2/L3, neighbors, security, PoE, environment, backup), each classified
  Required / Optional / Capability dependent / High cost / Sensitive.
- **Intelligent collection** ([docs/architecture.md](docs/architecture.md)): command
  registry with equivalent spellings executed once per cycle, a collection plan stored
  in the snapshot (`--dry-run` prints it), RAW evidence with timestamps and checksums,
  per-command statuses (`UNSUPPORTED` is never a parse error), parser selection
  native -> plugin -> NTC -> Genie -> RAW, auto learn detection from command files.
- **Enterprise models**: 25 new learn models (interface detail/counters/status,
  switchport, trunk, optics, STP, EtherChannel, MAC table, CDP, LLDP, inventory, stack,
  environment, HSRP, VRRP, EIGRP, NTP, PoE, port security, 802.1X, DHCP snooping, DAI,
  device tracking) with schema version, evidence and completeness.
- **Network assurance** ([docs/semantic-comparison.md](docs/semantic-comparison.md)):
  identity verification (VERIFIED / PARTIALLY_VERIFIED / MISMATCH / UNVERIFIED, stack
  aware), semantic rules per feature (PASS / CHANGE / WARNING / FAIL / UNVERIFIED /
  NOT_APPLICABLE) and a counter delta engine that understands resets, reloads and
  rollovers. Never PASS without evidence.
- **Health**: power supplies, fans, temperature, stack, interface errors, optics, STP,
  EtherChannel, NTP and PoE budget, offline from a snapshot.
- **Operations**: Rich progress bars (optional), `--resume`, `--retry-failed`
  (authentication failures are not retried), `post --reuse-pre`, discovery confidence,
  `netfish parsers coverage`, `netfish features detect`; the same flows in the
  interactive menu.
- **Reports**: a *Network assurance* section with collapsible enterprise sections and
  filters by device, feature, result, severity and changed objects; new Excel sheets and
  JUnit suites.
- Upgrade notes: [docs/migration-0.3.1.md](docs/migration-0.3.1.md). Tested with
  synthetic outputs and mock devices only: see [docs/testing.md](docs/testing.md).

## New in 0.3.0

- **Discovery** ([docs/discovery.md](docs/discovery.md)): `netfish discover -hf hosts.txt -u admin`
  identifies each device (platform, model, family, version, serial, capabilities) with
  read-only commands and writes `Inventory.csv/json`, `Capabilities.json` and a
  `testbed.yaml` without passwords. `netfish pre` no longer needs `--platform`: devices
  are detected (cache, then Netmiko SSHDetect verified with the device's own output), and
  IOS-XE is never assumed.
- **Capabilities** ([docs/device-capabilities.md](docs/device-capabilities.md)): hardware,
  software and operational levels; profiles can skip commands for capabilities the
  device does not have (`requires`, `models`, `families`).
- **Health** ([docs/health-check.md](docs/health-check.md)): `netfish health` live or
  `--snapshot`, with a transparent score; missing data is never a pass.
- **Interactive mode** ([docs/interactive-mode.md](docs/interactive-mode.md)): run `netfish`
  (or `nf`) on a terminal for four focused workflows: Create Snapshot, Compare
  Snapshots, Network Diagrams & Topology and Parser Tools. Standalone captures
  use `netfish snapshot --label PRE|POST|GOLDEN|CUSTOM` with optional `--change CHG123`
  (stored as metadata and under `CHG123/snapshots/`); existing CLI commands
  remain available for automated scripts.
- **HTML report V3**: enterprise PRE/POST workspace with Overview, Devices, Command Matrix,
  Findings and Comparison; paginated tables, search and offline Excel export. RAW and
  parsed values remain evidence; normal IOS LACP packet increments and EtherChannel
  age ticks are not counted as changes. Error increments, resets and state changes
  remain visible. POST-only reports retain the legacy view.
- **Reliability**: validation coverage with reason codes, strict PRE/POST compatibility
  (`--force --force-reason`), manifest validation and optional HMAC signatures,
  finer CLI error classes, more secrets masked and `report --sanitize`
  ([docs/security.md](docs/security.md)).
- `netfish parsers audit|test`, `netfish support` (support level per platform,
  [docs/support-matrix.md](docs/support-matrix.md)). Planned work: [docs/roadmap.md](docs/roadmap.md).

## Change assurance in five commands

```powershell
netfish pre  -hf hosts.csv -u admin --change CHG12345 --profile upgrade -b   # password prompted
# ... change window ...
netfish post -hf hosts.csv -u admin --change CHG12345 --profile upgrade -b `
    -r rules.yaml -e expected.yaml --wait-convergence --report html,xlsx
netfish compare  --change CHG12345            # offline, any time later
netfish validate --change CHG12345 -r rules.yaml -e expected.yaml --strict
netfish report   --change CHG12345 -F html,junit
```

Everything for one change lands in one folder:

```text
CHG12345/
├── Pre_Checks/      manifest.json (checksums) + <device>/<feature>.json, commands/, raw/, backup/
├── Post_Checks/
├── Diffs/           compare_<UTC timestamp>.json / .txt
├── Validations/     validation_<UTC timestamp>.json / .txt
├── Convergence/     every POST attempt made while waiting for convergence
├── Reports/         report_<UTC timestamp>.html / .xlsx / .junit.xml / .json
└── Logs/            pre.log, post.log, comparison.log, validation.log (secrets masked)
```

- **No false positives.** Only items captured successfully on both sides are compared.
  When a device did not connect, or a command or parser failed, or an item is missing on
  one side, the item is listed as an issue. The result is then `PARTIAL` or `ERROR`,
  never `PASS`.
- **Exit codes** are 0 pass, 1 unexpected changes or validation failure, 2 invalid input,
  3 collection failure, 4 incomplete data and 5 internal error. See
  [docs/exit-codes.md](docs/exit-codes.md).
- **Inventories** can be TXT (`address`, or `name address [platform]`, one per line), CSV
  (`hostname,ip,platform`), or a testbed YAML with `-t`. Addresses, duplicates and
  platforms are checked before connecting.
- **Credentials** come from an interactive prompt, `NETFISH_PASSWORD` /
  `NETFISH_ENABLE_PASSWORD`, the testbed (`%KEYRING{}`), or `-p`, which prints a warning.
  They are never written to snapshots, logs or reports.
- **Read-only.** Snapshots only run `show`/`display`-style commands, and profiles contain
  no configuration or destructive commands.
- **Profiles**: 17 built-in activity profiles (`netfish profiles list`), for example
  `upgrade`, `reload`, `routing` or `datacenter`, or your own YAML.
- **Configuration backups** (`-b`): the running configuration is saved and compared line
  by line, ignoring volatile header lines.
- **Snapshot integrity.** Each snapshot has a UUID, a schema version and SHA-256
  checksums, and is written atomically. An existing snapshot is never overwritten
  without `--overwrite` (or `--timestamp`). Device names cannot escape the folder.
- **Offline reparse**: the raw output is always kept, so `netfish reparse` can re-run
  newer parsers on an old snapshot.
- **Validation** ([docs/validation.md](docs/validation.md)): YAML rules with 20 operators
  (no `eval`) and an expected-changes file. Declared changes are `EXPECTED`. Other
  differences are `CHANGE`, or `FAIL` on critical paths. Missing data is `PARTIAL`.
  `--wait-convergence` collects again until the validation passes.
- **Reports** ([docs/reports.md](docs/reports.md)): a self-contained HTML page (offline,
  one hashed inline script), Excel, JUnit XML and JSON, with secrets masked.
- **Golden snapshots** ([docs/golden.md](docs/golden.md)): named, verified baselines that
  you can compare against, export and import.

Try it without devices (mock lab):

```powershell
netfish pre  -t examples\lab\testbed_mock.yaml       --change CHG1 -f interface platform
netfish post -t examples\lab\testbed_mock_after.yaml --change CHG1 -f interface platform `
    -r examples\change\rules.yaml -e examples\change\expected.yaml --report html
```

More in [examples/change](examples/change/README.md).

## Features (`device.learn()`, `-f`)

| Feature    | IOS / IOS-XE | EOS | NX-OS | What it keeps                                       | Ignored when comparing |
|------------|:------------:|:---:|:-----:|-----------------------------------------------------|------------------------|
| `interface`| ✓            | ✓   | ✓     | state and IPv4 per interface                        |                        |
| `platform` | ✓            | ✓   | ✓     | model, version, serial                              | `uptime`               |
| `routing`  | ✓            | ✓   | ✓     | IPv4 routes per VRF: protocol, AD, metric, next hops |                       |
| `bgp`      | ✓            | ✓   | ✓     | router ID, local AS, neighbors (AS, state, prefixes) | `up_down`             |
| `ospf`     | ✓            | ✓   | ✓     | neighbors per VRF and interface (state, DR/BDR role) |                       |
| `vlan`     | ✓            | ✓   | ✓     | name, state and ports                               |                        |
| `arp`      | ✓            | ✓   | ✓     | IP → MAC (`aabb.ccdd.eeff`), interface, type        |                        |
| `acl`      | ✓            | ✓   | ✓     | ACLs, type and entries                              | `matches`              |
| `pool`     |              |     |       | F5 LTM pools                                        | counters               |

All of these parsers are native, so neither Genie nor pyATS is needed, on Windows
either. The IOS-XE parsers return the same keys as Genie, so a script written for Genie
works unchanged. Each feature uses the same model on every platform, so an IOS-XE
device can be compared with an EOS one. The evidence behind each parser is described in
[docs/support-matrix.md](docs/support-matrix.md).

```python
bgp = r1.learn("bgp")
bgp.info["vrf"]["default"]["neighbors"]["10.0.0.2"]
# {'remote_as': 65002, 'state': 'established', 'prefixes_received': 3, 'up_down': '01:45:10'}
```

To add a feature, subclass `netfish.ops.Feature` and register it with `@register_feature`
or the `netfish.features` entry point.

## Testbed

```yaml
testbed:
  name: production
  credentials:
    default:
      username: "%ENV{NET_USER}"
      password: "%KEYRING{winnet:admin}"      # Windows Credential Manager
devices:
  R1:
    os: iosxe
    type: router
    connections:
      cli: {protocol: ssh, ip: 10.0.0.1}      # backend: netmiko (default) | scrapli | native | mock
```

```powershell
$env:NET_USER = "admin"
py -m keyring set winnet admin                # stores the password encrypted (once)
```

Plain-text passwords are **rejected** unless you pass `allow_plaintext=True` (or
`--allow-plaintext`). Credentials are resolved when connecting, not when the YAML is
loaded, so `%ASK{}` only prompts for the devices you actually use. Full template:
[`examples/testbed_real.yaml`](examples/testbed_real.yaml).

## Devices

```python
from netfish import load_testbed

tb = load_testbed("testbed.yaml")
with tb["R1"] as r1:                             # connect() / disconnect()
    r1.execute("show clock")
    r1.parse("show ip interface brief")          # dict with Genie-compatible keys
    r1.learn("platform").info                    # {'os': 'IOS-XE', 'version': '17.3.4a', ...}
    r1.configure("""
        interface Loopback99
         description created by a script
    """)

tb.connect()                                     # all devices in parallel (threads)
tb.parallel(lambda d: d.parse("show version"))
```

Backends:

- **Netmiko** (Paramiko).
- **Scrapli** with the `paramiko` transport. Scrapli's `system` transport does not work on
  Windows and is rejected. Scrapli is pinned below 2026.3, because releases from 2026.10
  ship native binaries without Windows wheels.
- **native**: SSH or Telnet with the state machine described below.
- **mock**: answers with outputs recorded in `.txt` files, for tests and CI without a
  network.

## Stateful sessions: enable, dialogs, reload, console and HA

The **`native`** backend drives the CLI with its own state machine, in pure Python with
no `pty` or `termios`, so it is native on Windows. It:

- detects the prompt (`disable`, `enable`, `config`, `rommon`...);
- enters enable mode with `enable_password`;
- answers the device's questions;
- reloads the device and reconnects;
- talks to consoles behind a terminal server, over Telnet without `telnetlib`.

SSH uses Paramiko: `pip install "netfish[ssh]"`.

```yaml
devices:
  R1:
    os: iosxe
    credentials:
      default: {username: admin, password: "%KEYRING{lab:admin}", enable_password: "%ENV{EN}"}
    connections:
      cli:                         # direct SSH
        protocol: ssh
        ip: 10.0.0.1
        backend: native
        settings: {learn_hostname: true, connect_retries: 2, connect_retry_wait: 10}
      console:                     # console line on a terminal server
        protocol: telnet
        ip: ts1.lab
        port: 2003
        backend: native
        settings: {console: true, login_timeout: 90, reload_timeout: 1200}
      ha:                          # two RPs: active/standby
        backend: native
        settings: {console: true}
        a: {protocol: telnet, ip: ts1.lab, port: 2003}
        b: {protocol: telnet, ip: ts1.lab, port: 2004}
```

```python
from netfish.session import Dialog, Statement

r1 = tb["R1"]
r1.connect(via="console")
r1.state                                         # 'enable'
r1.disable(); r1.enable()                        # uses enable_password when asked
r1.execute("clear counters", reply={r"\[confirm\]": "y"})
r1.execute("copy run flash:bk.cfg", reply=Dialog([
    Statement(r"Destination filename \[.*\]\?", action=""),
]), timeout=120)
r1.reload(save_config=False)                     # answers "Save?"/"[confirm]" and waits for boot
r1.reconnect()

r1.connect(via="ha")
r1.roles                                         # {'a': 'active', 'b': 'standby'}
r1.switchover()                                  # {'a': 'standby', 'b': 'active'}
```

- **Dialogs**: `Statement(pattern, action=..., eol=, loop_continue=, reset_timer=, max_hits=)`.
  The action can be text containing `{password}` or `{enable_password}` (never logged), or
  a function. These are answered out of the box: `--More--` paging, login, "Press
  RETURN", the initial setup dialog, and the reload and switchover questions.
- **Errors**: `% Invalid input` and similar messages raise `CommandError`.
  `error_patterns=[]` turns this off.
- **Timeouts**: `SessionTimeoutError` includes the last output received, to help debug
  the pattern.
- **Platforms**: iosxe/ios, nxos, iosxr (automatic commit), eos, asa, junos, linux and a
  generic one. Add more with `register_platform(PlatformSpec(...))`.
- `reply=`, `enable()` and `reload()` also work with **Netmiko**: the session runs on
  Netmiko's channel, and `ConnectHandler` is called again after the reload.
- `connect(retries=, retry_wait=)` (or `connect_retries` in the testbed) works with any
  backend.

To try all of this without devices, the mock accepts `simulate`: a simulated device with a
prompt, enable and config modes, `[confirm]`, reload and an HA chassis. See
`examples/session_example.py`.

## learn + diff (low-level commands)

```powershell
netfish learn -t testbed.yaml -f interface bgp ospf routing -c "show running-config" -o before --change CHG12345
netfish learn -t testbed.yaml -f interface bgp ospf routing -c "show running-config" -o after  --change CHG12345
netfish diff before after --json changes.json
```

```
=== R1 / interface: 2 change(s)
  ~ Loopback0.enabled: True -> False
  ~ Loopback0.oper_status: 'up' -> 'down'
=== R1 / platform: no changes           (uptime is excluded by default)

Overall status: CHANGE (2 compared, 0 issue(s))
```

The same engine is available from Python: `take_snapshot()`, `Snapshot.save/load()` and
`compare()`.

## Test runner

```python
from netfish.runner import CommonSetup, CommonCleanup, Testcase, setup, test, cleanup, loop

class Connect(CommonSetup):
    @setup
    def connect(self, testbed):
        testbed.connect()

@loop(device=["R1", "R2"])
class InterfacesUp(Testcase):
    @test
    def enabled_are_up(self, testbed, device, steps):
        for name, i in testbed[device].learn("interface").info.items():
            with steps.start(name, continue_=True) as step:
                if i["enabled"] and i["line_protocol"] != "up":
                    step.failed("down")

class Disconnect(CommonCleanup):
    @cleanup
    def done(self, testbed):
        testbed.disconnect()
```

```powershell
netfish run tests.py -t testbed.yaml --html report.html --junit report.xml --json report.json
```

The possible results are PASSED, FAILED, ERRORED, SKIPPED and BLOCKED. If the setup fails,
the tests are blocked and the cleanup still runs. Each section keeps its logs in the
report. Also available:

- `--param key=value`, `--include` and `--exclude`;
- `@skip_if`, `self.passed()`, `self.failed()` and `self.skipped()`.

### With pytest

```powershell
pytest tests\ --testbed testbed.yaml --junitxml=report.xml
```

Fixtures: `testbed`, `connect("R1")`, and `nf_device` with `@pytest.mark.nf_devices("R1", "R2")`.

## Genie parsers on Windows (optional)

`genie.libs.parser` is pure Python and installs on Windows, but it **cannot be imported
on its own**. Every parser inherits from `genie.metaparser` (package `genie`) and uses
`pyats.*`, and those packages only publish wheels for Linux and macOS (checked with
26.10).

`pip install "netfish[genie]"` adds `netfish.genie_compat`, which installs minimal
stand-ins for those dependencies, written for netfish: a compatible schema engine,
`MetaParser` and `oper_fill_tabular`. When real pyATS is installed, it is used instead.
Netfish always prefers its native parsers, and uses Genie only for commands that have
no native parser.

```python
from netfish.genie_compat import genie_parse
genie_parse("iosxe", "show inventory", text)
r1.parse("show inventory")     # falls back to Genie automatically when there is no native parser
```

```powershell
netfish parse --os iosxe -c "show interfaces" -f output.txt --genie
```

With the stand-ins, about 1,390 parser modules import (iosxe, ios, nxos, iosxr, junos, asa,
bigip and linux). The few that fail need `netaddr` (included in the extra) or parts of the
Genie SDK that the compatibility mode does not provide.

## CLI

```
netfish                                   (interactive mode on a terminal; also: nf, netfish interactive)
netfish pre | post | compare | validate | report | golden | reparse
netfish discover | inventory list|show|clear-cache | health | support
netfish learn | diff | exec | parse | run
netfish profiles | features | parser list|find|test|coverage|reparse|register|schemas|matrix
netfish topology discover|validate|show | diagram
```

`netfish <command> --help` describes every option.

## Testing without devices

```powershell
netfish run examples\test_interfaces.py -t examples\lab\testbed_mock.yaml --html report.html
python examples\snapshot_diff_example.py
pytest examples\pytest_example --testbed examples\lab\testbed_mock.yaml
```

The example lab has `GigabitEthernet3` in up/down **on purpose**, so you can see a
failure in the report.

## Adding a parser

1. Create `src/netfish/parsers/<os>/<command>.py` with a subclass of `BaseParser` (regex)
   or `TemplateParser` (TTP or TextFSM), and declare `os`, `commands` and optionally
   `schema`.
2. Add `tests/fixtures/<os>/<command>/<case>/input.txt` and `expected.json`.

Without changing netfish, register your own regex/TextFSM parsers with
`netfish parser register DIR` ([docs/parser-development.md](docs/parser-development.md)).

## Releasing

Releases are automatic. `.github/workflows/publish.yml` runs on every push to `main` and
reads the version from `pyproject.toml`. If tag `v<version>` does not exist yet, it:

1. runs the tests on Windows and Linux;
2. uploads the package to PyPI with *Trusted Publishing* (no tokens);
3. creates the tag and a GitHub Release with the `CHANGELOG.md` notes and the
   wheel/sdist attached.

To release a new version:

1. Bump `version` in `pyproject.toml` and `__version__` in `src/netfish/__init__.py`.
   They must match, and the workflow checks this.
2. Add a `## [x.y.z] - date` section to `CHANGELOG.md`.
3. Merge to `main`.

If the version does not change, the workflow does nothing. It can also be started by
hand from *Actions → Release → Run workflow*.

One-time setup: on PyPI, *Publishing → trusted publisher* with owner `jpesqueda`, repo
`netfish`, workflow `publish.yml` and environment `pypi`.

## Development

```powershell
py -m venv .venv; .venv\Scripts\Activate.ps1
pip install -e ".[dev]"
pytest; ruff check src tests; mypy src
coverage run --source=netfish -m pytest; coverage report   # pytest --cov under-reports (plugin)
python -m build
```

Licensed under the Apache License 2.0. Netfish collects no telemetry.

### Configuration assurance and Arista EOS (0.3.4)

See the [configuration and EOS pilot guide](docs/configuration-assurance-0.3.4.md) for PRE/POST backups, section-level drift, and spine-leaf diagrams.

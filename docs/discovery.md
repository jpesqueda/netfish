# Device discovery

`netfish discover` finds out what each device is before any snapshot is taken: the
platform, the identity (hostname, model, hardware family, software version, serial
number) and the capabilities. Discovery only runs read-only `show` commands. It never
changes a device, never scans address ranges and never tries alternative credentials.

```console
netfish discover -ho 192.0.2.10,192.0.2.11 -u admin
netfish discover -hf devices.csv -o Discovery
netfish discover -t testbed.yaml --refresh
```

Outputs (in `-o`, default `Discovery/`):

| File | Content |
|---|---|
| `Inventory.csv` / `Inventory.json` | One row per device: hostname, ip, port, vendor, platform, model, family, version, serial, driver, method, status |
| `Capabilities.json` | Capability states with the evidence line for each one |
| `testbed.yaml` | A testbed for `pre`/`post`; the password is a reference (`%ENV{NETFISH_PASSWORD}`, `%KEYRING{netfish:USER}` or `%ASK{}` with `--secret-source`), never the password itself |
| `RAW/` | The identification outputs, with secrets redacted (`--no-raw` to skip) |
| `discovery.log` | What was tried for each device and why it was accepted or rejected |

Duplicate hostnames never overwrite each other: the second device becomes
`HOSTNAME_<address>`.

## How the platform is chosen

The first answer wins:

1. the platform written in the inventory or testbed for the device (`os:` / `platform`);
2. the global `--platform`;
3. the platform recorded in the PRE snapshot (for `post`);
4. a valid entry in the discovery cache;
5. automatic detection: Netmiko `SSHDetect` proposes a driver, then Netfish runs the
   platform's identification command (`show version`, `show sys version`, ...) and
   checks the output with its own fingerprints;
6. a safe fallback: a generic session and read-only identification commands;
7. `DETECTION_ERROR`.

IOS-XE is never assumed. A device whose platform cannot be identified is recorded as
`DETECTION_ERROR` in the snapshot (no commands are sent to it) and the run ends with
exit code 3.

A platform that came from the inventory or the cache is checked against the device's
own output. If the device says something else (for example the inventory says `nxos`
but `show version` says IOS-XE), the result is `DETECTION_ERROR` with both values in the
log, and the cache entry is removed. Netmiko's `cisco_ios` driver covers both IOS and
IOS-XE, so Netfish always decides between them from the output.

## `pre` and `post` without `--platform`

`netfish pre` no longer needs `--platform` or `os:` in the testbed. Devices without a
platform go through steps 4 to 7 above before the snapshot starts:

```console
netfish pre --change CHG1 -t testbed.yaml -p upgrade
    Detecting the platform of 3 device(s)...
    Platform detection: 2 identified, 1 failed
```

`post` reuses the platform of each device from the PRE snapshot. `--dry-run` does not
connect and prints `auto` for devices whose platform is not known yet.

## Discovery cache

Results are cached in `~/.netfish/discovery-cache.json` (or `$NETFISH_CACHE_DIR`), keyed
by address and port, for 7 days (`--ttl-days`). The cache holds the platform, driver,
identity and capabilities. It never holds usernames, passwords or command outputs.

* `--refresh` detects again and replaces the entry.
* `--no-cache` neither reads nor writes the cache.
* An entry is replaced when the device reports a different serial number or model,
  and the change is logged.
* `netfish inventory list|show|clear-cache` inspects or empties the cache. See
  [inventory.md](inventory.md).

## Platforms

| Platform | Vendor / OS | Netmiko driver | Identification command |
|---|---|---|---|
| `ios` | Cisco IOS | `cisco_ios` | `show version` |
| `iosxe` | Cisco IOS-XE | `cisco_xe` (or `cisco_ios`) | `show version` |
| `nxos` | Cisco NX-OS | `cisco_nxos` | `show version` |
| `iosxr` | Cisco IOS-XR | `cisco_xr` | `show version` |
| `asa` | Cisco ASA | `cisco_asa` | `show version` |
| `eos` | Arista EOS | `arista_eos` | `show version` |
| `junos` | Juniper Junos | `juniper_junos` | `show version` |
| `f5` | F5 BIG-IP (TMOS) | `f5_tmsh` / `f5_linux` | `show sys version` / `tmsh show sys version` |
| `fortios` | Fortinet FortiOS | `fortinet` | `get system status` |
| `panos` | Palo Alto PAN-OS | `paloalto_panos` | `show system info` |

Being able to *identify* a platform does not mean Netfish can *learn* or *validate* it.
See [support-matrix.md](support-matrix.md) for what is supported after discovery.

The discovery tests use synthetic outputs written in each OS's documented format
(`tests/fixtures/discovery/`) and a fake `SSHDetect`. They prove the selection,
verification and parsing logic; they are not captures from real devices. Detection
against real devices of each platform has not been tested by the project yet.

## SSH banner

`--ssh-banner` also reads the SSH server banner (`SSH-2.0-Cisco-1.25`). It is only a
vendor hint recorded in the result; many platforms run OpenSSH, so it never decides
the platform.

## Statuses

| Status | Meaning |
|---|---|
| `SUCCESS` | Detected and verified now |
| `PROVIDED` | Platform from the inventory, verified with the device output |
| `CACHED` | Platform from a valid cache entry |
| `UNVERIFIED` | Platform from the inventory or `--platform`; identification output not recognized |
| `DETECTION_ERROR` | Platform unknown, or the device contradicts the inventory/cache |
| `CONNECTION_ERROR`, `AUTHENTICATION_ERROR`, `TIMEOUT` | The session could not be opened |

## Python API

```python
from netfish.discovery import DiscoveryEngine, Credentials, Target

engine = DiscoveryEngine(Credentials("admin", password))
results = engine.run([Target("192.0.2.10", "192.0.2.10")], full=True)
for r in results:
    print(r.status.value, r.platform, r.identity.model if r.identity else None)
```

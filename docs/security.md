# Security

## Credentials

- Passwords come from the interactive prompt, `NETFISH_PASSWORD` /
  `NETFISH_ENABLE_PASSWORD`, `%ENV{}`, `%KEYRING{}` or `%ASK{}` in a testbed. `-p` works but
  warns: command-line values are visible in shell history and process lists.
- Credentials are never written to snapshots, manifests, discovery caches, generated
  testbeds, logs or reports. Generated testbeds reference `%ENV{NETFISH_PASSWORD}` (or
  `%KEYRING{}` / `%ASK{}`), never a value.
- The interactive mode keeps a password in memory only when you choose to reuse it for the
  session; it is dropped when the session ends and never printed or logged.
- Authentication errors are never retried, so accounts are not locked out.

## Evidence: original, redacted, sanitized

| Level | What | Where |
|---|---|---|
| Original | Raw device output, unmodified | Snapshots (`Pre_Checks/`, `Post_Checks/`). Protect them with file-system permissions. netfish never rewrites them; `reparse` writes a new snapshot. |
| Redacted | Known secrets masked | Log files and every report (default, `--redact`). |
| Sanitized | Redacted, plus hostnames, IPv4/IPv6/MAC addresses and serial numbers replaced by stable placeholders (`HOST-0001`, `IPV4-0001`, ...) | `netfish report ... --sanitize`, for sharing outside the organization. |

Netmasks and wildcard masks (`255.255.255.0`, `0.0.0.255`) are kept: they identify
nothing. The same value always gets the same placeholder within one report.

Redaction masks: passwords and enable secrets (types 0/5/7/8/9), local user hashes,
TACACS+ and RADIUS keys (server lines and server blocks), SNMP communities and SNMPv3
auth/priv keys, BGP neighbor passwords, OSPF/IS-IS/EIGRP/key-chain keys, IPsec/ISAKMP
pre-shared keys, `key=value` secrets, HTTP bearer tokens and PEM private keys.

**Limitations.** Redaction is pattern based. It covers common Cisco IOS / IOS-XE /
NX-OS / EOS / Junos syntax but cannot guarantee that every secret of every vendor is found
(free-text descriptions, banners, unusual syntax). Review sanitized output before you
share it.

## Snapshot integrity and authenticity

See [exit-codes.md](exit-codes.md#snapshot-integrity). SHA-256 checksums detect corruption,
not deliberate tampering; set `NETFISH_SNAPSHOT_KEY` to sign manifests with HMAC-SHA256
for audits, and use `--strict-integrity` when evidence must be complete and unaltered.

## Read-only collection

Snapshots and discovery only send read-only commands (`show`, `display`, `dir`, `ping`,
`traceroute`, `tmsh show/list`); other commands in command files are refused before
connecting. Discovery never changes the device configuration and never tries alternative
credentials.

## Reports

HTML reports are self-contained (no CDN, no remote loads), every device value is HTML
escaped, and the Content-Security-Policy only allows the report's own inline script by
its SHA-256 hash. Excel cells that a spreadsheet would read as a formula are written as
text. No telemetry is collected or sent.

## Topology, diagrams and cross-device assurance (0.3.2)

- Discovery, topology and assurance only run read-only collection (the same command
  guard as snapshots) and never change device configuration.
- Recursive discovery never connects to every neighbor automatically: only neighbors
  whose management address is inside an explicit `--scope` CIDR, bounded by
  `--max-depth` and `--max-devices`; phones, access points, servers and endpoints are
  never contacted.
- No credential, token or key is written to `topology.json`, diagrams, logs or reports;
  `source` records the snapshot path and profile only.
- Device text in diagrams is cleaned (control characters removed, length capped) and
  escaped: the HTML viewer embeds data as escaped JSON, renders it with `textContent`
  only and is locked by a hash-based Content-Security-Policy; Draw.io labels use
  `html=0`; VSDX and GraphML text is XML-escaped. The VSDX has no macros or external
  references.
- `--redact` produces shareable diagrams: IP addresses → `ip-N`, serials → `serial-N`,
  interface descriptions and management IPs removed, everywhere in the document
  (including link data and assurance findings).
- No proprietary vendor stencils are shipped.

## Topology editor, workspace and credential profiles (0.3.3)

- Default discovery contacts only the given devices. Neighbors need an explicit choice
  (`--selective`) or an authorized range (`--recursive --scope`). Exclusions win over
  everything, including an explicit choice.
- One credential per device: a profile's password is never tried on a device assigned to
  another profile, and no second credential is tried after a failure.
- Plain-text passwords in a profiles file are refused; error messages do not repeat them.
  No generated file contains a secret (tested by searching every file, also inside VSDX).
- The editor page works offline: `default-src 'none'`, its script allowed by hash, no
  `eval`, no `innerHTML`, no storage, no request. A hostile device name stays text in HTML,
  SVG, Draw.io, Visio, GraphML and Excel (tested).
- Workspace files are untrusted input: unknown fields, colors, icons, actions and positions
  are rejected; no path from the file is used; the evidence is tied by SHA-256. The checksum
  detects accidental or careless changes; it is not a signature.
- Export names cannot contain folders. CSV and Excel cells never start a formula.

## Plugins and custom parsers

Python parsers and plugins are never loaded from snapshots, reports or the current
directory. User parser directories must be registered explicitly
(`netfish parser register DIR`), and Python code in them only runs when the directory
was registered with `--trust-python`.

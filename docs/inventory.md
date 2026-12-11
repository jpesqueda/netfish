# Inventory and discovery cache

## Inventory sources

`pre`, `post` and `discover` accept devices from:

* `-ho/--host` addresses (repeat or comma-separated);
* `-hf/--host-file` TXT (one address per line) or CSV;
* `-t/--testbed` testbed YAML.

The platform column (`platform` in CSV, `os:` in a testbed) is optional. Leave it
empty, or write `auto`, to have Netfish detect it (see [discovery.md](discovery.md)).
A platform written in the inventory always wins, but it is checked against the
device's own output; a contradiction is a `DETECTION_ERROR`.

Accepted platform names and aliases include `ios`, `iosxe` (`ios-xe`, `cisco_xe`),
`nxos` (`nx-os`), `iosxr`, `asa`, `eos`, `junos`, `f5` (`bigip`), `fortios` (`fortinet`) and
`panos` (`pan-os`, `paloalto_panos`), plus the Netmiko driver names.

## Generated inventory

`netfish discover` writes `Inventory.csv`, `Inventory.json`, `Capabilities.json` and a
`testbed.yaml` that `pre`/`post` can use directly:

```console
netfish discover -hf devices.csv -u admin -o Discovery
netfish pre --change CHG1 -t Discovery/testbed.yaml -p upgrade
```

The generated testbed references the password (`%ENV{NETFISH_PASSWORD}` by default,
`--secret-source keyring|ask` for the others). It never contains the password.

## `netfish inventory`

```console
netfish inventory list                 # cached devices, platform, model, age
netfish inventory show 192.0.2.10      # one entry, including capabilities
netfish inventory clear-cache          # delete every entry
```

All three accept `--cache-file`. The cache lives in
`~/.netfish/discovery-cache.json` (or `$NETFISH_CACHE_DIR`), is written atomically,
expires entries after 7 days, and stores no usernames, passwords or command outputs.
A corrupt cache file is ignored and rebuilt.

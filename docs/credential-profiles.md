# Credential profiles (0.3.3)

Different credentials for different devices during a discovery, and devices that must
never be contacted.

```yaml
# profiles.yaml
credential_profiles:
  campus:
    username: "%ENV{NET_USER}"
    password: "%KEYRING{campus:admin}"      # Windows Credential Manager
  wan:
    username: wan-ro
    password: "%ASK{WAN password}"
    enable_password: "%KEYRING{wan:enable}"
  do_not_touch:
    connection_allowed: false

assignments:
  - {category: switch, profile: campus}
  - {scope: 10.20.0.0/16, profile: wan}
  - {hostname: "PROD-FW*", profile: do_not_touch}
```

```powershell
netfish topology credentials --credential-profiles profiles.yaml --workspace HQ   # check
netfish topology discover -ho 10.0.0.1 --credential-profiles profiles.yaml `
    --recursive --scope 10.0.0.0/16
```

The check shows which profile each device would use and whether its secrets are available;
it never prints them and never connects.

## Which profile is used

1. Any matching assignment with `connection_allowed: false` wins.
2. Otherwise the most specific one: `device`, `hostname` pattern, `scope` (longest prefix),
   `site`, `family`, `category`, `vendor`.
3. Between equals, the first in the file.
4. Otherwise the profile called `default`, else `-u` / `-p` if given, else the device is
   left as `NO_CREDENTIALS`.

One device gets one credential: netfish does not try the others after a failure.

## Secrets

Plain-text passwords are refused. Markers are resolved only when a device is about to be
contacted; values are never written to snapshots, topologies, workspaces, exports or logs.

A secret store can be added from Python. **No vault integration is included**:

```python
from netfish.topology.credentials import register_secret_provider

register_secret_provider("VAULT", lambda reference: my_vault_client.read(reference))
# password: "%VAULT{network/campus}"
```

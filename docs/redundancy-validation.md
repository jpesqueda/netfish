# Redundancy validation (0.3.2)

```bash
netfish topology validate --snapshot POST --only redundancy
netfish topology validate --snapshot POST --only risks
```

For every collected switch Netfish counts, from the topology:

* **physical redundancy**: uplinks that are up towards the upper tier (core,
  distribution, spine, routers…), counting port-channel members;
* **device redundancy**: distinct upstream devices reached by those uplinks;
* **port-channel redundancy**: active (bundled) members per port-channel.

| Result | When |
|---|---|
| `PASS` | the counts meet the rules (`min_uplinks`, `min_upstream_devices`, `min_active_members`; default 1) |
| `WARNING` | redundancy is degraded (e.g. one of two uplinks down, one upstream device left) |
| `FAIL` | the device lost every uplink, or a port-channel has no active member |
| `UNVERIFIED` | the device was not collected, or its interface state is unknown |

STP-blocking uplinks count as redundancy (they are standby paths), and are shown as
blocking, not as down.

**Redundancy groups** in the rules file name the interfaces that must stay up together:

```yaml
redundancy:
  groups:
    acc1-uplinks: {device: ACC-01, interfaces: [Te1/1/1, Te2/1/1], min_up: 2}
```

## Possible single points of failure

From the graph of collected devices: articulation points (a device whose loss splits the
network), bridges (a link whose loss splits it), isolated devices and single-homed
switches. They are reported as **possible** risks: the topology only knows what was
collected, so a "bridge" can be a link whose backup path was not discovered. By
default they are `INFO` and do not change the exit code (`risks: {status: WARNING}` to
change that).

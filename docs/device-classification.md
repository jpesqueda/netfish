# Device classification (0.3.3)

Every device gets a **category**, **family**, **vendor**, **model** and **platform**, with
a confidence, the source and the evidence of the decision. The network *role* (core,
distribution, access...) is separate: see [topology-discovery.md](topology-discovery.md#roles).

| Source | Confidence |
|---|---|
| set by you (workspace or classification file) | HIGH |
| the device's own model or OS (it was collected) | HIGH |
| CDP platform, LLDP system description, LLDP-MED | MEDIUM |
| CDP / LLDP capabilities only | LOW |
| nothing | `unknown`, NONE |

A hostname never classifies a device. It is listed as secondary evidence and only raises a
LOW decision that agrees with it to MEDIUM. "Station only" does not make a server.

Built-in categories: switch, router, firewall, access point, wireless LAN controller, IP
phone, load balancer, server, hypervisor, storage, camera, printer, workstation, IoT
device, security appliance, WAN appliance, SD-WAN edge, virtual appliance, cloud,
Internet, WAN, ISP, unknown.

## Your own rules

```yaml
# classification.yaml        netfish topology discover ... --classification classification.yaml
rules:                       # regular expressions, tried before the built-in ones
  - {pattern: "^ACME-SW", category: switch, vendor: ACME, family: ACME Edge}
  - {pattern: "BadgeReader", category: badge-reader}   # a new category
devices:                     # by name: wins over any evidence
  LOBBY-1: {category: badge-reader, vendor: ACME}
```

## Device states

They answer different questions and are never mixed:

| State | Values |
|---|---|
| Access | `ACCESSIBLE`, `NO_CREDENTIALS`, `AUTH_FAILED`, `CONNECTION_TIMEOUT`, `CONNECTION_REFUSED`, `CONNECTION_FAILED`, `NOT_ATTEMPTED`, `OUT_OF_SCOPE`, `EXCLUDED_BY_POLICY`, `NO_MANAGEMENT_IP`, `UNSUPPORTED_PLATFORM` |
| Collection | `COMPLETE`, `PARTIAL`, `FAILED`, `NOT_COLLECTED` |
| Identity | `VERIFIED`, `PARTIALLY_VERIFIED`, `UNVERIFIED`, `MISMATCH` |
| Validation | `PASS`, `CHANGE`, `WARNING`, `FAIL`, `EXPECTED`, `UNVERIFIED`, `NOT_APPLICABLE` |
| Operation | `UP` (it answered), `SEEN` (a neighbor hears it), `UNKNOWN` |

A failed login is not an outage: there is no "down" because SSH failed. `PASS` needs a
collected device and at least one passed check.

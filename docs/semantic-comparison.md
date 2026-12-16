# Semantic comparison and counter deltas (0.3.1)

`netfish compare` (and `post --compare`, `report`) keeps the 0.3.0 structural diff and
adds a **semantic** layer on top of it. The semantic result is additive:

* `Overall status` is the 0.3.0 status (PASS / CHANGE / ...), unchanged;
* `Assurance status` is the worst semantic result;
* the exit code can only become stricter: when the 0.3.0 result is PASS, a semantic
  `FAIL` gives exit 1 and `UNVERIFIED` gives exit 4 ([exit codes](exit-codes.md)).

## Results

| Result | Meaning | Report colour |
|---|---|---|
| PASS | evidence on both sides and nothing relevant changed | green |
| CHANGE | something changed that is not a problem by itself (description, new MAC) | yellow |
| WARNING | a change that deserves a look (CRC errors grew, STP root moved, optics dropped) | orange |
| FAIL | a change that breaks service (interface down, member left a bundle, PSU failed, infrastructure neighbor lost, identity mismatch, unexpected reload) | red |
| UNVERIFIED | not enough evidence to decide (model missing on one side, partial model, identity unverified) | gray |
| NOT_APPLICABLE | the feature does not exist on either side (for example BGP not configured) | gray |

**UNVERIFIED is never shown as PASS.** A partial model (some of its commands failed) is
UNVERIFIED even when the parts that were collected are identical.

## Rules

Per-feature rules live in `netfish.semantic.rules` (`RULES`): `platform` (reload
detection from uptime), `interface`, `interface_detail`, `interface_status`,
`switchport`, `trunk`, `transceiver`, `vlan`, `stp`, `etherchannel`, `mac_table`, `cdp`,
`lldp`, `inventory`, `stack`, `environment`, `hsrp`, `vrrp`, `bgp`, `ospf`, `eigrp`,
`ntp`, `poe`, `port_security`, `auth_sessions`, `dhcp_snooping`,
`dhcp_snooping_bindings`, `device_tracking`, `dai`. Features without a rule are compared
with the generic diff (`method: diff`): any change is CHANGE, never FAIL.

Examples: an up interface going down is FAIL; a CDP/LLDP neighbor that is a switch or
router disappearing is FAIL, an end device (phone, AP, station) is WARNING; an
EtherChannel member that stops being bundled is FAIL; a PSU or fan going to a bad state
is FAIL; the STP root bridge changing is WARNING; MAC table, authentication sessions,
DHCP snooping bindings and device-tracking entries dropping more than the policy
percentage is WARNING.

## Identity verification

Before comparing, the PRE and POST identity of each device is verified from the
evidence in the snapshots (discovery identity, `show version` including every stack
member, `show inventory`):

| State | Meaning | Semantic result |
|---|---|---|
| VERIFIED | serials / stack members match | PASS |
| PARTIALLY_VERIFIED | some anchors match, others are missing | PASS with findings |
| UNVERIFIED | not enough anchors (no serial on one side) | WARNING |
| MISMATCH | serial or stack membership changed | FAIL (blocking) |

A stack switchover (same members, different active) is VERIFIED with the finding
`active_member_changed`. A planned hardware replacement is accepted only through the
policy (`identity.allow.hardware_replaced: [device]`): it stays `MISMATCH` with
`accepted_by_policy: true` and is reported as CHANGE, never as VERIFIED.

## Counter delta engine

Counters from `show interfaces` (`interface_counters`) and
`show interfaces counters errors` are compared as deltas, with the real collection times
of each device (rate per second):

| Condition | Meaning |
|---|---|
| OK | POST >= PRE, compared against the thresholds |
| REBOOT | the device reloaded between PRE and POST (uptime): deltas are not meaningful |
| RESET | the counter decreased without a reload: counters were cleared |
| ROLLOVER? | decrease close to a 32/64-bit limit |
| MISSING | the counter exists on one side only |
| UNITS | the value changed unit/type |

A decrease is **never** an improvement. Without a threshold the delta is INFO (listed,
not judged). Default thresholds: every error/drop counter has `max_delta: 0` with
severity WARNING.

## Policy file

`--assurance-policy policy.yaml` (see
[examples/policies/assurance-policy.yaml](../examples/policies/assurance-policy.yaml)):

```yaml
identity:
  allow:
    hardware_replaced: [ACC-SW1]
reload_expected: false
semantic:
  ignore: ["cdp:*|SEP*"]
  thresholds: {mac_table_drop_pct: 30, optical_rx_drop_db: 3.0}
counters:
  thresholds:
    in_crc: {max_delta: 0, severity: WARNING}
    out_drops: {max_rate: 10, severity: WARNING}
  interfaces:
    "Te*": {in_crc: {max_delta: 0, severity: FAIL}}
  ignore_interfaces: ["Vlan*"]
```

Unknown keys, invalid severities and negative thresholds are rejected (`PolicyError`,
exit 2). Nothing in a policy can turn missing evidence into PASS.

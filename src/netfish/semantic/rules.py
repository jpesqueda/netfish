"""Per-feature semantic rules: PRE model + POST model -> findings.

Each rule receives the two models of one feature (as stored in the snapshot)
and returns :class:`Finding` objects for what changed, classified as CHANGE,
WARNING or FAIL. Objects that did not change produce nothing; the engine turns
"compared and nothing relevant changed" into PASS.

Dynamic values (timers, ages, counters, power readings) are ignored here: the
models exclude them from the plain diff and the counter delta engine judges
counters with thresholds. Values that matter even though they are dynamic
(uptime going backwards = reload) are evaluated explicitly.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from .policy import AssurancePolicy
from .status import SemanticStatus
from .uptime import uptime_seconds

PASS, CHANGE, WARNING, FAIL, UNVERIFIED = (SemanticStatus.PASS, SemanticStatus.CHANGE,
                                           SemanticStatus.WARNING, SemanticStatus.FAIL,
                                           SemanticStatus.UNVERIFIED)


@dataclass
class Finding:
    feature: str
    object: str
    status: SemanticStatus
    message: str
    attribute: str | None = None
    pre: Any = None
    post: Any = None
    rule: str = ""
    device: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"device": self.device, "feature": self.feature, "object": self.object,
                "attribute": self.attribute, "status": self.status.value,
                "message": self.message, "pre": self.pre, "post": self.post,
                "rule": self.rule}


@dataclass
class Context:
    """What a rule may need besides the two models."""

    policy: AssurancePolicy
    #: seconds between the PRE and POST collections of the device (None: unknown)
    elapsed: float | None = None


Rule = Callable[[str, Any, Any, Context], list[Finding]]
RULES: dict[str, Rule] = {}


def rule(*features: str) -> Callable[[Rule], Rule]:
    def deco(fn: Rule) -> Rule:
        for f in features:
            RULES[f] = fn
        return fn
    return deco


def _d(x: Any) -> dict[str, Any]:
    return dict(x) if isinstance(x, Mapping) else {}


def _low(x: Any) -> str:
    return str(x).strip().lower() if x is not None else ""


def _objects(feature: str, pre: Mapping[str, Any], post: Mapping[str, Any], *,
             removed: SemanticStatus, added: SemanticStatus = CHANGE, what: str = "object",
             rule_name: str = "") -> tuple[list[Finding], list[str]]:
    """Findings for objects that appeared / disappeared; returns the common keys."""
    out: list[Finding] = []
    for key in sorted(set(pre) - set(post), key=str):
        out.append(Finding(feature, str(key), removed, f"{what} {key} disappeared",
                           pre=pre[key], rule=rule_name or "removed"))
    for key in sorted(set(post) - set(pre), key=str):
        out.append(Finding(feature, str(key), added, f"new {what} {key}",
                           post=post[key], rule=rule_name or "added"))
    return out, sorted(set(pre) & set(post), key=str)


def _attr(feature: str, obj: str, a: Mapping[str, Any], b: Mapping[str, Any], attr: str,
          status: SemanticStatus, label: str | None = None) -> list[Finding]:
    if a.get(attr) == b.get(attr):
        return []
    return [Finding(feature, obj, status,
                    f"{obj}: {label or attr.replace('_', ' ')} {a.get(attr)} -> {b.get(attr)}",
                    attribute=attr, pre=a.get(attr), post=b.get(attr), rule=attr)]


def _drop(feature: str, obj: str, pre: Any, post: Any, pct: float, what: str
          ) -> list[Finding]:
    """WARNING when a population (MACs, sessions...) drops more than ``pct`` percent."""
    if not isinstance(pre, (int, float)) or not isinstance(post, (int, float)):
        return []
    if pre <= 0 or post >= pre:
        return []
    drop = 100.0 * (pre - post) / pre
    if drop > pct:
        return [Finding(feature, obj, WARNING,
                        f"{what} dropped {pre} -> {post} ({drop:.0f}% > {pct:g}%)",
                        attribute="total", pre=pre, post=post, rule="population_drop")]
    return [Finding(feature, obj, PASS,
                    f"{what} {pre} -> {post}: normal fluctuation (limit {pct:g}%)",
                    attribute="total", pre=pre, post=post, rule="population_fluctuation")]


# --------------------------------------------------------------------------- #
# Platform: reloads, software
# --------------------------------------------------------------------------- #
@rule("platform")
def _platform(feature: str, pre: Any, post: Any, ctx: Context) -> list[Finding]:
    a, b = _d(pre), _d(post)
    out = _attr(feature, "device", a, b, "version", CHANGE, "software version")
    out += _attr(feature, "device", a, b, "image", CHANGE, "system image")
    out += _attr(feature, "device", a, b, "hostname", WARNING)
    out += _attr(feature, "device", a, b, "model", FAIL, "hardware model")
    ua, ub = uptime_seconds(a.get("uptime")), uptime_seconds(b.get("uptime"))
    reloaded = reload_detected(ua, ub, ctx.elapsed)
    if reloaded:
        exp = ctx.policy.reload_expected
        status = CHANGE if exp else FAIL if exp is False else WARNING
        out.append(Finding(feature, "device", status,
                           f"device reloaded during the activity (uptime {a.get('uptime')} -> "
                           f"{b.get('uptime')})" + ("" if exp is not None else
                                                    "; declare reload_expected in the policy"),
                           attribute="uptime", pre=a.get("uptime"), post=b.get("uptime"),
                           rule="reload"))
    elif ua is not None and ub is None:
        out.append(Finding(feature, "device", UNVERIFIED, "POST uptime not available: a "
                           "reload cannot be ruled out", attribute="uptime", rule="reload"))
    return out


def reload_detected(pre_uptime: int | None, post_uptime: int | None,
                    elapsed: float | None) -> bool | None:
    """True when POST uptime proves a reload; None when it cannot be told."""
    if pre_uptime is None or post_uptime is None:
        return None
    if post_uptime < pre_uptime:
        return True
    if elapsed is not None and post_uptime + 120 < elapsed:
        return True  # uptime shorter than the time between both collections
    return False


# --------------------------------------------------------------------------- #
# Interfaces
# --------------------------------------------------------------------------- #
@rule("interface", "interface_detail")
def _interfaces(feature: str, pre: Any, post: Any, ctx: Context) -> list[Finding]:
    a, b = _d(pre), _d(post)
    out, common = _objects(feature, a, b, removed=FAIL, what="interface")
    for name in common:
        x, y = _d(a[name]), _d(b[name])
        if ctx.policy.ignored(feature, name):
            continue
        if x.get("oper_status") == "up" and y.get("oper_status") != "up":
            admin = y.get("enabled") is False and x.get("enabled") is not False
            out.append(Finding(feature, name, CHANGE if admin else FAIL,
                               f"interface {name} went DOWN" + (
                                   " (administratively shut down)" if admin else ""),
                               attribute="oper_status", pre="up", post=y.get("oper_status"),
                               rule="interface_down"))
        elif x.get("oper_status") != "up" and y.get("oper_status") == "up":
            out.append(Finding(feature, name, CHANGE, f"interface {name} came UP",
                               attribute="oper_status", pre=x.get("oper_status"), post="up",
                               rule="interface_up"))
        if x.get("line_protocol") == "up" and y.get("line_protocol") not in (None, "up") and \
                y.get("oper_status") == "up":
            out.append(Finding(feature, name, FAIL, f"interface {name}: line protocol "
                               f"{y.get('line_protocol')}", attribute="line_protocol",
                               pre="up", post=y.get("line_protocol"), rule="line_protocol"))
        for attr, st in (("speed", WARNING), ("duplex", WARNING), ("mtu", WARNING),
                         ("bandwidth_kbps", CHANGE), ("ipv4", WARNING),
                         ("description", CHANGE), ("media_type", CHANGE)):
            if attr in x or attr in y:
                out += _attr(feature, name, x, y, attr, st)
    return out


@rule("interface_status")
def _interface_status(feature: str, pre: Any, post: Any, ctx: Context) -> list[Finding]:
    a, b = _d(pre), _d(post)
    out, common = _objects(feature, a, b, removed=FAIL, what="interface")
    for name in common:
        x, y = _d(a[name]), _d(b[name])
        sa, sb = _low(x.get("status")), _low(y.get("status"))
        if sb == "err-disabled" and sa != "err-disabled":
            out.append(Finding(feature, name, FAIL, f"interface {name} is err-disabled",
                               attribute="status", pre=sa, post=sb, rule="err_disabled"))
        elif sa == "connected" and sb != "connected":
            out.append(Finding(feature, name, CHANGE if sb == "disabled" else FAIL,
                               f"interface {name}: {sa} -> {sb}", attribute="status",
                               pre=sa, post=sb, rule="status"))
        elif sa != sb:
            out.append(Finding(feature, name, CHANGE, f"interface {name}: {sa} -> {sb}",
                               attribute="status", pre=sa, post=sb, rule="status"))
        out += _attr(feature, name, x, y, "vlan", CHANGE, "VLAN")
    return out


@rule("switchport")
def _switchport(feature: str, pre: Any, post: Any, ctx: Context) -> list[Finding]:
    a, b = _d(pre), _d(post)
    out, common = _objects(feature, a, b, removed=WARNING, what="switchport")
    for name in common:
        x, y = _d(a[name]), _d(b[name])
        for attr, st in (("admin_mode", CHANGE), ("oper_mode", CHANGE), ("access_vlan", CHANGE),
                         ("voice_vlan", CHANGE), ("native_vlan", WARNING),
                         ("trunking_vlans", CHANGE), ("switchport", WARNING)):
            out += _attr(feature, name, x, y, attr, st)
    return out


def _vlan_set(text: Any) -> set[int] | None:
    from ..parsers._util import expand_vlans

    if text is None:
        return None
    try:
        return set(expand_vlans(str(text)))
    except Exception:
        return None


@rule("trunk")
def _trunk(feature: str, pre: Any, post: Any, ctx: Context) -> list[Finding]:
    a, b = _d(pre), _d(post)
    out, common = _objects(feature, a, b, removed=FAIL, what="trunk")
    for name in common:
        x, y = _d(a[name]), _d(b[name])
        if _low(x.get("status")) == "trunking" and _low(y.get("status")) != "trunking":
            out.append(Finding(feature, name, FAIL, f"trunk {name} is no longer trunking",
                               attribute="status", pre=x.get("status"), post=y.get("status"),
                               rule="trunk_down"))
        out += _attr(feature, name, x, y, "native_vlan", WARNING, "native VLAN")
        fa, fb = _vlan_set(x.get("vlans_forwarding")), _vlan_set(y.get("vlans_forwarding"))
        if fa is not None and fb is not None and fa - fb:
            lost = sorted(fa - fb)
            out.append(Finding(feature, name, WARNING,
                               f"trunk {name}: VLANs no longer forwarding {lost[:20]}",
                               attribute="vlans_forwarding", pre=x.get("vlans_forwarding"),
                               post=y.get("vlans_forwarding"), rule="vlans_forwarding"))
        out += _attr(feature, name, x, y, "vlans_allowed", CHANGE, "allowed VLANs")
    return out


@rule("transceiver")
def _transceiver(feature: str, pre: Any, post: Any, ctx: Context) -> list[Finding]:
    a, b = _d(pre), _d(post)
    out, common = _objects(feature, a, b, removed=WARNING, what="transceiver")
    limit = ctx.policy.thresholds["optical_rx_drop_db"]
    for name in common:
        x, y = _d(a[name]), _d(b[name])
        for metric in sorted(set(x) | set(y)):
            ma, mb = _d(x.get(metric)), _d(y.get(metric))
            flag_a, flag_b = ma.get("flag"), mb.get("flag")
            if flag_b and flag_b != flag_a:
                st = FAIL if "alarm" in str(flag_b) else WARNING
                out.append(Finding(feature, name, st,
                                   f"{name}: {metric} {mb.get('value')} crossed the module's "
                                   f"{str(flag_b).replace('_', ' ')} threshold",
                                   attribute=metric, pre=ma.get("value"), post=mb.get("value"),
                                   rule="optical_threshold"))
        ra, rb = _d(x.get("rx_power_dbm")).get("value"), _d(y.get("rx_power_dbm")).get("value")
        if isinstance(ra, (int, float)) and isinstance(rb, (int, float)) and ra - rb > limit:
            out.append(Finding(feature, name, WARNING,
                               f"{name}: Rx power dropped {ra} -> {rb} dBm "
                               f"(> {limit:g} dB)", attribute="rx_power_dbm", pre=ra, post=rb,
                               rule="optical_degradation"))
    return out


# --------------------------------------------------------------------------- #
# Layer 2
# --------------------------------------------------------------------------- #
@rule("vlan")
def _vlan(feature: str, pre: Any, post: Any, ctx: Context) -> list[Finding]:
    a, b = _d(pre), _d(post)
    out, common = _objects(feature, a, b, removed=FAIL, what="VLAN")
    for vid in common:
        x, y = _d(a[vid]), _d(b[vid])
        if _low(x.get("state")) == "active" and _low(y.get("state")) != "active":
            out.append(Finding(feature, str(vid), FAIL,
                               f"VLAN {vid}: state {x.get('state')} -> {y.get('state')}",
                               attribute="state", pre=x.get("state"), post=y.get("state"),
                               rule="vlan_state"))
        out += _attr(feature, str(vid), x, y, "name", CHANGE)
        ia, ib = set(x.get("interfaces") or ()), set(y.get("interfaces") or ())
        if ia != ib:
            out.append(Finding(feature, str(vid), CHANGE,
                               f"VLAN {vid}: ports removed {sorted(ia - ib) or '-'}, added "
                               f"{sorted(ib - ia) or '-'}", attribute="interfaces",
                               pre=sorted(ia), post=sorted(ib), rule="vlan_ports"))
    return out


@rule("stp")
def _stp(feature: str, pre: Any, post: Any, ctx: Context) -> list[Finding]:
    a, b = _d(pre), _d(post)
    out = _attr(feature, "global", a, b, "mode", WARNING, "STP mode")
    ra, rb = set(a.get("root_bridge_for") or ()), set(b.get("root_bridge_for") or ())
    if ra != rb:
        out.append(Finding(feature, "global", WARNING,
                           f"this switch is now root for {sorted(rb - ra) or '-'} and no longer "
                           f"for {sorted(ra - rb) or '-'}", attribute="root_bridge_for",
                           pre=sorted(ra), post=sorted(rb), rule="root_bridge"))
    va, vb = _d(a.get("vlans")), _d(b.get("vlans"))
    found, common = _objects(feature, va, vb, removed=WARNING, what="STP instance")
    out += found
    for v in common:
        x, y = _d(va[v]), _d(vb[v])
        if (x.get("root_mac"), x.get("root_priority")) != (y.get("root_mac"),
                                                           y.get("root_priority")):
            out.append(Finding(feature, v, WARNING,
                               f"{v}: root bridge changed {x.get('root_priority')} "
                               f"{x.get('root_mac')} -> {y.get('root_priority')} "
                               f"{y.get('root_mac')}", attribute="root_bridge",
                               pre=[x.get("root_priority"), x.get("root_mac")],
                               post=[y.get("root_priority"), y.get("root_mac")],
                               rule="root_bridge"))
        out += _attr(feature, v, x, y, "root_port", WARNING, "root port")
        out += _attr(feature, v, x, y, "root_cost", CHANGE, "root path cost")
        ba, bb = x.get("blocking"), y.get("blocking")
        if isinstance(ba, int) and isinstance(bb, int) and ba != bb:
            out.append(Finding(feature, v, CHANGE, f"{v}: blocking ports {ba} -> {bb}",
                               attribute="blocking", pre=ba, post=bb, rule="blocking"))
    return out


@rule("etherchannel")
def _etherchannel(feature: str, pre: Any, post: Any, ctx: Context) -> list[Finding]:
    a, b = _d(pre), _d(post)
    out, common = _objects(feature, a, b, removed=FAIL, what="port-channel")
    for po in common:
        x, y = _d(a[po]), _d(b[po])
        if _low(x.get("status")) == "up" and _low(y.get("status")) != "up":
            out.append(Finding(feature, po, FAIL, f"{po} went DOWN ({y.get('flags')})",
                               attribute="status", pre=x.get("status"), post=y.get("status"),
                               rule="portchannel_down"))
        out += _attr(feature, po, x, y, "protocol", WARNING)
        ma, mb = _d(x.get("members")), _d(y.get("members"))
        for m in sorted(set(ma) | set(mb)):
            inb_a = _d(ma.get(m)).get("bundled") is True
            inb_b = _d(mb.get(m)).get("bundled") is True
            if inb_a and not inb_b:
                why = "removed" if m not in mb else f"flags {_d(mb[m]).get('flags')}"
                out.append(Finding(feature, f"{po}/{m}", FAIL,
                                   f"{m} left the bundle {po} ({why})", attribute="bundled",
                                   pre=True, post=False if m in mb else None,
                                   rule="member_unbundled"))
            elif inb_b and not inb_a:
                out.append(Finding(feature, f"{po}/{m}", CHANGE, f"{m} joined the bundle {po}",
                                   attribute="bundled", pre=m in ma and False, post=True,
                                   rule="member_bundled"))
    return out


@rule("mac_table")
def _mac(feature: str, pre: Any, post: Any, ctx: Context) -> list[Finding]:
    a, b = _d(pre), _d(post)
    return _drop(feature, "total", a.get("total"), b.get("total"),
                 ctx.policy.thresholds["mac_table_drop_pct"], "MAC addresses")


# --------------------------------------------------------------------------- #
# Neighbors
# --------------------------------------------------------------------------- #
_INFRA = ("router", "switch", "bridge", "trans-bridge", "b", "r")


def _is_infra(entry: Mapping[str, Any]) -> bool:
    caps = entry.get("capabilities") or entry.get("system_capabilities") or ()
    if isinstance(caps, str):
        caps = caps.replace(",", " ").split()
    return any(_low(c) in _INFRA for c in caps)


@rule("cdp", "lldp")
def _neighbors(feature: str, pre: Any, post: Any, ctx: Context) -> list[Finding]:
    a, b = _d(pre), _d(post)
    out: list[Finding] = []
    for key in sorted(set(a) - set(b)):
        if ctx.policy.ignored(feature, key):
            continue
        infra = _is_infra(_d(a[key]))
        out.append(Finding(feature, key, FAIL if infra else WARNING,
                           f"{feature.upper()} neighbor {key} disappeared"
                           + (" (network device)" if infra else " (end device)"),
                           pre=a[key], rule="neighbor_lost"))
    for key in sorted(set(b) - set(a)):
        if not ctx.policy.ignored(feature, key):
            out.append(Finding(feature, key, CHANGE, f"new {feature.upper()} neighbor {key}",
                               post=b[key], rule="neighbor_new"))
    for key in sorted(set(a) & set(b)):
        x, y = _d(a[key]), _d(b[key])
        for attr in ("remote_interface", "port_id", "platform", "management_addresses",
                     "native_vlan", "duplex"):
            if attr in x or attr in y:
                out += _attr(feature, key, x, y, attr, WARNING if attr == "duplex" else CHANGE)
    return out


# --------------------------------------------------------------------------- #
# Hardware
# --------------------------------------------------------------------------- #
@rule("inventory")
def _inventory(feature: str, pre: Any, post: Any, ctx: Context) -> list[Finding]:
    a, b = _d(pre), _d(post)
    out, common = _objects(feature, a, b, removed=FAIL, what="hardware component")
    for name in common:
        x, y = _d(a[name]), _d(b[name])
        if x.get("serial") and y.get("serial") and x["serial"] != y["serial"]:
            out.append(Finding(feature, name, WARNING,
                               f"{name}: serial {x['serial']} -> {y['serial']} "
                               "(hardware replaced)", attribute="serial", pre=x["serial"],
                               post=y["serial"], rule="serial_changed"))
        out += _attr(feature, name, x, y, "pid", WARNING, "PID")
    return out


@rule("stack")
def _stack(feature: str, pre: Any, post: Any, ctx: Context) -> list[Finding]:
    a, b = _d(_d(pre).get("members")), _d(_d(post).get("members"))
    out, common = _objects(feature, a, b, removed=FAIL, what="stack member")
    for n in common:
        x, y = _d(a[n]), _d(b[n])
        if _low(x.get("state")) == "ready" and _low(y.get("state")) != "ready":
            out.append(Finding(feature, f"member {n}", FAIL,
                               f"stack member {n}: {x.get('state')} -> {y.get('state')}",
                               attribute="state", pre=x.get("state"), post=y.get("state"),
                               rule="member_state"))
        out += _attr(feature, f"member {n}", x, y, "role", WARNING, "role (switchover)")
        out += _attr(feature, f"member {n}", x, y, "mac", WARNING, "MAC (member replaced)")
    return out


@rule("environment")
def _environment(feature: str, pre: Any, post: Any, ctx: Context) -> list[Finding]:
    a, b = _d(pre), _d(post)
    out: list[Finding] = []
    for section in ("fans", "power_supplies", "temperature", "sensors"):
        sa, sb = _d(a.get(section)), _d(b.get(section))
        for name in sorted(set(sa) | set(sb)):
            x, y = _d(sa.get(name)), _d(sb.get(name))
            obj = f"{section}/{name}"
            if not y:
                out.append(Finding(feature, obj, WARNING, f"{name} not reported in POST",
                                   rule="env_missing"))
                continue
            if x.get("present") is True and y.get("present") is False:
                out.append(Finding(feature, obj, FAIL, f"{name} is no longer present",
                                   attribute="present", pre=True, post=False,
                                   rule="env_removed"))
            elif y.get("ok") is False and x.get("ok") is not False:
                out.append(Finding(feature, obj, FAIL, f"{name}: {x.get('state')} -> "
                                   f"{y.get('state')}", attribute="state", pre=x.get("state"),
                                   post=y.get("state"), rule="env_failed"))
            elif y.get("ok") is False:
                out.append(Finding(feature, obj, WARNING, f"{name} was already failing "
                                   f"before the activity ({y.get('state')})",
                                   attribute="state", pre=x.get("state"), post=y.get("state"),
                                   rule="env_preexisting"))
            elif x.get("ok") is False and y.get("ok") is True:
                out.append(Finding(feature, obj, CHANGE, f"{name} recovered "
                                   f"({x.get('state')} -> {y.get('state')})",
                                   attribute="state", pre=x.get("state"), post=y.get("state"),
                                   rule="env_recovered"))
            elif x and _low(x.get("state")) != _low(y.get("state")):
                out.append(Finding(feature, obj, CHANGE, f"{name}: {x.get('state')} -> "
                                   f"{y.get('state')}", attribute="state", pre=x.get("state"),
                                   post=y.get("state"), rule="env_state"))
    return out


# --------------------------------------------------------------------------- #
# Layer 3
# --------------------------------------------------------------------------- #
_GOOD_FHRP = {"active", "master"}


@rule("hsrp", "vrrp")
def _fhrp(feature: str, pre: Any, post: Any, ctx: Context) -> list[Finding]:
    a, b = _d(pre), _d(post)
    out, common = _objects(feature, a, b, removed=FAIL, what=f"{feature.upper()} group")
    for g in common:
        x, y = _d(a[g]), _d(b[g])
        sa, sb = _low(x.get("state")), _low(y.get("state"))
        if sa != sb:
            bad = sb not in ("active", "standby", "master", "backup")
            out.append(Finding(feature, g, FAIL if bad else WARNING,
                               f"{feature.upper()} {g}: {x.get('state')} -> {y.get('state')}",
                               attribute="state", pre=x.get("state"), post=y.get("state"),
                               rule="fhrp_state"))
        out += _attr(feature, g, x, y, "virtual_ip", WARNING, "virtual IP")
        out += _attr(feature, g, x, y, "priority", CHANGE)
    return out


def _nbr_table(model: Mapping[str, Any], path: str) -> dict[str, dict[str, Any]]:
    """Flatten nested neighbor models into ``"vrf/neighbor" -> entry``."""
    out: dict[str, dict[str, Any]] = {}
    if path == "bgp":
        for vrf, v in _d(model.get("vrf")).items():
            for ip, n in _d(_d(v).get("neighbors")).items():
                out[f"{vrf}/{ip}"] = _d(n)
    elif path == "eigrp":
        for asn, v in model.items():
            for ip, n in _d(_d(v).get("neighbors")).items():
                out[f"AS{asn}/{ip}"] = _d(n)
    elif path == "ospf":
        def walk(node: Any, prefix: str) -> None:
            if not isinstance(node, Mapping):
                return
            for k, v in node.items():
                if k == "neighbors" and isinstance(v, Mapping):
                    for rid, n in v.items():
                        out[f"{prefix}/{rid}".strip("/")] = _d(n)
                elif isinstance(v, Mapping):
                    walk(v, f"{prefix}/{k}" if k not in ("interfaces", "vrf", "areas")
                         else prefix)
        walk(model, "")
    return out


@rule("bgp", "ospf", "eigrp")
def _routing_neighbors(feature: str, pre: Any, post: Any, ctx: Context) -> list[Finding]:
    a, b = _nbr_table(_d(pre), feature), _nbr_table(_d(post), feature)
    out, common = _objects(feature, a, b, removed=FAIL, what=f"{feature.upper()} neighbor")
    good = {"bgp": "established", "ospf": "full"}.get(feature)
    for key in common:
        x, y = a[key], b[key]
        sa, sb = _low(x.get("state")), _low(y.get("state"))
        if good and sa.startswith(good) and not sb.startswith(good):
            out.append(Finding(feature, key, FAIL, f"{feature.upper()} neighbor {key} is no "
                               f"longer {good.upper()} ({y.get('state')})", attribute="state",
                               pre=x.get("state"), post=y.get("state"), rule="adjacency_down"))
        elif sa != sb and sa and sb:
            out.append(Finding(feature, key, CHANGE, f"{feature.upper()} neighbor {key}: "
                               f"{x.get('state')} -> {y.get('state')}", attribute="state",
                               pre=x.get("state"), post=y.get("state"), rule="state"))
        ua, ub = uptime_seconds(x.get("uptime")), uptime_seconds(y.get("uptime"))
        if ua is not None and ub is not None and ub < ua:
            out.append(Finding(feature, key, WARNING, f"{feature.upper()} neighbor {key} "
                               f"flapped during the activity (uptime {x.get('uptime')} -> "
                               f"{y.get('uptime')})", attribute="uptime", pre=x.get("uptime"),
                               post=y.get("uptime"), rule="adjacency_flap"))
        pa, pb = x.get("prefixes_received"), y.get("prefixes_received")
        if isinstance(pa, int) and isinstance(pb, int) and pb < pa:
            out.append(Finding(feature, key, WARNING, f"BGP neighbor {key}: prefixes "
                               f"received {pa} -> {pb}", attribute="prefixes_received",
                               pre=pa, post=pb, rule="prefixes"))
    return out


# --------------------------------------------------------------------------- #
# System
# --------------------------------------------------------------------------- #
@rule("ntp")
def _ntp(feature: str, pre: Any, post: Any, ctx: Context) -> list[Finding]:
    a, b = _d(pre), _d(post)
    out: list[Finding] = []
    if a.get("synchronized") is True and b.get("synchronized") is not True:
        out.append(Finding(feature, "clock", FAIL, "NTP is no longer synchronized",
                           attribute="synchronized", pre=True, post=b.get("synchronized"),
                           rule="ntp_unsync"))
    elif a.get("synchronized") is not True and b.get("synchronized") is True:
        out.append(Finding(feature, "clock", CHANGE, "NTP is now synchronized",
                           attribute="synchronized", pre=a.get("synchronized"), post=True,
                           rule="ntp_sync"))
    out += _attr(feature, "clock", a, b, "reference", CHANGE, "NTP reference")
    out += _attr(feature, "clock", a, b, "stratum", CHANGE)
    return out


# --------------------------------------------------------------------------- #
# PoE
# --------------------------------------------------------------------------- #
@rule("poe")
def _poe(feature: str, pre: Any, post: Any, ctx: Context) -> list[Finding]:
    a, b = _d(_d(pre).get("interfaces")), _d(_d(post).get("interfaces"))
    out: list[Finding] = []
    for name in sorted(set(a) & set(b)):
        x, y = _d(a[name]), _d(b[name])
        oa, ob = _low(x.get("oper")), _low(y.get("oper"))
        if oa == ob:
            continue
        if ob in ("faulty", "fault", "power-deny", "err-disable", "errdisable"):
            st = FAIL
        elif oa == "on":
            st = WARNING  # device unplugged or lost power
        else:
            st = CHANGE
        out.append(Finding(feature, name, st, f"PoE {name}: {x.get('oper')} -> {y.get('oper')}"
                           + (f" ({x.get('device')})" if oa == "on" else ""),
                           attribute="oper", pre=x.get("oper"), post=y.get("oper"),
                           rule="poe_oper"))
    ma, mb = _d(_d(pre).get("modules")), _d(_d(post).get("modules"))
    for mod in sorted(set(ma) | set(mb)):
        x, y = _d(ma.get(mod)), _d(mb.get(mod))
        av_a, av_b = x.get("available_w"), y.get("available_w")
        if isinstance(av_a, (int, float)) and isinstance(av_b, (int, float)) and av_b < av_a:
            out.append(Finding(feature, f"module {mod}", WARNING,
                               f"PoE budget of module {mod}: {av_a} W -> {av_b} W",
                               attribute="available_w", pre=av_a, post=av_b,
                               rule="poe_budget"))
        elif x and not y:
            out.append(Finding(feature, f"module {mod}", WARNING,
                               f"PoE module {mod} not reported in POST", rule="poe_module"))
    return out


# --------------------------------------------------------------------------- #
# Security
# --------------------------------------------------------------------------- #
@rule("port_security")
def _port_security(feature: str, pre: Any, post: Any, ctx: Context) -> list[Finding]:
    a, b = _d(_d(pre).get("interfaces")), _d(_d(post).get("interfaces"))
    out, common = _objects(feature, a, b, removed=WARNING, what="port-security interface")
    for name in common:
        x, y = _d(a[name]), _d(b[name])
        va, vb = x.get("violations"), y.get("violations")
        if isinstance(va, int) and isinstance(vb, int) and vb > va:
            out.append(Finding(feature, name, WARNING, f"{name}: security violations "
                               f"{va} -> {vb}", attribute="violations", pre=va, post=vb,
                               rule="violations"))
        out += _attr(feature, name, x, y, "action", CHANGE, "violation action")
        out += _attr(feature, name, x, y, "max_addresses", CHANGE, "maximum addresses")
    return out


@rule("auth_sessions")
def _auth(feature: str, pre: Any, post: Any, ctx: Context) -> list[Finding]:
    a, b = _d(_d(pre).get("summary")), _d(_d(post).get("summary"))
    out = _drop(feature, "authorized", a.get("authorized"), b.get("authorized"),
                ctx.policy.thresholds["auth_sessions_drop_pct"], "authorized sessions")
    ua, ub = a.get("unauthorized"), b.get("unauthorized")
    if isinstance(ua, int) and isinstance(ub, int) and ub > ua:
        out.append(Finding(feature, "unauthorized", WARNING, f"unauthorized sessions "
                           f"{ua} -> {ub}", attribute="unauthorized", pre=ua, post=ub,
                           rule="unauthorized"))
    ma, mb = set(_d(a.get("by_method"))), set(_d(b.get("by_method")))
    if ma - mb:
        out.append(Finding(feature, "methods", WARNING, f"no sessions authenticated with "
                           f"{sorted(ma - mb)} anymore", attribute="by_method",
                           pre=sorted(ma), post=sorted(mb), rule="auth_method"))
    return out


@rule("dhcp_snooping")
def _dhcp_snooping(feature: str, pre: Any, post: Any, ctx: Context) -> list[Finding]:
    a, b = _d(pre), _d(post)
    out: list[Finding] = []
    if a.get("enabled") is True and b.get("enabled") is not True:
        out.append(Finding(feature, "global", FAIL, "DHCP snooping was disabled",
                           attribute="enabled", pre=True, post=b.get("enabled"),
                           rule="snooping_disabled"))
    la = set(a.get("operational_vlans_list") or ())
    lb = set(b.get("operational_vlans_list") or ())
    if la - lb:
        out.append(Finding(feature, "global", FAIL, f"DHCP snooping no longer operational "
                           f"on VLANs {sorted(la - lb)}", attribute="operational_vlans",
                           pre=sorted(la), post=sorted(lb), rule="snooping_vlans"))
    out += _attr(feature, "global", a, b, "option82", CHANGE, "option 82")
    ia, ib = _d(a.get("interfaces")), _d(b.get("interfaces"))
    for name in sorted(set(ia) | set(ib)):
        ta, tb = _d(ia.get(name)).get("trusted"), _d(ib.get(name)).get("trusted")
        if ta != tb:
            out.append(Finding(feature, name, WARNING, f"{name}: DHCP snooping trust "
                               f"{ta} -> {tb}", attribute="trusted", pre=ta, post=tb,
                               rule="snooping_trust"))
    return out


@rule("dhcp_snooping_bindings")
def _bindings(feature: str, pre: Any, post: Any, ctx: Context) -> list[Finding]:
    return _drop(feature, "total", _d(pre).get("total"), _d(post).get("total"),
                 ctx.policy.thresholds["dhcp_bindings_drop_pct"], "DHCP snooping bindings")


@rule("device_tracking")
def _tracking(feature: str, pre: Any, post: Any, ctx: Context) -> list[Finding]:
    return _drop(feature, "total", _d(pre).get("total"), _d(post).get("total"),
                 ctx.policy.thresholds["device_tracking_drop_pct"], "device-tracking entries")


@rule("dai")
def _dai(feature: str, pre: Any, post: Any, ctx: Context) -> list[Finding]:
    a, b = _d(pre), _d(post)
    out, common = _objects(feature, a, b, removed=CHANGE, what="DAI interface")
    for name in common:
        out += _attr(feature, name, _d(a[name]), _d(b[name]), "trusted", WARNING, "DAI trust")
        out += _attr(feature, name, _d(a[name]), _d(b[name]), "rate_pps", CHANGE,
                     "DAI rate limit")
    return out


__all__ = ["RULES", "Context", "Finding", "reload_detected", "rule"]

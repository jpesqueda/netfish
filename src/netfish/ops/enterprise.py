"""Enterprise operational models (0.3.1) for Cisco IOS / IOS-XE (Catalyst focus).

Every model is a learn feature (``device.learn("stp")``, ``--features stp``,
profiles) built only from what the device printed. Each declares a versioned
schema (``schema_version``), the fields its objects can have (``fields``, used
to report supported / missing fields) and a report ``category``.

Dynamic values (timers, counters, ages, power draw, optical readings) are kept
in the model but excluded from the plain PRE/POST diff (``diff_exclude``); the
semantic comparison and the counter delta engine evaluate them with rules and
thresholds instead (:mod:`netfish.semantic`).

Platform coverage is deliberately narrow: models list only the platforms whose
output format has a native parser. Other platforms keep the commands as RAW
evidence and the model is reported as not supported, never as empty.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from .base import _FEATURES, Feature, register_feature

CISCO = ("iosxe", "ios")


def _on(*cmds: str, platforms: tuple[str, ...] = CISCO) -> dict[str, tuple[str, ...]]:
    return {p: cmds for p in platforms}


def _clean(d: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in d.items() if v is not None}


# --------------------------------------------------------------------------- #
# Interfaces
# --------------------------------------------------------------------------- #
@register_feature
class InterfaceDetail(Feature):
    """State and L1/L2 attributes of every interface (``show interfaces``)."""

    name = "interface_detail"
    category = "interfaces"
    commands = _on("show interfaces")
    fields = ("enabled", "oper_status", "line_protocol", "description", "mtu",
              "bandwidth_kbps", "duplex", "speed", "media_type", "mac_address", "ipv4",
              "encapsulation")

    def build(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for name, i in (parsed["show interfaces"].get("interfaces") or {}).items():
            out[name] = _clean({
                "enabled": i.get("admin_state") == "up",
                "oper_status": "up" if i.get("link_state") == "up" else "down",
                "line_protocol": i.get("line_protocol"),
                "line_protocol_reason": i.get("line_protocol_reason"),
                "description": i.get("description"), "mtu": i.get("mtu"),
                "bandwidth_kbps": i.get("bandwidth_kbps"), "duplex": i.get("duplex"),
                "speed": i.get("speed"), "media_type": i.get("media_type"),
                "mac_address": i.get("mac_address"), "ipv4": i.get("ipv4"),
                "encapsulation": i.get("encapsulation")})
        return out


@register_feature
class InterfaceCounters(Feature):
    """Cumulative counters per interface (``show interfaces``). Never diffed as text:
    the counter delta engine compares PRE and POST with elapsed time and thresholds."""

    name = "interface_counters"
    category = "interfaces"
    commands = _on("show interfaces")
    diff_exclude = ("*",)
    fields = ("in_pkts", "in_octets", "in_errors", "in_crc", "in_frame", "in_overrun",
              "in_ignored", "in_runts", "in_giants", "in_queue_drops", "out_pkts",
              "out_octets", "out_errors", "out_collisions", "interface_resets", "out_drops",
              "last_clearing")

    def build(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for name, i in (parsed["show interfaces"].get("interfaces") or {}).items():
            entry = dict(i.get("counters") or {})
            if i.get("last_clearing"):
                entry["last_clearing"] = i["last_clearing"]
            out[name] = entry
        return out


@register_feature
class InterfaceStatus(Feature):
    name = "interface_status"
    category = "interfaces"
    commands = _on("show interfaces status", platforms=(*CISCO, "eos"))
    fields = ("name", "status", "vlan", "duplex", "speed", "type")

    def build(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        return dict(parsed["show interfaces status"].get("interfaces") or {})


@register_feature
class Switchport(Feature):
    name = "switchport"
    category = "interfaces"
    commands = _on("show interfaces switchport")
    fields = ("switchport", "admin_mode", "oper_mode", "access_vlan", "native_vlan",
              "trunking_vlans", "voice_vlan", "oper_encapsulation")

    def build(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        keep = (*self.fields, "access_vlan_name", "native_vlan_name", "pruning_vlans",
                "negotiation", "admin_encapsulation")
        return {name: {k: v for k, v in i.items() if k in keep}
                for name, i in (parsed["show interfaces switchport"].get("interfaces")
                                or {}).items()}


@register_feature
class Trunk(Feature):
    name = "trunk"
    category = "interfaces"
    commands = _on("show interfaces trunk")
    fields = ("mode", "encapsulation", "status", "native_vlan", "vlans_allowed",
              "vlans_active", "vlans_forwarding")

    def build(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        return dict(parsed["show interfaces trunk"].get("interfaces") or {})


@register_feature
class Transceiver(Feature):
    """Optical values with the thresholds reported by each module."""

    name = "transceiver"
    category = "interfaces"
    commands = _on("show interfaces transceiver detail")
    diff_exclude = ("*",)
    fields = ("temperature_c", "voltage_v", "current_ma", "tx_power_dbm", "rx_power_dbm")

    def build(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        return dict(parsed["show interfaces transceiver detail"].get("interfaces") or {})


# --------------------------------------------------------------------------- #
# Layer 2
# --------------------------------------------------------------------------- #
@register_feature
class Stp(Feature):
    """Spanning tree: mode, root bridge per VLAN, root ports and port state counts."""

    name = "stp"
    category = "layer2"
    commands = _on("show spanning-tree summary", "show spanning-tree root")
    fields = ("mode", "root_bridge_for", "root_priority", "root_mac", "root_cost",
              "root_port", "is_root", "blocking", "forwarding")
    diff_exclude = ("*.listening", "*.learning")

    def build(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        summ = parsed.get("show spanning-tree summary") or {}
        root = (parsed.get("show spanning-tree root") or {}).get("vlans") or {}
        vlans: dict[str, Any] = {}
        for name in sorted(set(summ.get("vlans") or {}) | set(root)):
            entry: dict[str, Any] = {}
            entry.update((summ.get("vlans") or {}).get(name) or {})
            r = root.get(name) or {}
            entry.update({k: r[k] for k in ("root_priority", "root_mac", "root_cost",
                                            "root_port", "is_root") if k in r})
            vlans[name] = entry
        return _clean({"mode": summ.get("mode"),
                       "root_bridge_for": sorted(summ["root_bridge_for"])
                       if "root_bridge_for" in summ else None,
                       "settings": summ.get("settings") or None, "vlans": vlans})


@register_feature
class Etherchannel(Feature):
    name = "etherchannel"
    category = "layer2"
    commands = _on("show etherchannel summary")
    fields = ("group", "protocol", "layer", "status", "flags", "members", "bundled")

    def build(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        return dict(parsed["show etherchannel summary"].get("port_channels") or {})


@register_feature
class MacTable(Feature):
    """MAC address counts per VLAN. Counts fluctuate with clients: compared with
    thresholds by the semantic engine, never as a plain diff."""

    name = "mac_table"
    category = "layer2"
    commands = _on("show mac address-table count")
    diff_exclude = ("*",)
    fields = ("dynamic", "static", "total")

    def build(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        data = parsed["show mac address-table count"]
        return _clean({"vlans": data.get("vlans") or {}, "total": data.get("total"),
                       "dynamic": data.get("dynamic"), "static": data.get("static"),
                       "space_available": data.get("space_available")})


# --------------------------------------------------------------------------- #
# Neighbors
# --------------------------------------------------------------------------- #
@register_feature
class Cdp(Feature):
    name = "cdp"
    category = "neighbors"
    commands = _on("show cdp neighbors detail")
    diff_exclude = ("*.holdtime", "*.software_version", "total")
    fields = ("device_id", "local_interface", "remote_interface", "platform", "capabilities",
              "management_addresses", "entry_addresses", "native_vlan", "duplex")

    def build(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        return dict(parsed["show cdp neighbors detail"].get("neighbors") or {})


@register_feature
class Lldp(Feature):
    name = "lldp"
    category = "neighbors"
    commands = _on("show lldp neighbors detail", platforms=(*CISCO, "eos"))
    diff_exclude = ("*.time_remaining", "*.age", "*.system_description")
    fields = ("local_interface", "chassis_id", "port_id", "port_description", "system_name",
              "system_capabilities", "enabled_capabilities", "management_addresses",
              "vlan_id")

    def build(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        return dict(parsed["show lldp neighbors detail"].get("neighbors") or {})


# --------------------------------------------------------------------------- #
# Hardware and environment
# --------------------------------------------------------------------------- #
@register_feature
class Inventory(Feature):
    name = "inventory"
    category = "hardware"
    commands = _on("show inventory")
    fields = ("description", "pid", "vid", "serial")

    def build(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        return dict(parsed["show inventory"].get("items") or {})


@register_feature
class Stack(Feature):
    name = "stack"
    category = "hardware"
    commands = {"iosxe": ("show switch",)}
    fields = ("role", "mac", "priority", "hw_version", "state", "current")
    diff_exclude = ("*.current",)

    def build(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        data = parsed["show switch"]
        return _clean({"stack_mac": data.get("stack_mac"), "members": data.get("members") or {}})


@register_feature
class Environment(Feature):
    """Fans, power supplies, temperature and sensors with the device's own states."""

    name = "environment"
    category = "hardware"
    commands = _on("show environment all")
    diff_exclude = ("*.reading", "*.speed_rpm", "*.value_c")
    fields = ("fans", "power_supplies", "temperature", "sensors")

    def build(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        return dict(parsed["show environment all"])


# --------------------------------------------------------------------------- #
# Layer 3
# --------------------------------------------------------------------------- #
@register_feature
class Hsrp(Feature):
    name = "hsrp"
    category = "layer3"
    commands = _on("show standby brief")
    fields = ("interface", "group", "priority", "preempt", "state", "active", "standby",
              "virtual_ip")

    def build(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        return dict(parsed["show standby brief"].get("groups") or {})


@register_feature
class Vrrp(Feature):
    name = "vrrp"
    category = "layer3"
    commands = _on("show vrrp brief")
    fields = ("interface", "group", "priority", "state", "master", "virtual_ip")

    def build(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        return dict(parsed["show vrrp brief"].get("groups") or {})


@register_feature
class Eigrp(Feature):
    name = "eigrp"
    category = "layer3"
    commands = _on("show ip eigrp neighbors")
    diff_exclude = ("*.hold", "*.uptime", "*.srtt_ms", "*.rto_ms", "*.q_count", "*.seq")
    fields = ("interface", "hold", "uptime", "srtt_ms", "rto_ms", "q_count", "seq")

    def build(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        return dict(parsed["show ip eigrp neighbors"].get("as") or {})


# --------------------------------------------------------------------------- #
# System
# --------------------------------------------------------------------------- #
@register_feature
class Ntp(Feature):
    name = "ntp"
    category = "system"
    commands = _on("show ntp status", platforms=(*CISCO, "eos"))
    diff_exclude = ("offset_ms",)
    fields = ("synchronized", "stratum", "reference")

    def build(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        return dict(parsed["show ntp status"])


# --------------------------------------------------------------------------- #
# Power over Ethernet
# --------------------------------------------------------------------------- #
@register_feature
class Poe(Feature):
    name = "poe"
    category = "poe"
    commands = _on("show power inline")
    diff_exclude = ("*.power_w", "*.used_w", "*.remaining_w")
    fields = ("available_w", "used_w", "remaining_w", "admin", "oper", "power_w", "device",
              "class", "max_w")

    def build(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        data = parsed["show power inline"]
        return {"modules": data.get("modules") or {}, "interfaces": data.get("interfaces") or {}}


# --------------------------------------------------------------------------- #
# Security
# --------------------------------------------------------------------------- #
@register_feature
class PortSecurity(Feature):
    name = "port_security"
    category = "security"
    commands = _on("show port-security")
    diff_exclude = ("*.current_addresses", "total_addresses")
    fields = ("max_addresses", "current_addresses", "violations", "action")

    def build(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        data = parsed["show port-security"]
        return _clean({"interfaces": data.get("interfaces") or {},
                       "total_addresses": data.get("total_addresses"),
                       "max_addresses": data.get("max_addresses")})


def _summary(sessions: dict[str, Any]) -> dict[str, Any]:
    vals = list(sessions.values())
    return {"total": len(vals),
            "authorized": sum(1 for s in vals if s.get("authorized") is True),
            "unauthorized": sum(1 for s in vals if s.get("authorized") is False),
            "by_method": dict(Counter(str(s.get("method")) for s in vals)),
            "by_domain": dict(Counter(str(s.get("domain")) for s in vals))}


@register_feature
class AuthSessions(Feature):
    """802.1X / MAB sessions. Individual clients come and go: compared as totals
    with thresholds, never as a plain diff."""

    name = "auth_sessions"
    category = "security"
    commands = _on("show authentication sessions")
    diff_exclude = ("*",)
    fields = ("interface", "mac", "method", "domain", "status", "authorized")

    def build(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        sessions = dict(parsed["show authentication sessions"].get("sessions") or {})
        return {"sessions": sessions, "summary": _summary(sessions)}


@register_feature
class DhcpSnooping(Feature):
    name = "dhcp_snooping"
    category = "security"
    commands = _on("show ip dhcp snooping")
    fields = ("enabled", "configured_vlans", "operational_vlans", "option82", "interfaces",
              "trusted")

    def build(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        return dict(parsed["show ip dhcp snooping"])


@register_feature
class DhcpSnoopingBindings(Feature):
    """Binding counts (clients fluctuate): compared with thresholds."""

    name = "dhcp_snooping_bindings"
    category = "security"
    commands = _on("show ip dhcp snooping binding")
    diff_exclude = ("*",)
    fields = ("total", "by_vlan", "by_interface")

    def build(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        b = parsed["show ip dhcp snooping binding"]
        rows = list((b.get("bindings") or {}).values())
        return {"total": b.get("total", len(rows)),
                "by_vlan": dict(Counter(str(r.get("vlan")) for r in rows)),
                "by_interface": dict(Counter(str(r.get("interface")) for r in rows))}


@register_feature
class Dai(Feature):
    name = "dai"
    category = "security"
    commands = _on("show ip arp inspection interfaces")
    fields = ("trusted", "rate_pps", "burst_interval")

    def build(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        return dict(parsed["show ip arp inspection interfaces"].get("interfaces") or {})


@register_feature
class DeviceTracking(Feature):
    """IP device tracking binding table summarized (entries come and go)."""

    name = "device_tracking"
    category = "security"
    commands = {"iosxe": ("show device-tracking database",)}
    diff_exclude = ("*",)
    fields = ("total", "by_state", "by_source", "by_vlan")

    def build(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        d = parsed["show device-tracking database"]
        rows = list((d.get("entries") or {}).values())
        return _clean({"total": d.get("total", len(rows)), "dynamic": d.get("dynamic"),
                       "by_state": dict(Counter(str(r.get("state")) for r in rows)),
                       "by_source": dict(Counter(str(r.get("source")) for r in rows)),
                       "by_vlan": dict(Counter(str(r.get("vlan")) for r in rows))})


# --------------------------------------------------------------------------- #
# Metadata of the models that existed before 0.3.1
# --------------------------------------------------------------------------- #
_LEGACY = {
    "interface": ("interfaces", ("enabled", "oper_status", "line_protocol", "ipv4")),
    "platform": ("platform", ("os", "version", "model", "serial", "hostname", "uptime")),
    "routing": ("layer3", ()),
    "bgp": ("layer3", ("remote_as", "state", "prefixes_received")),
    "ospf": ("layer3", ("state", "role", "address")),
    "vlan": ("layer2", ("name", "state", "interfaces")),
    "arp": ("layer3", ()),
    "acl": ("security", ()),
    "pool": ("general", ()),
}
for _name, (_cat, _fields) in _LEGACY.items():
    _cls = _FEATURES.get(_name)
    if _cls is not None:
        _cls.category = _cat
        if _fields and not _cls.fields:
            _cls.fields = _fields

ENTERPRISE_FEATURES = ("interface_detail", "interface_counters", "interface_status",
                       "switchport", "trunk", "transceiver", "stp", "etherchannel",
                       "mac_table", "cdp", "lldp", "inventory", "stack", "environment",
                       "hsrp", "vrrp", "eigrp", "ntp", "poe", "port_security",
                       "auth_sessions", "dhcp_snooping", "dhcp_snooping_bindings", "dai",
                       "device_tracking")

"""Topology builder (0.3.2): nodes, physical and logical links from collected evidence.

The builder reads learn models that were already collected (a snapshot, or the
collection run by ``netfish diagram`` / ``netfish topology discover``). It never
connects to a device. The evidence of every node and link is recorded as
``"<device>:<model>"`` references.

Correlation rules (no link is invented):

* a physical link is ``CONFIRMED`` when CDP or LLDP on **both** devices report
  each other on the same pair of interfaces;
* ``INFERRED`` when one end reports it and the other (collected) end corroborates
  it without a discovery protocol (its interface description names the reporter);
* ``UNVERIFIED`` when only one end reports it (the other device was not collected,
  or did not report the neighbor);
* ``CONFLICT`` when the ends contradict each other (one interface paired with two
  different infrastructure neighbors).

MAC and ARP tables never create a link. Two devices are never merged only because
they share a hostname or an address: a neighbor name that matches a collected
device whose addresses contradict the neighbor's is kept as a separate,
unverified node, with a warning.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from ..normalize import interface_name, oper_state, speed_mbps
from .classify import OS_VENDOR as VENDORS
from .classify import Classification, Evidence, classify, match_rule
from .models import DeviceNode, LinkEnd, LinkStatus, NetworkTopology, TopologyLink, now_iso
from .states import AccessStatus, access_from_capture

if TYPE_CHECKING:
    from ..snapshot import Snapshot

#: learn models the builder uses (the topology collection plan asks for these)
TOPOLOGY_FEATURES = ("platform", "inventory", "stack", "interface", "interface_detail",
                     "interface_status", "interface_counters", "switchport", "trunk", "vlan",
                     "cdp", "lldp", "etherchannel", "stp", "ospf", "bgp", "eigrp", "hsrp",
                     "vrrp")


@dataclass
class DeviceInput:
    """Evidence of one inventory device."""

    name: str
    os: str | None = None
    identity: dict[str, Any] = field(default_factory=dict)
    features: dict[str, Any] = field(default_factory=dict)
    collected: bool = True
    error: str | None = None
    site: str | None = None
    #: 0.3.3: capture status of the connection (``CaptureStatus`` value), when known
    connect_status: str | None = None
    #: COMPLETE | PARTIAL | FAILED | NOT_COLLECTED, when known
    collection_status: str | None = None


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def iface(name: Any) -> str | None:
    if name in (None, ""):
        return None
    return str(interface_name(str(name).strip()))


def host_key(name: str | None) -> str | None:
    """Comparable hostname: domain and NX-OS serial suffix removed, lower case."""
    if not name:
        return None
    text = re.sub(r"\(.*\)$", "", str(name).strip())
    try:
        ipaddress.ip_address(text)
        return text
    except ValueError:
        pass
    return text.split(".")[0].lower() or None


def display_name(name: str) -> str:
    text = re.sub(r"\(.*\)$", "", str(name).strip())
    try:
        ipaddress.ip_address(text)
        return text
    except ValueError:
        return text.split(".")[0] or text


def _ip_only(value: Any) -> str | None:
    if not value:
        return None
    text = str(value).split("/")[0].strip()
    try:
        return str(ipaddress.ip_address(text))
    except ValueError:
        return None


def _int(value: Any) -> int | None:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def device_family(model: str | None) -> str | None:
    hit = match_rule(model)
    return hit[1] if hit else None


#: category -> ``device_type`` (the drawing / graph type kept from 0.3.2)
_TYPE_OF = {"ip-phone": "phone", "sd-wan-edge": "router", "wan-appliance": "router",
            "security-appliance": "firewall", "internet": "cloud", "wan": "cloud",
            "isp": "cloud"}
_ROUTER_CAPS = {"router", "r"}


def device_type_for(category: str, caps: Iterable[str] = (), routed: bool = False) -> str:
    if category == "switch":
        return "l3-switch" if routed or {str(c).lower() for c in caps} & _ROUTER_CAPS \
            else "switch"
    return _TYPE_OF.get(category, category or "unknown")


def classify_platform(platform: str | None, caps: Iterable[str] = (), os_name: str | None = None
                      ) -> str:
    """Device type from a model/platform string, neighbor capabilities and OS."""
    caps = list(caps)
    c = classify(Evidence(cdp_platform=platform, capabilities=caps, os=os_name))
    known = match_rule(platform)
    return device_type_for(c.category, () if known and known[0].category else caps)


_BUNDLE = {"P": "bundled", "s": "suspended", "H": "hot-standby", "D": "down",
           "I": "stand-alone", "w": "waiting", "r": "module-removed", "M": "min-links-down"}


def _vlan_list(text: Any) -> str | None:
    if text in (None, "", "none"):
        return None
    return ",".join(str(text).replace(" ", "").split(","))


# --------------------------------------------------------------------------- #
# Nodes
# --------------------------------------------------------------------------- #
def _interfaces(feats: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}

    def slot(name: Any) -> dict[str, Any]:
        return out.setdefault(iface(name) or str(name), {})

    for name, d in (feats.get("interface_status") or {}).items():
        s = slot(name)
        st = str(d.get("status") or "")
        s.update({k: v for k, v in {
            "oper_status": oper_state(st) if st else None,
            "admin_status": "down" if st == "disabled" else None,
            "status_text": st or None, "duplex": d.get("duplex"),
            "speed_mbps": speed_mbps(d.get("speed")) if d.get("speed") else None,
            "description": d.get("name") or None, "type": d.get("type")}.items()
            if v is not None})
        vlan = str(d.get("vlan") or "")
        if vlan == "trunk":
            s["mode"] = "trunk"
        elif vlan == "routed":
            s["mode"] = "routed"
        elif vlan.isdigit():
            s.setdefault("mode", "access")
            s["access_vlan"] = int(vlan)
    for name, d in (feats.get("interface_detail") or {}).items():
        s = slot(name)
        if d.get("enabled") is not None:
            s["admin_status"] = "up" if d.get("enabled") else "down"
        if d.get("oper_status"):
            s["oper_status"] = oper_state(d["oper_status"])
        for k in ("mtu", "description"):
            if d.get(k) is not None:
                s[k] = d[k]
        if d.get("duplex"):
            s.setdefault("duplex", str(d["duplex"]).replace("-duplex", ""))
        if d.get("speed") and "speed_mbps" not in s:
            s["speed_mbps"] = speed_mbps(str(d["speed"]).replace("Mbps", "M"))
        if d.get("bandwidth_kbps") and "speed_mbps" not in s:
            s["speed_mbps"] = int(d["bandwidth_kbps"]) / 1000
        if d.get("ipv4"):
            s["ipv4"] = d["ipv4"]
        if d.get("vrf"):
            s["vrf"] = d["vrf"]
    for name, d in (feats.get("interface") or {}).items():
        s = slot(name)
        if d.get("ipv4") and "ipv4" not in s:
            s["ipv4"] = d["ipv4"]
        if d.get("oper_status") and "oper_status" not in s:
            s["oper_status"] = oper_state(d["oper_status"])
        if d.get("enabled") is not None and "admin_status" not in s:
            s["admin_status"] = "up" if d["enabled"] else "down"
    for name, d in (feats.get("switchport") or {}).items():
        s = slot(name)
        mode = str(d.get("oper_mode") or d.get("admin_mode") or "")
        if "trunk" in mode:
            s["mode"] = "trunk"
        elif "access" in mode:
            s["mode"] = "access"
        for src, dst in (("access_vlan", "access_vlan"), ("native_vlan", "native_vlan")):
            if _int(d.get(src)) is not None and (s.get("mode") == "trunk" or
                                                 dst == "access_vlan"):
                s.setdefault(dst, _int(d.get(src)))
        if s.get("mode") == "trunk" and d.get("trunking_vlans"):
            s.setdefault("allowed_vlans", _vlan_list(d.get("trunking_vlans")))
    for name, d in (feats.get("trunk") or {}).items():
        s = slot(name)
        s["mode"] = "trunk"
        if _int(d.get("native_vlan")) is not None:
            s["native_vlan"] = _int(d["native_vlan"])
        if d.get("vlans_allowed"):
            s["allowed_vlans"] = _vlan_list(d["vlans_allowed"])
        if d.get("vlans_forwarding"):
            s["forwarding_vlans"] = _vlan_list(d["vlans_forwarding"])
    for po, d in (feats.get("etherchannel") or {}).items():
        s = slot(po)
        s["port_channel_members"] = sorted(iface(m) or m for m in (d.get("members") or {}))
        s["protocol"] = d.get("protocol")
        if d.get("status") and "oper_status" not in s:
            s["oper_status"] = oper_state(d["status"])
        for m, md in (d.get("members") or {}).items():
            ms = slot(m)
            ms["port_channel"] = iface(po)
            flags = str(md.get("flags") or "")
            ms["bundle_state"] = "bundled" if md.get("bundled") else next(
                (v for k, v in _BUNDLE.items() if k in flags), "not-bundled")
    stp = feats.get("stp") or {}
    for name, d in ((stp.get("interfaces") if isinstance(stp, Mapping) else None) or {}).items():
        # per-port STP state, when the parser provides it (e.g. "show spanning-tree")
        if isinstance(d, Mapping) and d.get("state"):
            slot(name)["stp_state"] = str(d["state"]).lower()
    for name, d in (feats.get("interface_counters") or {}).items():
        errs = [d.get(k) for k in ("in_errors", "in_crc", "out_errors") if
                isinstance(d.get(k), (int, float))]
        if errs:
            slot(name)["errors"] = int(sum(errs))
    return out


def _node_from_input(dev: DeviceInput) -> DeviceNode:
    f = dev.features
    plat = f.get("platform") or {}
    ident = dev.identity or {}
    hostname = plat.get("hostname") or ident.get("hostname") or dev.name
    model = plat.get("model") or ident.get("model")
    os_name = (dev.os or ident.get("platform") or "").lower() or None
    ifs = _interfaces(f) if dev.collected else {}
    addrs = []
    for a in [ident.get("management_ip"), *(v.get("ipv4") for v in ifs.values())]:
        ip = _ip_only(a)
        if ip and ip not in addrs:
            addrs.append(ip)
    stack = [{"member": str(k), **{kk: vv for kk, vv in (v or {}).items()
                                    if kk in ("role", "state", "priority", "hw_version", "mac")}}
             for k, v in sorted(((f.get("stack") or {}).get("members") or {}).items())]
    # A lone management SVI (or loopback) does not turn an access switch
    # into a routing switch. Use routed ports, or active routing evidence.
    routed = any(v.get("ipv4") and not str(k).lower().startswith(
                 ("loopback", "mgmt", "management", "vlan", "bdi", "bvi"))
                 and v.get("mode") not in ("access", "trunk")
                 # Gi0/0 is commonly used for management on virtual/physical switches.
                 and (k != "GigabitEthernet0/0" or v.get("mode") == "routed")
                 for k, v in ifs.items())
    cls = classify(Evidence(model=model, os=os_name, hostname=str(hostname)))
    dtype = device_type_for(cls.category, (),
                            routed or any(f.get(x) for x in ("ospf", "bgp", "eigrp")))
    if dev.collected:
        access = AccessStatus.ACCESSIBLE
    elif dev.connect_status is None and dev.error is None:
        access = AccessStatus.NOT_ATTEMPTED
    else:
        access = access_from_capture(dev.connect_status, dev.error)
    collection = dev.collection_status or ("COMPLETE" if dev.collected and plat else
                                           "PARTIAL" if dev.collected else "FAILED")
    vlans = sorted(v for v in (_int(k) for k in (f.get("vlan") or {})) if v is not None
                   and not 1002 <= v <= 1005)
    evidence = [f"{dev.name}:{k}" for k in sorted(f) if f.get(k) is not None]
    return DeviceNode(
        id=dev.name, hostname=str(hostname), management_ip=_ip_only(ident.get("management_ip")),
        vendor=VENDORS.get(os_name or "") or cls.vendor, os=os_name,
        os_version=plat.get("version") or ident.get("version"), model=model,
        serial=plat.get("serial") or ident.get("serial"), family=cls.family,
        device_type=dtype, site=dev.site,
        stack_members=stack,
        confidence="HIGH" if dev.collected and plat else "MEDIUM" if dev.collected else "LOW",
        identity_status="VERIFIED" if dev.collected and (plat.get("serial") or model)
        else "PARTIALLY_VERIFIED" if dev.collected and plat else "UNVERIFIED",
        reachability="COLLECTED" if dev.collected else "NOT_COLLECTED", in_inventory=True,
        addresses=addrs, aliases=sorted({str(hostname), dev.name} - {dev.name}),
        interfaces=ifs, vlans=vlans, evidence=evidence, category=cls.category,
        classification_confidence=cls.confidence, classification_source=cls.source,
        classification_evidence=cls.evidence, access_status=access.value,
        access_reason=dev.error, collection_status=collection,
        operational_status="UP" if dev.collected else "UNKNOWN", provenance="COLLECTED",
        discovery_depth=0)


# --------------------------------------------------------------------------- #
# Builder
# --------------------------------------------------------------------------- #
@dataclass
class _Obs:
    reporter: str
    local_if: str | None
    remote: str
    remote_if: str | None
    protocol: str
    advertised: dict[str, Any]


#: factory-default hostnames: two devices called "Switch" are not the same device
_GENERIC_HOSTS = {"switch", "router", "ap", "phone", "localhost", "firewall", "host"}
_CDP_SERIAL = re.compile(r"\(([A-Z0-9]{8,})\)\s*$")


def mac_key(value: Any) -> str | None:
    """12 hex digits of a MAC address (any notation, or inside ``SEP<mac>``)."""
    text = str(value or "").strip()
    m = re.fullmatch(r"SEP([0-9A-Fa-f]{12})", text.split(".")[0])
    digits = m.group(1) if m else re.sub(r"[.:-]", "", text)
    return digits.lower() if re.fullmatch(r"[0-9A-Fa-f]{12}", digits) else None


class TopologyBuilder:
    def __init__(self, devices: Iterable[DeviceInput]) -> None:
        self.inputs = {d.name: d for d in devices}
        self.topo = NetworkTopology(collected_at=now_iso())
        self._by_host: dict[str, str] = {}
        self._by_addr: dict[str, str] = {}
        self._by_mac: dict[str, str] = {}
        #: (hostname key, address or platform) -> node of a homonymous device
        self._homonyms: dict[tuple[str, str], str] = {}
        self._cls: dict[str, Evidence] = {}

    # -- nodes ------------------------------------------------------------- #
    def _index(self, node: DeviceNode) -> None:
        for name in (node.id, node.hostname, *node.aliases):
            key = host_key(name)
            if key and key not in self._by_host:
                self._by_host[key] = node.id
        for a in node.addresses:
            self._by_addr.setdefault(a, node.id)

    def _conflict(self, kind: str, devices: list[str], message: str, **details: Any) -> None:
        self.topo.warnings.append(message)
        self.topo.identity_conflicts.append({"kind": kind, "devices": devices,
                                             "message": message, **details})

    def _contradicts(self, node: DeviceNode, key: str, addrs: list[str],
                     platform: str | None) -> str | None:
        """Why the neighbor cannot be ``node`` although the hostname is the same."""
        disjoint = bool(addrs and node.addresses and not set(addrs) & set(node.addresses))
        if node.in_inventory and node.verified:
            return "the addresses differ" if disjoint else None
        known = self._cls.get(node.id)
        a, b = match_rule(platform), match_rule(known.cdp_platform if known else None)
        if a and b and a[0].category and b[0].category and (a[0].category, a[1]) != (
                b[0].category, b[1]):
            return "the platforms differ"
        return "a factory-default hostname at another address" \
            if disjoint and key in _GENERIC_HOSTS else None

    def _discovered(self, name: str, addrs: list[str], platform: str | None,
                    caps: list[str], reporter: str, protocol: str, version: str | None,
                    *, description: str | None = None, chassis: str | None = None) -> str:
        """Node of a neighbor: an existing one with matching evidence, or a new one."""
        key = host_key(name) or name
        mac = mac_key(chassis) or mac_key(display_name(name))
        node_id = self._by_host.get(key)
        if node_id is None and mac is not None:
            node_id = self._by_mac.get(mac)  # e.g. CDP "SEP<mac>" and LLDP chassis <mac>
        if node_id is not None:
            node = self.topo.nodes[node_id]
            tag = addrs[0] if addrs else platform or reporter
            other = self._homonyms.get((key, tag))
            why = None if other else self._contradicts(node, key, addrs, platform)
            if other is not None:
                node_id, node = other, self.topo.nodes[other]
            elif why:
                alt = f"{display_name(name)} ({tag})"
                self._conflict(
                    "hostname", [node_id, alt],
                    f"{reporter} ({protocol}) reports neighbor {name!r}"
                    + (f" with address(es) {', '.join(addrs)}" if addrs else "")
                    + (f", which device {node_id} does not have" if why == "the addresses differ"
                       else f" but {why} from {node_id}")
                    + f": kept as a separate unverified node {alt!r} (same hostname is not "
                      "proof of the same device)")
                nid = self._new_node(alt, addrs, platform, caps, reporter, protocol, version,
                                     description, chassis, hostname=display_name(name))
                self._homonyms[(key, tag)] = nid
                return nid
            if not node.verified:  # discovered, or in the inventory but not collected
                self._enrich(node, addrs, platform, caps, reporter, protocol, description,
                             chassis)
            elif chassis and not node.chassis_id:
                node.chassis_id = chassis
            return node_id
        owner = next((self._by_addr[a] for a in addrs if a in self._by_addr), None)
        if owner is not None and owner in self.inputs:
            self._conflict(
                "address", [owner, display_name(name)],
                f"{reporter} ({protocol}) reports neighbor {name!r} at {', '.join(addrs)}, an "
                f"address of {owner}, but with another hostname: not merged")
        nid = self._new_node(display_name(name), addrs, platform, caps, reporter, protocol,
                             version, description, chassis)
        if m := _CDP_SERIAL.search(str(name)):  # NX-OS: "LEAF1(FDO2134ABCD)"
            self.topo.nodes[nid].serial = m.group(1)
        self._by_host[key] = nid
        if mac:
            self._by_mac.setdefault(mac, nid)
        return nid

    def _new_node(self, nid: str, addrs: list[str], platform: str | None, caps: list[str],
                  reporter: str, protocol: str, version: str | None, description: str | None,
                  chassis: str | None, hostname: str | None = None) -> str:
        while nid in self.topo.nodes:
            nid += "'"
        node = DeviceNode(id=nid, hostname=hostname or nid.rstrip("'"),
                          management_ip=addrs[0] if addrs else None, os_version=version,
                          confidence="LOW", identity_status="UNVERIFIED",
                          reachability="DISCOVERED", operational_status="SEEN",
                          access_status=(AccessStatus.NOT_ATTEMPTED if addrs else
                                         AccessStatus.NO_MANAGEMENT_IP).value)
        self.topo.nodes[nid] = node
        self._enrich(node, addrs, platform, caps, reporter, protocol, description, chassis)
        return nid

    def _enrich(self, node: DeviceNode, addrs: list[str], platform: str | None,
                caps: list[str], reporter: str, protocol: str, description: str | None,
                chassis: str | None) -> None:
        """Add what one more neighbor report says about a device that was not collected."""
        for a in addrs:
            if a not in node.addresses:
                node.addresses.append(a)
            self._by_addr.setdefault(a, node.id)
        if addrs and not node.management_ip:
            node.management_ip = addrs[0]
            if node.access_status == AccessStatus.NO_MANAGEMENT_IP.value:
                node.access_status = AccessStatus.NOT_ATTEMPTED.value
        if protocol in ("cdp", "lldp"):
            node.operational_status = "SEEN"
        node.capabilities = sorted(set(node.capabilities) | set(caps))
        ref = f"{reporter}:{protocol}"
        if ref not in node.evidence:
            node.evidence.append(ref)
        node.chassis_id = node.chassis_id or chassis
        ev = self._cls.setdefault(node.id, Evidence(hostname=node.hostname, model=node.model,
                                                    os=node.os))
        ev.cdp_platform = ev.cdp_platform or platform
        ev.lldp_description = ev.lldp_description or description
        ev.capabilities = list(node.capabilities)
        self._classify(node, classify(ev))

    @staticmethod
    def _classify(node: DeviceNode, c: Classification) -> None:
        node.model = node.model or c.model
        node.family = c.family or node.family
        node.vendor = node.vendor or c.vendor
        node.category = c.category
        node.device_type = device_type_for(c.category, node.capabilities)
        node.classification_confidence = c.confidence
        node.classification_source = c.source
        node.classification_evidence = list(c.evidence)

    # -- observations ------------------------------------------------------ #
    def _observations(self) -> list[_Obs]:
        obs: list[_Obs] = []
        for name, dev in sorted(self.inputs.items()):
            if not dev.collected:
                continue
            for entry in (dev.features.get("cdp") or {}).values():
                rname = entry.get("device_id")
                if not rname:
                    continue
                addrs = [a for a in (_ip_only(x) for x in [
                    *(entry.get("management_addresses") or []),
                    *(entry.get("entry_addresses") or [])]) if a]
                remote = self._discovered(str(rname), list(dict.fromkeys(addrs)),
                                          entry.get("platform"),
                                          list(entry.get("capabilities") or []), name, "cdp",
                                          None)
                adv = {k: v for k, v in {"native_vlan": _int(entry.get("native_vlan")),
                                         "duplex": entry.get("duplex")}.items() if v}
                obs.append(_Obs(name, iface(entry.get("local_interface")), remote,
                                iface(entry.get("remote_interface")), "cdp", adv))
            for entry in (dev.features.get("lldp") or {}).values():
                rname = entry.get("system_name") or entry.get("chassis_id")
                if not rname:
                    continue
                addrs = [a for a in (_ip_only(x) for x in entry.get("management_addresses")
                                     or []) if a]
                caps = [str(c).lower() for c in (entry.get("enabled_capabilities")
                                                 or entry.get("system_capabilities") or [])]
                remote = self._discovered(str(rname), addrs, None, caps, name, "lldp", None,
                                          description=entry.get("system_description"),
                                          chassis=entry.get("chassis_id"))
                port = entry.get("port_id")
                if port and re.fullmatch(r"[0-9a-fA-F.:-]{12,17}", str(port)):
                    port = entry.get("port_description") or port  # MAC as port id
                obs.append(_Obs(name, iface(entry.get("local_interface")), remote, iface(port),
                                "lldp", {}))
        return obs

    # -- links ------------------------------------------------------------- #
    def _end(self, device: str, interface: str | None) -> LinkEnd:
        end = LinkEnd(device=device, interface=interface)
        node = self.topo.nodes.get(device)
        if node is None or interface is None:
            return end
        d = node.interfaces.get(interface) or {}
        for k in ("oper_status", "admin_status", "duplex", "mode", "access_vlan", "native_vlan",
                  "allowed_vlans", "port_channel", "bundle_state", "description", "errors",
                  "vrf", "stp_state"):
            if d.get(k) is not None:
                setattr(end, k, d[k])
        if d.get("speed_mbps") is not None and isinstance(d["speed_mbps"], (int, float)):
            end.speed_mbps = d["speed_mbps"]
        if d.get("mtu") is not None:
            end.mtu = _int(d["mtu"])
        if d.get("ipv4"):
            end.ipv4 = str(d["ipv4"])
        if end.duplex:
            end.duplex = str(end.duplex).replace("a-", "").lower()
        if end.port_channel:  # trunk settings usually live on the port-channel
            po = node.interfaces.get(end.port_channel) or {}
            for k in ("mode", "native_vlan", "allowed_vlans"):
                if getattr(end, k) is None and po.get(k) is not None:
                    setattr(end, k, po[k])
        return end

    @staticmethod
    def _link_id(prefix: str, a: tuple[str, str | None], b: tuple[str, str | None]) -> str:
        return f"{prefix}{a[0]}:{a[1] or '?'}--{b[0]}:{b[1] or '?'}"

    def _physical(self, obs: list[_Obs]) -> None:
        groups: dict[tuple[tuple[str, str | None], tuple[str, str | None]], list[_Obs]] = {}
        for o in obs:
            ends = sorted([(o.reporter, o.local_if), (o.remote, o.remote_if)],
                          key=lambda e: (e[0], e[1] or ""))
            groups.setdefault((ends[0], ends[1]), []).append(o)
        # an LLDP record without a remote port merges into the CDP record of the same port
        for key in [k for k in groups if k[0][1] is None or k[1][1] is None]:
            known = key[0] if key[0][1] is not None else key[1]
            other = key[1] if known is key[0] else key[0]
            match = [k for k in groups if k != key and known in k and
                     any(e[0] == other[0] and e[1] for e in k)]
            if len(match) == 1:
                groups[match[0]].extend(groups.pop(key))
        for (ea, eb), items in sorted(groups.items(), key=lambda kv: str(kv[0])):
            a, b = self._end(*ea), self._end(*eb)
            for o in items:
                remote_end = b if (o.remote, o.remote_if) == eb else a
                remote_end.advertised.update(o.advertised)
            reporters = sorted({o.reporter for o in items})
            link = TopologyLink(
                id=self._link_id("", ea, eb), a=a, b=b, layer="physical", kind="ethernet",
                protocols=sorted({o.protocol for o in items}), reported_by=reporters,
                evidence=sorted({f"{o.reporter}:{o.protocol}" for o in items}))
            if {ea[0], eb[0]} <= set(reporters) and ea[0] != eb[0]:
                link.status = LinkStatus.CONFIRMED
            else:
                reporter = reporters[0]
                other = eb if ea[0] == reporter else ea
                onode = self.topo.nodes.get(other[0])
                rnode = self.topo.nodes.get(reporter)
                desc = str(((onode.interfaces.get(other[1] or "") or {}).get("description"))
                           if onode else "") or ""
                hostnames = {host_key(reporter), host_key(rnode.hostname if rnode else None)}
                if onode is not None and onode.verified and other[1] and any(
                        h and h in desc.lower() for h in hostnames):
                    link.status = LinkStatus.INFERRED
                    link.notes.append(f"reported by {reporter} only; {other[0]} "
                                      f"{other[1]} description {desc!r} names {reporter}")
                    link.evidence.append(f"{other[0]}:interface description")
                else:
                    link.status = LinkStatus.UNVERIFIED
                    why = ("not collected" if onode is None or not onode.verified else
                           "collected, but it did not report this neighbor")
                    link.notes.append(f"reported by {reporter} only ({other[0]}: {why})")
            self.topo.links.append(link)
        self._conflicts()

    def _conflicts(self) -> None:
        by_end: dict[tuple[str, str], list[TopologyLink]] = {}
        for lk in self.topo.physical_links():
            for e in (lk.a, lk.b):
                if e.interface:
                    by_end.setdefault((e.device, e.interface), []).append(lk)
        infra = {"switch", "l3-switch", "router", "firewall", "load-balancer",
                 "wireless-controller"}
        for (dev, ifn), links in sorted(by_end.items()):
            if len(links) < 2:
                continue
            remotes = [lk.other(dev) for lk in links]
            nodes = [self.topo.nodes.get(r.device) if r else None for r in remotes]
            relevant = [lk for lk, n in zip(links, nodes, strict=True)
                        if n is not None and (n.in_inventory or n.device_type in infra)]
            if len(relevant) < 2:
                continue  # e.g. an IP phone and a PC behind it on an access port
            names = ", ".join(sorted(f"{r.device}:{r.interface or '?'}" for r in remotes if r))
            for lk in relevant:
                lk.status = LinkStatus.CONFLICT
                note = f"{dev} {ifn} is paired with several neighbors ({names})"
                if note not in lk.notes:
                    lk.notes.append(note)
            self.topo.warnings.append(f"conflicting neighbor evidence on {dev} {ifn}: {names}")

    def _port_channels(self) -> None:
        bundles: dict[tuple[tuple[str, str], tuple[str, str]], list[TopologyLink]] = {}
        for lk in self.topo.physical_links():
            if lk.a.port_channel and lk.b.port_channel:
                ends = sorted([(lk.a.device, lk.a.port_channel), (lk.b.device,
                                                                  lk.b.port_channel)])
                bundles.setdefault((ends[0], ends[1]), []).append(lk)
            elif (lk.a.port_channel or lk.b.port_channel) and lk.status in (
                    LinkStatus.CONFIRMED, LinkStatus.INFERRED) and all(
                    self.topo.nodes[e.device].verified for e in (lk.a, lk.b)):
                side = lk.a if lk.a.port_channel else lk.b
                lk.notes.append(f"{side.device} {side.interface} is a member of "
                                f"{side.port_channel}; the other end is not in a port-channel")
        by_local: dict[tuple[str, str], set[str]] = {}
        for (ea, eb) in bundles:
            by_local.setdefault(ea, set()).add(eb[0])
            by_local.setdefault(eb, set()).add(ea[0])
        order = [LinkStatus.CONFIRMED, LinkStatus.INFERRED, LinkStatus.UNVERIFIED,
                 LinkStatus.CONFLICT]
        for (ea, eb), members in sorted(bundles.items()):
            a, b = self._end(*ea), self._end(*eb)
            a.port_channel, b.port_channel = ea[1], eb[1]
            status = min((m.status for m in members), key=order.index)
            link = TopologyLink(
                id=self._link_id("po:", ea, eb), a=a, b=b, layer="logical",
                kind="port-channel", status=status,
                protocols=sorted({p for m in members for p in m.protocols}),
                reported_by=sorted({r for m in members for r in m.reported_by}),
                members=[m.id for m in members],
                evidence=sorted({f"{ea[0]}:etherchannel", f"{eb[0]}:etherchannel",
                                 *(e for m in members for e in m.evidence)}))
            for end in (ea, eb):
                node = self.topo.nodes[end[0]]
                conf = (node.interfaces.get(end[1]) or {}).get("port_channel_members") or []
                active = [m for m in conf if (node.interfaces.get(m) or {}).get(
                    "bundle_state") == "bundled"]
                link.attributes[f"{end[0]}:{end[1]}"] = {"members": len(conf),
                                                         "active": len(active),
                                                         "member_interfaces": conf}
                if len(by_local.get(end, set())) > 1:
                    peers = ", ".join(sorted(by_local[end]))
                    link.notes.append(f"{end[0]} {end[1]} members land on several devices "
                                      f"({peers}): multi-chassis port-channel (StackWise "
                                      "Virtual / vPC / MLAG on the other side)")
            self.topo.links.append(link)
            group = f"{ea[0]}:{ea[1]}"
            self.topo.redundancy_groups.setdefault(group, {"kind": "port-channel",
                                                           "members": []})
            self.topo.redundancy_groups[group]["members"].extend(m.id for m in members)

    # -- logical adjacencies ---------------------------------------------- #
    def _across(self, reporter: str, interface: str | None, address: str) -> str | None:
        """The neighbor at the other end of a point-to-point link (0.3.3).

        A routing peer in the /30, /31 or /127 of an interface whose only CDP/LLDP
        neighbor is X can only be X: no second node is created for its address.
        """
        if not interface:
            return None
        ip4 = (self.topo.nodes[reporter].interfaces.get(interface) or {}).get("ipv4")
        try:
            net = ipaddress.ip_interface(str(ip4)).network
            if net.num_addresses > 4 or ipaddress.ip_address(address) not in net:
                return None
        except ValueError:
            return None
        near = {o.device for lk in self.topo.physical_links()
                if (e := lk.end_of(reporter)) is not None and e.interface == interface
                and (o := lk.other(reporter)) is not None}
        return next(iter(near)) if len(near) == 1 else None

    def _peer(self, address: Any, reporter: str, kind: str, interface: str | None = None
              ) -> str | None:
        ip = _ip_only(address)
        if ip is None:
            return None
        owner = self._by_addr.get(ip)
        if owner is not None and owner != reporter:
            return owner
        if owner == reporter:
            return None
        across = self._across(reporter, interface, ip)
        if across is not None:
            node = self.topo.nodes[across]
            if ip not in node.addresses:
                node.addresses.append(ip)
            self._by_addr[ip] = across
            return across
        return self._discovered(ip, [ip], None, [], reporter, kind, None)

    def _logical(self) -> None:
        adj: dict[tuple[str, str, str, str], dict[str, Any]] = {}

        def add(kind: str, dev: str, peer: str | None, scope: str, info: dict[str, Any]) -> None:
            if peer is None:
                return
            lo, hi = sorted((dev, peer))
            key = (kind, scope, lo, hi)
            entry = adj.setdefault(key, {"reports": {}, "kind": kind, "scope": scope})
            entry["reports"][dev] = {**info, "peer": peer}

        for name, dev in sorted(self.inputs.items()):
            f = dev.features
            for vrf, v in (f.get("ospf") or {}).items():
                for ifn, idata in ((v or {}).get("interfaces") or {}).items():
                    for rid, n in (idata.get("neighbors") or {}).items():
                        peer = self._peer(n.get("address") or rid, name, "ospf", iface(ifn))
                        add("ospf", name, peer, str(vrf), {"interface": iface(ifn),
                                                           "state": n.get("state"),
                                                           "router_id": rid})
            for vrf, v in ((f.get("bgp") or {}).get("vrf") or {}).items():
                for ip, n in ((v or {}).get("neighbors") or {}).items():
                    add("bgp", name, self._peer(ip, name, "bgp"), str(vrf),
                        {"state": n.get("state"), "remote_as": n.get("remote_as"),
                         "address": ip, "local_as": (f.get("bgp") or {}).get("local_as")})
            for asn, v in (f.get("eigrp") or {}).items():
                for ip, n in ((v or {}).get("neighbors") or {}).items():
                    add("eigrp", name, self._peer(ip, name, "eigrp",
                                                  iface(n.get("interface"))), str(asn),
                        {"interface": iface(n.get("interface")), "address": ip})
            for key, h in (f.get("hsrp") or {}).items():
                other = h.get("standby") if str(h.get("active")) == "local" else h.get("active")
                add("hsrp", name, self._peer(other, name, "hsrp"),
                    f"{h.get('group')}/{h.get('virtual_ip')}",
                    {"interface": iface(h.get("interface")), "state": h.get("state"),
                     "group": h.get("group"), "virtual_ip": h.get("virtual_ip")})
                del key
            for _key, h in (f.get("vrrp") or {}).items():
                if h.get("master_is_local"):
                    continue  # the backup reports the master's address
                add("vrrp", name, self._peer(h.get("master"), name, "vrrp"),
                    f"{h.get('group')}/{h.get('virtual_ip')}",
                    {"interface": iface(h.get("interface")), "state": h.get("state"),
                     "group": h.get("group"), "virtual_ip": h.get("virtual_ip")})
        for (kind, scope, d1, d2), entry in sorted(adj.items()):
            reports = entry["reports"]
            r1, r2 = reports.get(d1, {}), reports.get(d2, {})
            a = LinkEnd(device=d1, interface=r1.get("interface"))
            b = LinkEnd(device=d2, interface=r2.get("interface"))
            link = TopologyLink(
                id=f"{kind}:{scope}:{d1}--{d2}", a=a, b=b, layer="logical", kind=kind,
                protocols=[kind], reported_by=sorted(reports),
                evidence=[f"{d}:{kind}" for d in sorted(reports)],
                attributes={"scope": scope, "reports": reports})
            if len(reports) == 2:
                link.status = LinkStatus.CONFIRMED
            else:
                only = next(iter(reports))
                other = d2 if only == d1 else d1
                link.status = LinkStatus.UNVERIFIED
                onode = self.topo.nodes.get(other)
                why = ("not collected" if onode is None or not onode.verified
                       else f"collected, no {kind} adjacency reported")
                link.notes.append(f"reported by {only} only ({other}: {why})")
            self.topo.links.append(link)

    def _depths(self) -> None:
        """Hops from the inventory devices over the observed links."""
        nb: dict[str, set[str]] = {n: set() for n in self.topo.nodes}
        for lk in self.topo.links:
            a, b = lk.devices
            nb[a].add(b)
            nb[b].add(a)
        level = dict.fromkeys((n.id for n in self.topo.nodes.values() if n.in_inventory), 0)
        queue = list(level)
        for n in queue:  # grows while it is read
            for m in sorted(nb[n]):
                if m not in level:
                    level[m] = level[n] + 1
                    queue.append(m)
        for node in self.topo.nodes.values():
            node.discovery_depth = level.get(node.id)

    # -- main -------------------------------------------------------------- #
    def build(self) -> NetworkTopology:
        serials: dict[str, str] = {}
        for name, dev in sorted(self.inputs.items()):
            node = _node_from_input(dev)
            self.topo.nodes[name] = node
            self._index(node)
            if node.serial and node.verified:
                if node.serial in serials:
                    self._conflict(
                        "serial", [serials[node.serial], name],
                        f"{name} and {serials[node.serial]} report the same serial "
                        f"{node.serial}: the inventory may list one device twice (not merged)")
                serials.setdefault(node.serial, name)
            if not dev.collected:
                self.topo.warnings.append(f"{name}: not collected ({dev.error or 'no data'}); "
                                          "its links are seen only from its neighbors")
        obs = self._observations()
        self._physical(obs)
        self._port_channels()
        self._logical()
        self._depths()
        for node in self.topo.nodes.values():
            node.last_seen = self.topo.collected_at
        self.topo.source.setdefault("devices", sorted(self.inputs))
        return self.topo


def _collection_status(rec: Any) -> str:
    """COMPLETE when every item the platform supports was collected."""
    if not rec.connected:
        return "FAILED"
    items = [str(getattr(x.status, "value", x.status))
             for x in (*rec.features.values(), *rec.commands.values())]
    if not items:
        return "PARTIAL"
    gaps = [s for s in items if s not in ("SUCCESS", "UNSUPPORTED", "COMMAND_NOT_SUPPORTED",
                                          "MISSING_DATA", "EMPTY_OUTPUT")]
    return "PARTIAL" if gaps or "SUCCESS" not in items else "COMPLETE"


def inputs_from_snapshot(snap: Snapshot, sites: Mapping[str, str] | None = None
                         ) -> list[DeviceInput]:
    out = []
    for name, rec in sorted(snap.records().items()):
        features = dict(snap.features.get(name) or {})
        # Reuse only successful EOS LLDP captures from custom-command snapshots.
        if rec.os == "eos" and not features.get("lldp"):
            from ..parsing import get_selector

            for cmd, key in (("show lldp neighbors detail", "neighbors"),
                             ("show lldp neighbors", "objects")):
                item = rec.commands.get(cmd)
                raw = snap.commands.get(name, {}).get(cmd)
                if item is None or not item.ok or raw is None:
                    continue
                parsed = get_selector().parse("eos", cmd, raw)
                if parsed.status.has_data and isinstance(parsed.data, dict):
                    neighbors = parsed.data.get(key)
                    if isinstance(neighbors, dict) and neighbors:
                        features["lldp"] = neighbors
                        break
        out.append(DeviceInput(
            name=name, os=rec.os, identity=dict((snap.identities or {}).get(name) or {}),
            features=features, collected=bool(rec.connected),
            error=rec.error, site=(sites or {}).get(name),
            connect_status=getattr(rec.connect_status, "value", rec.connect_status),
            collection_status=_collection_status(rec)))
    return out


def build_topology(devices: Iterable[DeviceInput] | Snapshot, *,
                   overrides: Mapping[str, Any] | None = None) -> NetworkTopology:
    """Build the topology, then detect roles (``overrides``: see :mod:`.roles`)."""
    from ..snapshot import Snapshot
    from .roles import apply_roles

    inputs = inputs_from_snapshot(devices) if isinstance(devices, Snapshot) else list(devices)
    topo = TopologyBuilder(inputs).build()
    if isinstance(devices, Snapshot):
        meta = devices.metadata()
        topo.source.update({"kind": "snapshot", "profile": devices.profile,
                            "snapshot_id": meta.get("snapshot_id"),
                            "snapshot_taken_at": meta.get("taken_at"),
                            "change_id": devices.change_id, "label": devices.label})
        topo.collected_at = meta.get("taken_at") or topo.collected_at
    if (overrides or {}).get("classification"):
        apply_classification(topo, (overrides or {})["classification"])
    apply_roles(topo, overrides or {})
    return topo


def apply_classification(topo: NetworkTopology, manual: Mapping[str, Mapping[str, str]]) -> None:
    """The user's ``devices:`` of a classification file: it wins over every rule."""
    for node in topo.nodes.values():
        values = manual.get(node.id) or manual.get(node.hostname)
        for key, value in (values or {}).items():
            setattr(node, "os" if key == "platform" else key, value)
        if values:
            node.classification_source, node.classification_confidence = "manual", "HIGH"
            node.device_type = device_type_for(node.category, node.capabilities)


__all__ = ["TOPOLOGY_FEATURES", "DeviceInput", "TopologyBuilder", "build_topology",
           "classify_platform", "device_family", "device_type_for", "host_key", "iface",
           "inputs_from_snapshot", "mac_key"]

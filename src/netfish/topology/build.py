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
from .models import DeviceNode, LinkEnd, LinkStatus, NetworkTopology, TopologyLink, now_iso

if TYPE_CHECKING:
    from ..snapshot import Snapshot

#: learn models the builder uses (the topology collection plan asks for these)
TOPOLOGY_FEATURES = ("platform", "inventory", "stack", "interface", "interface_detail",
                     "interface_status", "interface_counters", "switchport", "trunk", "vlan",
                     "cdp", "lldp", "etherchannel", "stp", "ospf", "bgp", "eigrp", "hsrp",
                     "vrrp")

VENDORS = {"ios": "Cisco", "iosxe": "Cisco", "iosxr": "Cisco", "nxos": "Cisco",
           "asa": "Cisco", "ftd": "Cisco", "eos": "Arista", "junos": "Juniper",
           "bigip": "F5", "f5": "F5", "panos": "Palo Alto Networks", "fortios": "Fortinet"}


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
    if not model:
        return None
    m = str(model).upper()
    for pat, fam in ((r"^C9(\d)\d\d", "Catalyst 9{0}00"), (r"^WS-C(\d{4})", "Catalyst {0}"),
                     (r"^N(\d)K", "Nexus {0}000"), (r"^NEXUS\s*(\d)", "Nexus {0}000"),
                     (r"^ISR(\d)", "ISR {0}000"), (r"^C8(\d)\d\d", "Catalyst 8{0}00"),
                     (r"^ASR(\d+)", "ASR {0}"), (r"^DCS-(\d{4})", "Arista {0}"),
                     (r"^C(9800)", "Catalyst {0} WLC"), (r"^FPR-?(\d)", "Firepower {0}000"),
                     (r"^ASA(\d{4})", "ASA {0}")):
        mm = re.match(pat, m)
        if mm:
            return fam.format(*mm.groups())
    return None


def classify_platform(platform: str | None, caps: Iterable[str] = (), os_name: str | None = None
                      ) -> str:
    """Device type from a model/platform string, neighbor capabilities and OS."""
    p = (platform or "").upper()
    c = {str(x).lower() for x in caps}
    if re.search(r"AIR-?(CAP|AP|LAP)|C91\d\dAX|CW91\d\d|\bAP\d|ACCESS POINT", p) or \
            "trans-bridge" in c or "w" in c:
        return "access-point"
    if re.search(r"C9800|AIR-CT|WLC", p):
        return "wireless-controller"
    if re.search(r"ASA|FPR|FIREPOWER|PA-\d|FORTIGATE|SRX", p) or os_name in ("asa", "ftd",
                                                                           "panos", "fortios"):
        return "firewall"
    if re.search(r"BIG-?IP|F5", p) or os_name in ("bigip", "f5"):
        return "load-balancer"
    if "phone" in c or "t" in c or re.search(r"IP PHONE|CP-\d", p):
        return "phone"
    if re.search(r"ISR|ASR|CSR|C8\d\d\d|C11\d\d|MX\d", p) or os_name == "iosxr":
        return "router"
    if re.search(r"C9[2-6]\d\d|WS-C|N\dK|NEXUS|DCS-|EX\d|QFX|C3[6-8]\d\d", p) or \
            os_name in ("nxos", "eos"):
        return "switch"
    if "switch" in c or "b" in c:
        return "l3-switch" if ("router" in c or "r" in c) else "switch"
    if "router" in c or "r" in c:
        return "router"
    if "host" in c or "s" in c or re.search(r"LINUX|VMWARE|WINDOWS|SERVER", p):
        return "server"
    return "unknown"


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
    routed = any(v.get("ipv4") and not str(k).lower().startswith(("loopback", "mgmt"))
                 and "GigabitEthernet0/0" not in k for k, v in ifs.items())
    dtype = classify_platform(model, (), os_name)
    if dtype == "switch" and (routed or any(f.get(x) for x in ("ospf", "bgp", "eigrp"))):
        dtype = "l3-switch"
    vlans = sorted(v for v in (_int(k) for k in (f.get("vlan") or {})) if v is not None
                   and not 1002 <= v <= 1005)
    evidence = [f"{dev.name}:{k}" for k in sorted(f) if f.get(k) is not None]
    return DeviceNode(
        id=dev.name, hostname=str(hostname), management_ip=_ip_only(ident.get("management_ip")),
        vendor=VENDORS.get(os_name or ""), os=os_name,
        os_version=plat.get("version") or ident.get("version"), model=model,
        serial=plat.get("serial") or ident.get("serial"), family=device_family(model),
        device_type=dtype, site=dev.site,
        stack_members=stack,
        confidence="HIGH" if dev.collected and plat else "MEDIUM" if dev.collected else "LOW",
        identity_status="VERIFIED" if dev.collected and (plat.get("serial") or model)
        else "UNVERIFIED",
        reachability="COLLECTED" if dev.collected else "NOT_COLLECTED", in_inventory=True,
        addresses=addrs, aliases=sorted({str(hostname), dev.name} - {dev.name}),
        interfaces=ifs, vlans=vlans, evidence=evidence)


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


class TopologyBuilder:
    def __init__(self, devices: Iterable[DeviceInput]) -> None:
        self.inputs = {d.name: d for d in devices}
        self.topo = NetworkTopology(collected_at=now_iso())
        self._by_host: dict[str, str] = {}
        self._by_addr: dict[str, str] = {}

    # -- nodes ------------------------------------------------------------- #
    def _index(self, node: DeviceNode) -> None:
        for name in (node.id, node.hostname, *node.aliases):
            key = host_key(name)
            if key and key not in self._by_host:
                self._by_host[key] = node.id
        for a in node.addresses:
            self._by_addr.setdefault(a, node.id)

    def _discovered(self, name: str, addrs: list[str], platform: str | None,
                    caps: list[str], reporter: str, protocol: str, version: str | None
                    ) -> str:
        key = host_key(name) or name
        node_id = self._by_host.get(key)
        if node_id is not None:
            node = self.topo.nodes[node_id]
            if node.in_inventory and node.verified and addrs and node.addresses and \
                    not set(addrs) & set(node.addresses):
                alt = f"{display_name(name)} ({addrs[0]})"
                self.topo.warnings.append(
                    f"{reporter} ({protocol}) reports neighbor {name!r} with address(es) "
                    f"{', '.join(addrs)}, which device {node_id} does not have: kept as a "
                    f"separate unverified node {alt!r} (same hostname is not proof of the same "
                    "device)")
                key, node_id = host_key(alt) or alt, None
                name = alt
            else:
                if not node.verified:  # discovered, or in the inventory but not collected
                    for a in addrs:
                        if a not in node.addresses:
                            node.addresses.append(a)
                    node.capabilities = sorted(set(node.capabilities) | set(caps))
                    node.evidence.append(f"{reporter}:{protocol}")
                    if platform and not node.model:
                        node.model = platform.replace("cisco ", "") or None
                        node.family = device_family(node.model)
                    if node.device_type == "unknown":
                        node.device_type = classify_platform(platform, caps)
                return node_id
        owner = next((self._by_addr[a] for a in addrs if a in self._by_addr), None)
        if owner is not None and owner in self.inputs:
            self.topo.warnings.append(
                f"{reporter} ({protocol}) reports neighbor {name!r} at {', '.join(addrs)}, an "
                f"address of {owner}, but with another hostname: not merged")
        nid = display_name(name)
        while nid in self.topo.nodes:
            nid += "'"
        dtype = classify_platform(platform, caps)
        node = DeviceNode(id=nid, hostname=display_name(name),
                          management_ip=addrs[0] if addrs else None,
                          vendor="Cisco" if platform and "cisco" in platform.lower() else None,
                          os_version=version, model=(platform or "").replace("cisco ", "")
                          or None, device_type=dtype, confidence="LOW",
                          identity_status="UNVERIFIED", reachability="DISCOVERED",
                          capabilities=sorted(set(caps)), addresses=list(addrs),
                          evidence=[f"{reporter}:{protocol}"])
        node.family = device_family(node.model)
        self.topo.nodes[nid] = node
        self._by_host[key] = nid
        for a in addrs:
            self._by_addr.setdefault(a, nid)
        return nid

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
                remote = self._discovered(str(rname), addrs, entry.get("system_description"),
                                          caps, name, "lldp", None)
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
    def _peer(self, address: Any, reporter: str, kind: str) -> str | None:
        ip = _ip_only(address)
        if ip is None:
            return None
        owner = self._by_addr.get(ip)
        if owner is not None and owner != reporter:
            return owner
        if owner == reporter:
            return None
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
                        peer = self._peer(n.get("address") or rid, name, "ospf")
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
                    add("eigrp", name, self._peer(ip, name, "eigrp"), str(asn),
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

    # -- main -------------------------------------------------------------- #
    def build(self) -> NetworkTopology:
        serials: dict[str, str] = {}
        for name, dev in sorted(self.inputs.items()):
            node = _node_from_input(dev)
            self.topo.nodes[name] = node
            self._index(node)
            if node.serial and node.verified:
                if node.serial in serials:
                    self.topo.warnings.append(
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
        self.topo.source.setdefault("devices", sorted(self.inputs))
        return self.topo


def inputs_from_snapshot(snap: Snapshot, sites: Mapping[str, str] | None = None
                         ) -> list[DeviceInput]:
    out = []
    for name, rec in sorted(snap.records().items()):
        out.append(DeviceInput(
            name=name, os=rec.os, identity=dict((snap.identities or {}).get(name) or {}),
            features=dict(snap.features.get(name) or {}), collected=bool(rec.connected),
            error=rec.error, site=(sites or {}).get(name)))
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
    apply_roles(topo, overrides or {})
    return topo


__all__ = ["TOPOLOGY_FEATURES", "DeviceInput", "TopologyBuilder", "build_topology",
           "classify_platform", "device_family", "host_key", "iface", "inputs_from_snapshot"]

"""What every diagram exporter draws, computed once from the topology (0.3.2)."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from ..classify import category_label
from ..models import DeviceNode, LinkStatus, NetworkTopology, TopologyLink

#: status -> line colour (validation result first, then operational state)
STATUS_COLOR = {"PASS": "#1a7f37", "EXPECTED": "#0969da", "CHANGE": "#bf8700",
                "WARNING": "#d4710b", "FAIL": "#cf222e", "UNVERIFIED": "#8c959f",
                "NOT_APPLICABLE": "#8c959f", None: "#57606a"}
#: device type -> (fill, line) colours; shapes are generic and original to netfish
TYPE_STYLE = {
    "router": ("#e0f2fe", "#0369a1"), "switch": ("#dcfce7", "#15803d"),
    "l3-switch": ("#d1fae5", "#047857"), "firewall": ("#fee2e2", "#b91c1c"),
    "load-balancer": ("#ede9fe", "#6d28d9"), "wireless-controller": ("#fef3c7", "#b45309"),
    "access-point": ("#fef9c3", "#a16207"), "server": ("#f3f4f6", "#374151"),
    "phone": ("#f5f5f4", "#57534e"), "cloud": ("#f8fafc", "#64748b"),
    "unknown": ("#f8fafc", "#64748b"),
    # 0.3.3: the other categories of the classification engine
    "hypervisor": ("#eef2ff", "#4338ca"), "storage": ("#f1f5f9", "#334155"),
    "camera": ("#fdf2f8", "#9d174d"), "printer": ("#fafaf9", "#44403c"),
    "workstation": ("#f0f9ff", "#0c4a6e"), "iot-device": ("#ecfccb", "#4d7c0f"),
    "security-appliance": ("#ffe4e6", "#9f1239"), "wan-appliance": ("#e0e7ff", "#3730a3"),
    "sd-wan-edge": ("#cffafe", "#0e7490"), "virtual-appliance": ("#f5f3ff", "#5b21b6"),
    "internet": ("#eff6ff", "#1d4ed8"), "wan": ("#eff6ff", "#1d4ed8"),
    "isp": ("#eff6ff", "#1d4ed8"),
}
#: device type -> generic shape (rounded | rect | ellipse | hexagon | cloud), original to netfish
TYPE_SHAPE = {"router": "ellipse", "firewall": "hexagon", "load-balancer": "hexagon",
              "cloud": "cloud", "server": "rect", "access-point": "ellipse",
              "internet": "cloud", "wan": "cloud", "isp": "cloud", "sd-wan-edge": "ellipse",
              "security-appliance": "hexagon", "hypervisor": "rect", "storage": "rect"}
SHAPES = ("rounded", "rect", "ellipse", "hexagon", "cloud", "diamond")
#: links documented by the user are never drawn like discovered ones
MANUAL_COLOR = "#8250df"
NODE_W, NODE_H = 150.0, 62.0
TYPE_LABEL = {"router": "Router", "switch": "Switch", "l3-switch": "Layer 3 switch",
              "firewall": "Firewall", "load-balancer": "Load balancer",
              "wireless-controller": "Wireless controller", "access-point": "Access point",
              "server": "Server", "phone": "IP phone", "cloud": "Cloud",
              "unknown": "Unknown device"}


@dataclass
class DiagramOptions:
    view: str = "physical"  # physical | logical | both
    hide_interfaces: bool = False
    hide_mgmt_ip: bool = False
    collapse_port_channels: bool = False
    group_by: str | None = None  # site | role | vendor | family | None
    title: str = "Network Topology"
    #: also draw discovered devices without any drawn link (workspace exports)
    all_devices: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


_HEX_COLOR = re.compile(r"#[0-9A-Fa-f]{6}")


def lighten(color: str, amount: float = 0.85) -> str:
    """The same hue on a light background (text stays readable)."""
    rgb = [int(color[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{int(c + (255 - c) * amount + 0.5):02x}" for c in rgb)


def node_visual(node: DeviceNode) -> tuple[str, str, str]:
    """(fill, line, shape): the user's colour and icon win over the category style."""
    kind = node.device_type if node.device_type in TYPE_STYLE else node.category
    fill, line = TYPE_STYLE.get(kind, TYPE_STYLE["unknown"])
    if node.color and _HEX_COLOR.fullmatch(node.color):
        fill, line = lighten(node.color), node.color.lower()
    shape = node.icon if node.icon in SHAPES else TYPE_SHAPE.get(kind, "rounded")
    return fill, line, shape


def link_color(lk: TopologyLink) -> str:
    if lk.color and _HEX_COLOR.fullmatch(lk.color):
        return lk.color.lower()
    if lk.manual:
        return MANUAL_COLOR
    if lk.status is LinkStatus.CONFLICT:
        return STATUS_COLOR["FAIL"]
    if lk.validation:
        return STATUS_COLOR.get(lk.validation, STATUS_COLOR[None])
    if lk.oper_up is False:
        return STATUS_COLOR["FAIL"]
    if lk.status is LinkStatus.UNVERIFIED:
        return STATUS_COLOR["UNVERIFIED"]
    return STATUS_COLOR[None]


def link_dashed(lk: TopologyLink) -> bool:
    """Discovery certainty is drawn with the line pattern (colour is the state)."""
    if lk.discovery_status in ("STALE", "NOT_OBSERVED"):
        return True
    return lk.status in (LinkStatus.INFERRED, LinkStatus.UNVERIFIED) or lk.layer == "logical" \
        and lk.kind != "port-channel"


def node_label(node: DeviceNode, opts: DiagramOptions) -> list[str]:
    lines = [node.label]
    model = node.model or TYPE_LABEL.get(node.device_type) or category_label(node.category)
    if node.stack_members and len(node.stack_members) > 1:
        model = f"{model} (stack x{len(node.stack_members)})"
    if model:
        lines.append(str(model))
    if node.management_ip and not opts.hide_mgmt_ip:
        lines.append(node.management_ip)
    return lines


_SHORT = {"TwentyFiveGigE": "Twe", "TenGigabitEthernet": "Te", "TwoGigabitEthernet": "Tw",
          "FiveGigabitEthernet": "Fi", "FortyGigabitEthernet": "Fo", "HundredGigE": "Hu",
          "FourHundredGigE": "FoH", "GigabitEthernet": "Gi", "FastEthernet": "Fa",
          "Port-channel": "Po", "Ethernet": "Eth", "Vlan": "Vl", "Loopback": "Lo"}


def short_interface(name: str | None) -> str:
    if not name:
        return ""
    for full, abbr in _SHORT.items():
        if name.startswith(full):
            return abbr + name[len(full):]
    return name


def link_label(lk: TopologyLink, opts: DiagramOptions) -> tuple[str, str, str]:
    """(label at a end, label at b end, middle label)."""
    if lk.label:  # the user's own label replaces the generated one
        ends = ("", "") if opts.hide_interfaces or lk.kind == "port-channel" else (
            short_interface(lk.a.interface), short_interface(lk.b.interface))
        return *ends, lk.label
    if opts.hide_interfaces:
        return "", "", ""
    def short(name: str | None) -> str:
        return short_interface(name)

    mid = ""
    if lk.layer == "logical" and lk.kind != "port-channel":
        mid = lk.kind.upper()
    elif lk.kind == "port-channel":
        mid = f"{short(lk.a.interface)} / {short(lk.b.interface)}"
        return "", "", mid
    return short(lk.a.interface), short(lk.b.interface), mid


def edges(topo: NetworkTopology, opts: DiagramOptions) -> list[TopologyLink]:
    phys = topo.physical_links()
    logi = topo.logical_links()
    out: list[TopologyLink] = []
    if opts.view in ("physical", "both"):
        if opts.collapse_port_channels:
            hidden = {m for lk in logi if lk.kind == "port-channel" for m in lk.members}
            out += [lk for lk in phys if lk.id not in hidden]
            out += [lk for lk in logi if lk.kind == "port-channel"]
        else:
            out += phys
    if opts.view in ("logical", "both"):
        out += [lk for lk in logi if not (opts.collapse_port_channels and opts.view == "both"
                                         and lk.kind == "port-channel")]
    seen: set[str] = set()
    uniq = []
    for lk in out:
        if lk.id not in seen:
            seen.add(lk.id)
            uniq.append(lk)
    return uniq


def visible_nodes(topo: NetworkTopology, links: list[TopologyLink],
                  opts: DiagramOptions) -> list[DeviceNode]:
    """Inventory devices always; discovered nodes only when a drawn link uses them."""
    used = {d for lk in links for d in lk.devices}
    return [n for n in sorted(topo.nodes.values(), key=lambda n: n.id)
            if opts.all_devices or n.in_inventory or n.id in used or n.manual]


def group_of(node: DeviceNode, group_by: str | None) -> str | None:
    if not group_by:
        return None
    value = {"site": node.site, "role": node.role, "vendor": node.vendor,
             "family": node.family, "group": node.group}.get(group_by)
    return str(value) if value else None


def parallel_index(links: list[TopologyLink]) -> dict[str, tuple[int, int]]:
    """link id -> (index, count) among the links between the same two devices."""
    by_pair: dict[tuple[str, str], list[str]] = {}
    for lk in links:
        key = tuple(sorted(lk.devices))
        by_pair.setdefault((key[0], key[1]), []).append(lk.id)
    out = {}
    for ids in by_pair.values():
        for i, lid in enumerate(ids):
            out[lid] = (i, len(ids))
    return out


def node_properties(node: DeviceNode) -> Mapping[str, Any]:
    return {"Hostname": node.hostname, "Management IP": node.management_ip,
            "Vendor": node.vendor, "Model": node.model, "OS": node.os,
            "OS version": node.os_version, "Serial": node.serial, "Role": node.role,
            "Device type": node.device_type, "Site": node.site, "Group": node.group,
            "Stack members": len(node.stack_members) or None,
            "Discovery confidence": node.confidence, "Identity": node.identity_status,
            "Reachability": node.reachability,
            # 0.3.3
            "Category": category_label(node.category), "Family": node.family,
            "Classification confidence": node.classification_confidence,
            "Access status": node.access_status, "Access reason": node.access_reason,
            "Collection status": node.collection_status,
            "Validation status": node.validation_status,
            "Discovery status": node.discovery_status, "Provenance": node.provenance,
            "Manually edited": ", ".join(node.manual_fields) or None, "Notes": node.notes}


def link_properties(lk: TopologyLink) -> Mapping[str, Any]:
    return {"Link ID": lk.id, "Layer": lk.layer, "Kind": lk.kind,
            "Discovery": lk.status.value, "Validation": lk.validation,
            "Protocols": ", ".join(lk.protocols) or None,
            "A device": lk.a.device, "A interface": lk.a.interface,
            "B device": lk.b.device, "B interface": lk.b.interface,
            "Speed (Mb/s)": lk.a.speed_mbps or lk.b.speed_mbps,
            "Port-channel": lk.a.port_channel or lk.b.port_channel,
            "A status": lk.a.oper_status, "B status": lk.b.oper_status,
            # 0.3.3
            "Link type": lk.link_type, "Provenance": lk.provenance,
            "Discovery status": lk.discovery_status, "Duplex": lk.a.duplex or lk.b.duplex,
            "MTU": lk.a.mtu or lk.b.mtu, "Native VLAN": lk.a.native_vlan or lk.b.native_vlan,
            "Allowed VLANs": lk.a.allowed_vlans or lk.b.allowed_vlans,
            "Manually edited": ", ".join(lk.manual_fields) or None, "Notes": lk.comment}


@dataclass(frozen=True)
class Page:
    """One page of a multi-page diagram (VSDX / Draw.io)."""

    name: str
    view: str  # physical | logical | both
    roles: frozenset[str] | None = None  # only nodes with these roles (+ their neighbors)
    site: str | None = None
    kinds: frozenset[str] | None = None  # only links of these kinds
    with_neighbors: bool = False


L3_KINDS = frozenset({"ospf", "bgp", "eigrp", "hsrp", "vrrp"})
CORE_ROLES = frozenset({"core", "distribution", "spine", "border-leaf", "wan-router", "router",
                        "firewall", "load-balancer"})
ACCESS_ROLES = frozenset({"access", "leaf", "access-point", "wireless-controller"})


def page_plan(topo: NetworkTopology, opts: DiagramOptions) -> list[Page]:
    """Overview, Physical, Logical, Core & Distribution, Access, per site, L3, Redundancy."""
    roles = {n.role for n in topo.nodes.values()}
    kinds = {lk.kind for lk in topo.links}
    pages = [Page("Overview", "both" if opts.view == "both" else opts.view),
             Page("Physical", "physical"), Page("Logical", "logical")]
    if roles & CORE_ROLES:
        pages.append(Page("Core & Distribution", "physical", roles=CORE_ROLES))
    if roles & ACCESS_ROLES:
        pages.append(Page("Access", "physical", roles=ACCESS_ROLES, with_neighbors=True))
    sites = topo.sites()
    if len(sites) > 1:
        pages += [Page(f"Site {s}", "both", site=s) for s in sites]
    if kinds & L3_KINDS:
        pages.append(Page("L3 adjacencies", "logical", kinds=L3_KINDS))
    if "port-channel" in kinds or topo.redundancy_groups:
        pages.append(Page("Redundancy", "both",
                          kinds=frozenset({"ethernet", "port-channel"})))
    return pages


def page_content(topo: NetworkTopology, page: Page, opts: DiagramOptions
                 ) -> tuple[list[DeviceNode], list[TopologyLink]]:
    popts = DiagramOptions(view=page.view, hide_interfaces=opts.hide_interfaces,
                           hide_mgmt_ip=opts.hide_mgmt_ip,
                           collapse_port_channels=opts.collapse_port_channels,
                           group_by=opts.group_by, title=opts.title,
                           all_devices=opts.all_devices)
    links = edges(topo, popts)
    if page.kinds is not None:
        links = [lk for lk in links if lk.kind in page.kinds]
    keep: set[str] | None = None
    if page.roles is not None:
        keep = {n.id for n in topo.nodes.values() if n.role in page.roles}
        if page.with_neighbors:
            keep |= {d for lk in links if set(lk.devices) & keep for d in lk.devices}
    if page.site is not None:
        site_nodes = {n.id for n in topo.nodes.values() if n.site == page.site}
        keep = site_nodes if keep is None else keep & site_nodes
    if keep is not None:
        links = [lk for lk in links if set(lk.devices) <= keep]
    nodes = visible_nodes(topo, links, popts)
    if keep is not None:
        nodes = [n for n in sorted(topo.nodes.values(), key=lambda n: n.id) if n.id in keep
                 and (page.roles is None or n.in_inventory or n.role in page.roles
                      or any(n.id in lk.devices for lk in links))]
    if page.kinds is not None and page.view == "logical":
        used = {d for lk in links for d in lk.devices}
        nodes = [n for n in nodes if n.id in used]
    return nodes, links


def safe_attr_name(label: str) -> str:
    """'Management IP' -> 'management_ip' (valid XML attribute / VSDX row name)."""
    out = "".join(c.lower() if c.isalnum() else "_" for c in label).strip("_")
    return out if out and not out[0].isdigit() else f"p_{out}"


def clean_text(value: object, limit: int = 2000) -> str:
    """Device text for XML/HTML: str, control characters removed, length capped."""
    text = "" if value is None else str(value)
    text = "".join(c for c in text if c in "\t\n" or (
        ord(c) >= 32 and c not in "\x7f\ufffe\uffff" and not 0xD800 <= ord(c) <= 0xDFFF))
    return text[:limit]


__all__ = ["ACCESS_ROLES", "CORE_ROLES", "L3_KINDS", "NODE_H", "NODE_W", "STATUS_COLOR",
           "MANUAL_COLOR", "SHAPES", "TYPE_LABEL", "TYPE_SHAPE", "TYPE_STYLE",
           "DiagramOptions", "Page", "clean_text",
           "edges", "group_of", "link_color", "link_dashed", "link_label", "link_properties",
           "lighten", "node_label", "node_properties", "node_visual",
           "page_content", "page_plan", "parallel_index",
           "safe_attr_name", "short_interface", "visible_nodes"]

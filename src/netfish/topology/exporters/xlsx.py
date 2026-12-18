"""Topology workbook (0.3.2; needs the optional ``openpyxl``: ``netfish[excel]``).

Sheets: Summary, Device Inventory, Physical Links, Logical Links, Interface
Details, Port-channels, Redundancy, Cross-Device Validation, Topology Findings.
Cells are formula-safe (see :func:`netfish.reports.excel.safe_cell`).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ...reports.excel import _sheet, require_openpyxl
from ..models import NetworkTopology, TopologyLink
from .common import DiagramOptions


def _link(lk: TopologyLink) -> list[Any]:
    return [lk.id, lk.a.device, lk.a.interface, lk.b.device, lk.b.interface, lk.kind,
            lk.status.value, lk.validation, lk.a.speed_mbps or lk.b.speed_mbps,
            lk.a.oper_status, lk.b.oper_status, lk.a.port_channel or lk.b.port_channel,
            ", ".join(lk.protocols), ", ".join(lk.reported_by), "; ".join(lk.notes)]


LINK_HEADERS = ("Link ID", "Device A", "Interface A", "Device B", "Interface B", "Kind",
                "Discovery", "Validation", "Speed (Mb/s)", "Oper A", "Oper B", "Port-channel",
                "Protocols", "Reported by", "Notes")


def export(topo: NetworkTopology, path: Path, opts: DiagramOptions) -> Path:
    openpyxl = require_openpyxl()
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    a = topo.assurance or {}
    summ = topo.summary()
    _sheet(wb, "Summary", ("Field", "Value"),
           [("Title", opts.title), ("Topology ID", topo.topology_id or topo.fingerprint()),
            ("Collected at", topo.collected_at), ("Layout", topo.layout),
            ("Devices", summ["devices"]), ("Collected devices", summ["collected_devices"]),
            ("Discovered devices", summ["discovered_devices"]),
            ("Physical links", summ["physical_links"]), ("Logical links", summ["logical_links"]),
            ("Assurance status", a.get("status")), ("Warnings", summ["warnings"])]
           + [(f"Links {k}", v) for k, v in summ["links_by_status"].items()])
    _sheet(wb, "Device Inventory",
           ("Device", "Hostname", "Mgmt IP", "Vendor", "Family", "Model", "OS", "OS version",
            "Serial", "Device type", "Role", "Role source", "Role evidence", "Site", "Group",
            "Stack members", "Discovery", "Confidence", "Identity"),
           [(n.id, n.hostname, n.management_ip, n.vendor, n.family, n.model, n.os, n.os_version,
             n.serial, n.device_type, n.role, n.role_source, "; ".join(n.role_evidence), n.site,
             n.group, len(n.stack_members) or None, n.reachability, n.confidence,
             n.identity_status) for n in sorted(topo.nodes.values(), key=lambda n: n.id)])
    _sheet(wb, "Physical Links", LINK_HEADERS, [_link(lk) for lk in topo.physical_links()])
    _sheet(wb, "Logical Links", LINK_HEADERS, [_link(lk) for lk in topo.logical_links()])
    _sheet(wb, "Interface Details",
           ("Device", "Interface", "Admin", "Oper", "Speed (Mb/s)", "Duplex", "MTU", "Mode",
            "Access VLAN", "Native VLAN", "Allowed VLANs", "Port-channel", "Bundle state",
            "IPv4", "VRF", "Errors", "Description"),
           [(n.id, name, d.get("admin_status"), d.get("oper_status"), d.get("speed_mbps"),
             d.get("duplex"), d.get("mtu"), d.get("mode"), d.get("access_vlan"),
             d.get("native_vlan"), d.get("allowed_vlans"), d.get("port_channel"),
             d.get("bundle_state"), d.get("ipv4"), d.get("vrf"), d.get("errors"),
             d.get("description"))
            for n in sorted(topo.nodes.values(), key=lambda n: n.id)
            for name, d in sorted(n.interfaces.items())])
    _sheet(wb, "Port-channels",
           ("Device", "Port-channel / group", "Members", "Active", "Failed", "Neighbors",
            "Redundancy", "Device redundancy", "Status"),
           [(b.get("device"), b.get("port_channel") or b.get("group"),
             ", ".join(b.get("member_interfaces") or []), b.get("active_members"),
             b.get("failed_members"), ", ".join(b.get("neighbors") or []), b.get("redundancy"),
             b.get("device_redundancy"), b.get("status")) for b in a.get("port_channels") or []])
    _sheet(wb, "Redundancy",
           ("Device", "Role", "Upstream devices", "Uplinks", "Connectivity", "Physical",
            "Device", "Status", "Message"),
           [(r["device"], r["role"], ", ".join(r["upstream_devices"]),
             "; ".join(f"{u.get('interface')} -> {u.get('neighbor')} {u.get('status')}"
                       for u in r["uplinks"]), r["connectivity"], r["physical_redundancy"],
             r["device_redundancy"], r["status"], r["message"]) for r in a.get("redundancy") or []])
    _sheet(wb, "Cross-Device Validation",
           ("Status", "Category", "Check", "Devices", "Link", "A", "B", "Message", "Evidence"),
           [(f["status"], f["category"], f["check"], ", ".join(f["devices"]), f.get("link"),
             str(f.get("a")) if f.get("a") is not None else None,
             str(f.get("b")) if f.get("b") is not None else None, f["message"],
             ", ".join(f.get("evidence") or [])) for f in a.get("checks") or []])
    _sheet(wb, "Topology Findings", ("Kind", "Devices", "Status", "Message"),
           [(r["kind"], ", ".join(r["devices"]), r["status"], r["message"])
            for r in a.get("risks") or []]
           + [("warning", "", "WARNING", w) for w in topo.warnings])
    wb.save(path)
    return path


__all__ = ["export"]

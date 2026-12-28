"""Topology workbook (needs the optional ``openpyxl``: ``netfish[excel]``).

Up to 25 sheets, each written only when it has data. The network sheets hold the exported
devices and links; with a workspace, the audit sheets (hidden, removed, excluded and manual
objects, change history) always cover the whole workspace, so what was left out of the
diagram is never lost from sight. *Overview* counts both separately.

Every sheet is an Excel table (filters, banding) with a frozen header; device names link
to *Device Inventory*; values typed by the user are purple; states have conditional
colours. Cells are formula-safe (see :func:`netfish.reports.excel.safe_cell`).
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ...reports.excel import require_openpyxl, safe_cell
from ..classify import category_label
from ..models import DeviceNode, NetworkTopology, TopologyLink
from .common import DiagramOptions

if TYPE_CHECKING:
    from ..workspace import Workspace

LINK_HEADERS = ("Link ID", "Device A", "Interface A", "Device B", "Interface B", "Kind",
                "Link type", "Discovery", "Validation", "Source", "Speed (Mb/s)", "Oper A",
                "Oper B", "Port-channel", "Native VLAN", "Allowed VLANs", "Protocols",
                "Reported by", "Label", "User notes", "Remarks")
INVENTORY_HEADERS = ("Device", "Hostname", "Display name", "Management IP", "Category", "Family",
                     "Vendor", "Model", "OS", "OS version", "Serial", "Device type", "Role",
                     "Role source", "Role evidence", "Site", "Group", "Stack members",
                     "Discovery depth", "Access status", "Collection status",
                     "Validation status", "Discovery status", "Identity", "Confidence",
                     "Classification", "Source", "Manually edited", "User notes")
#: conditional colours (value -> fill)
_GOOD, _WARN, _BAD, _GREY = "DAFBE1", "FFF8C5", "FFEBE9", "EAEEF2"
_COLORS = {
    "PASS": _GOOD, "SUCCESS": _GOOD, "COLLECTED": _GOOD, "VERIFIED": _GOOD, "COMPLETE": _GOOD,
    "CONFIRMED": _GOOD, "OBSERVED": _GOOD, "HIGH": _GOOD, "REDUNDANT": _GOOD,
    "WARNING": _WARN, "PARTIAL": _WARN, "STALE": _WARN, "NOT_OBSERVED": _WARN, "MEDIUM": _WARN,
    "NO_CREDENTIALS": _WARN, "OUT_OF_SCOPE": _WARN, "PROBABLE": _WARN,
    "FAIL": _BAD, "FAILED": _BAD, "CONFLICT": _BAD, "MISMATCH": _BAD, "TIMEOUT": _BAD,
    "AUTHENTICATION_FAILED": _BAD, "CONNECTION_FAILED": _BAD, "AUTHORIZATION_FAILED": _BAD,
    "UNVERIFIED": _GREY, "NOT_COLLECTED": _GREY, "NOT_ATTEMPTED": _GREY, "INFERRED": _GREY,
    "MANUAL": "FBEFFF", "DOCUMENTED": "FBEFFF",
}
_STATE_HEADERS = {"Status", "Validation", "Discovery", "Access status", "Collection status",
                  "Validation status", "Discovery status", "Identity", "Source", "Confidence"}
INVENTORY = "Device Inventory"


class _Book:
    """Writes tables; a sheet without rows is not created."""

    def __init__(self) -> None:
        self.wb = require_openpyxl().Workbook()
        self.wb.remove(self.wb.active)
        self.rows: dict[str, int] = {}
        #: device -> row in the inventory
        self.devices: dict[str, int] = {}

    def sheet(self, title: str, headers: Sequence[str], rows: Sequence[Sequence[Any]],
              links: Sequence[str] = (), manual: Mapping[int, set[str]] | None = None) -> None:
        """``links``: headers whose value is a device; ``manual``: row -> edited headers."""
        from openpyxl.styles import Font, PatternFill
        from openpyxl.utils import get_column_letter
        from openpyxl.worksheet.hyperlink import Hyperlink
        from openpyxl.worksheet.table import Table, TableStyleInfo

        if not rows:
            return
        ws = self.wb.create_sheet(title)
        self.rows[title] = len(rows)
        ws.append(list(headers))
        for row in rows:
            ws.append([safe_cell(v) for v in row])
        for c in ws[1]:
            c.font, c.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid",
                                                                          fgColor="1F4E79")
        last = get_column_letter(len(headers))
        ref = f"A1:{last}{len(rows) + 1}"
        table = Table(displayName="T_" + re.sub(r"\W", "", title), ref=ref)
        table.tableStyleInfo = TableStyleInfo(name="TableStyleLight1", showRowStripes=True)
        ws.add_table(table)
        ws.freeze_panes = "B2"
        link_font = Font(color="0969DA", underline="single")
        for h in links:
            col = headers.index(h) + 1
            for r in range(2, len(rows) + 2):
                cell = ws.cell(r, col)
                target = self.devices.get(str(rows[r - 2][col - 1]))
                if target:
                    cell.hyperlink = Hyperlink(ref=cell.coordinate,
                                               location=f"'{INVENTORY}'!A{target}")
                    cell.font = link_font
        for r, edited in (manual or {}).items():
            for h in edited & set(headers):
                ws.cell(r + 2, headers.index(h) + 1).font = Font(color="8250DF", italic=True)
        for i, h in enumerate(headers, 1):
            letter = get_column_letter(i)
            width = max([len(h) + 4, *(len(str(r[i - 1])) for r in rows[:500]
                                       if r[i - 1] is not None)])
            ws.column_dimensions[letter].width = min(max(width + 1, 9), 60)
            if h in _STATE_HEADERS:
                self._states(ws, f"{letter}2:{letter}{len(rows) + 1}",
                             {str(r[i - 1]) for r in rows})

    @staticmethod
    def _states(ws: Any, ref: str, values: set[str]) -> None:
        from openpyxl.formatting.rule import CellIsRule
        from openpyxl.styles import PatternFill

        for v in sorted(values & set(_COLORS)):
            fill = PatternFill("solid", bgColor=_COLORS[v], fgColor=_COLORS[v])
            ws.conditional_formatting.add(ref, CellIsRule(operator="equal", formula=[f'"{v}"'],
                                                          fill=fill))


_FIELD_HEADER = {"hostname": "Hostname", "display_name": "Display name",
                 "management_ip": "Management IP", "category": "Category", "family": "Family",
                 "vendor": "Vendor", "model": "Model", "os": "OS", "os_version": "OS version",
                 "serial": "Serial", "role": "Role", "site": "Site", "group": "Group",
                 "notes": "User notes"}


def _device(n: DeviceNode) -> list[Any]:
    return [n.id, n.hostname, n.display_name, n.management_ip, category_label(n.category),
            n.family, n.vendor, n.model, n.os, n.os_version, n.serial, n.device_type, n.role,
            n.role_source, "; ".join(n.role_evidence), n.site, n.group,
            len(n.stack_members) or None, n.discovery_depth, n.access_status,
            n.collection_status, n.validation_status, n.discovery_status, n.identity_status,
            n.confidence, f"{n.classification_confidence} ({n.classification_source})",
            n.provenance, ", ".join(n.manual_fields), n.notes]


def _link(lk: TopologyLink) -> list[Any]:
    a, b = lk.a, lk.b
    return [lk.id, a.device, a.interface, b.device, b.interface, lk.kind, lk.link_type,
            lk.status.value, lk.validation, lk.provenance, a.speed_mbps or b.speed_mbps,
            a.oper_status, b.oper_status, a.port_channel or b.port_channel,
            a.native_vlan or b.native_vlan, a.allowed_vlans or b.allowed_vlans,
            ", ".join(lk.protocols), ", ".join(lk.reported_by), lk.label, lk.comment,
            "; ".join(lk.notes)]


def _count(topo: NetworkTopology, attr: str) -> list[list[Any]]:
    groups: dict[str, list[DeviceNode]] = {}
    for n in topo.nodes.values():
        groups.setdefault(str(getattr(n, attr) or "unknown"), []).append(n)
    return [[k, len(v), sum(1 for n in v if n.verified),
             sum(1 for n in v if not n.verified and not n.manual),
             sum(1 for n in v if n.manual)]
            for k, v in sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0]))]


def _network(book: _Book, topo: NetworkTopology) -> None:
    nodes = sorted(topo.nodes.values(), key=lambda n: n.id)
    book.devices = {n.id: i for i, n in enumerate(nodes, 2)}
    book.sheet(INVENTORY, INVENTORY_HEADERS, [_device(n) for n in nodes],
               manual={i: {_FIELD_HEADER.get(f, "") for f in n.manual_fields}
                       for i, n in enumerate(nodes) if n.manual_fields})
    cols = ("Devices", "Collected", "Unverified", "Manual")
    book.sheet("Device Categories", ("Category", *cols),
               [[category_label(r[0], True), *r[1:]] for r in _count(topo, "category")])
    fams: dict[tuple[str, str, str], list[DeviceNode]] = {}
    for n in nodes:
        if n.family:
            fams.setdefault((n.vendor or "unknown", category_label(n.category), n.family),
                            []).append(n)
    book.sheet("Device Families", ("Family", "Vendor", "Category", "Devices", "Models"),
               [[f, v, c, len(m), ", ".join(sorted({n.model for n in m if n.model}))]
                for (v, c, f), m in sorted(fams.items())])
    book.sheet("Vendors", ("Vendor", *cols), _count(topo, "vendor"))
    ifs = [(n.id, name, d) for n in nodes for name, d in sorted(n.interfaces.items())]
    keys = ("admin_status", "oper_status", "speed_mbps", "duplex", "mtu", "mode", "access_vlan",
            "native_vlan", "allowed_vlans", "port_channel", "bundle_state", "ipv4", "vrf",
            "errors", "description")
    book.sheet("Interfaces", ("Device", "Interface", "Admin", "Oper", "Speed (Mb/s)", "Duplex",
                              "MTU", "Mode", "Access VLAN", "Native VLAN", "Allowed VLANs",
                              "Port-channel", "Bundle state", "IPv4", "VRF", "Errors",
                              "Description"),
               [[dev, name, *(d.get(k) for k in keys)] for dev, name, d in ifs], ["Device"])
    ends = ["Device A", "Device B"]
    book.sheet("Physical Links", LINK_HEADERS, [_link(lk) for lk in topo.physical_links()], ends)
    book.sheet("Logical Links", LINK_HEADERS, [_link(lk) for lk in topo.logical_links()], ends)
    a = topo.assurance or {}
    book.sheet("Port Channels",
               ("Device", "Port-channel / group", "Members", "Active", "Failed", "Neighbors",
                "Redundancy", "Device redundancy", "Status"),
               [[b.get("device"), b.get("port_channel") or b.get("group"),
                 ", ".join(b.get("member_interfaces") or []), b.get("active_members"),
                 b.get("failed_members"), ", ".join(b.get("neighbors") or []),
                 b.get("redundancy"), b.get("device_redundancy"), b.get("status")]
                for b in a.get("port_channels") or []], ["Device"])
    vlans: dict[int, tuple[set[str], int]] = {}
    for n in nodes:
        for v in n.vlans:
            vlans.setdefault(int(v), (set(), 0))[0].add(n.id)
    for dev, _, d in ifs:
        vid = str(d.get("access_vlan"))
        if d.get("mode") == "access" and vid.isdigit():
            devs, ports = vlans.setdefault(int(vid), (set(), 0))
            devs.add(dev)
            vlans[int(vid)] = (devs, ports + 1)
    book.sheet("VLANs", ("VLAN", "Devices", "Access ports", "Device names"),
               [[v, len(devs), ports, ", ".join(sorted(devs))]
                for v, (devs, ports) in sorted(vlans.items())])
    book.sheet("Trunks", ("Device", "Interface", "Oper", "Native VLAN", "Allowed VLANs",
                          "Port-channel"),
               [[dev, name, d.get("oper_status"), d.get("native_vlan"), d.get("allowed_vlans"),
                 d.get("port_channel")] for dev, name, d in ifs if d.get("mode") == "trunk"],
               ["Device"])
    book.sheet("STP", ("Device", "Interface", "STP state", "Neighbor", "Neighbor interface"),
               [[e.device, e.interface, e.stp_state, o.device, o.interface]
                for lk in topo.physical_links() for e, o in ((lk.a, lk.b), (lk.b, lk.a))
                if e.stp_state], ["Device", "Neighbor"])
    book.sheet("Routing Neighbors",
               ("Protocol", "Device A", "Device B", "VRF / process", "Discovery", "Validation",
                "Details"),
               [[lk.kind.upper(), lk.a.device, lk.b.device, lk.a.vrf or lk.b.vrf,
                 lk.status.value, lk.validation,
                 "; ".join(f"{k}: {v}" for k, v in sorted(lk.attributes.items()))]
                for lk in topo.logical_links() if lk.kind in ("ospf", "bgp", "eigrp")], ends)
    book.sheet("Redundancy",
               ("Device", "Role", "Upstream devices", "Uplinks", "Connectivity", "Physical",
                "Device redundancy", "Status", "Message"),
               [[r["device"], r["role"], ", ".join(r["upstream_devices"]),
                 "; ".join(f"{u.get('interface')} -> {u.get('neighbor')} {u.get('status')}"
                           for u in r["uplinks"]), r["connectivity"], r["physical_redundancy"],
                 r["device_redundancy"], r["status"], r["message"]]
                for r in a.get("redundancy") or []], ["Device"])


def _states(book: _Book, topo: NetworkTopology) -> None:
    nodes = sorted(topo.nodes.values(), key=lambda n: n.id)
    book.sheet("Access Status", ("Device", "Management IP", "Category", "Access status",
                                 "Reason", "Discovery depth"),
               [[n.id, n.management_ip, category_label(n.category), n.access_status,
                 n.access_reason, n.discovery_depth] for n in nodes if not n.manual], ["Device"])
    book.sheet("Collection Status", ("Device", "Collection status", "Validation status",
                                     "Identity", "Interfaces", "Last seen"),
               [[n.id, n.collection_status, n.validation_status, n.identity_status,
                 len(n.interfaces) or None, n.last_seen] for n in nodes if not n.manual],
               ["Device"])
    book.sheet("Unverified Devices", ("Device", "Category", "Model", "Management IP",
                                      "Discovery status", "Why"),
               [[n.id, category_label(n.category), n.model, n.management_ip, n.discovery_status,
                 "manual documentation" if n.manual else n.access_reason or n.access_status]
                for n in nodes if not n.verified], ["Device"])


def _audit(book: _Book, topo: NetworkTopology, ws: Workspace | None) -> None:
    full = ws.topology() if ws else topo
    nodes = sorted(full.nodes.values(), key=lambda n: n.id)
    states = {n.id: ws.state(n.id) for n in nodes} if ws else {}
    short = ("Device", "Category", "Family", "Model", "Management IP", "Role")

    def row(n: DeviceNode) -> list[Any]:
        return [n.id, category_label(n.category), n.family, n.model, n.management_ip, n.role]

    def rule(n: DeviceNode, action: str, mark: str) -> str:
        if ws is None or mark in (ws.data["devices"].get(n.id) or {}):
            return "this device"
        from ..filters import matches

        for p in ws.data["policies"]:
            if p["action"] == action and matches(n, p["conditions"]):
                return "policy " + "; ".join(f"{k}: {', '.join(map(str, v))}"
                                             for k, v in p["conditions"].items())
        return "active view"

    book.sheet("Manual Devices", (*short, "Site", "User notes"),
               [[*row(n), n.site, n.notes] for n in nodes if n.manual], ["Device"])
    book.sheet("Manual Links", LINK_HEADERS, [_link(lk) for lk in full.links if lk.manual],
               ["Device A", "Device B"])
    if ws is None:
        return
    visible = ws.visible_ids()
    book.sheet("Hidden Devices", (*short, "Hidden by"),
               [[*row(n), rule(n, "hide", "hidden") if states[n.id]["hidden"] else "active view"]
                for n in nodes if not states[n.id]["removed"] and n.id not in visible],
               ["Device"])
    book.sheet("Removed Devices", (*short, "Removed by"),
               [[*row(n), rule(n, "remove", "removed")] for n in nodes
                if states[n.id]["removed"]], ["Device"])
    book.sheet("Export Exclusions", (*short, "Left out of", "Excluded by"),
               [[*row(n), ", ".join(states[n.id]["excluded"]), rule(n, "exclude", "excluded")]
                for n in nodes if states[n.id]["excluded"]], ["Device"])

    def text(v: Any) -> str | None:
        return None if v is None else v if isinstance(v, str) else json.dumps(
            v, ensure_ascii=False, default=str)[:1000]

    history = [[h.get("n"), h.get("timestamp"), h.get("operation"), h.get("source"),
                c.get("object_type"), c.get("object_id"), text(c.get("previous")),
                text(c.get("new")), h.get("reason"), h.get("affected_devices"),
                h.get("affected_links")]
               for h in ws.data["history"] for c in (h.get("changes") or [{}])
               if isinstance(c, Mapping)]
    book.sheet("Change History", ("N", "Timestamp", "Operation", "Made with", "Object type",
                                  "Object ID", "Previous value", "New value", "Reason",
                                  "Affected devices", "Affected links"), history[-20000:])


def _evidence(book: _Book, topo: NetworkTopology) -> None:
    rows = [["device", n.id, None, "; ".join(n.evidence), "; ".join(n.classification_evidence),
             n.provenance, n.last_seen]
            for n in sorted(topo.nodes.values(), key=lambda n: n.id)]
    rows += [["link", f"{lk.a.device} - {lk.b.device}", lk.id, "; ".join(lk.evidence),
              f"{', '.join(lk.protocols)} reported by {', '.join(lk.reported_by)}"
              if lk.protocols else None, lk.provenance, None] for lk in topo.links]
    book.sheet("Evidence", ("Object", "Name", "Link ID", "Evidence", "Details", "Source",
                            "Last seen"), rows)
    a = topo.assurance or {}

    def flat(v: Any) -> str | None:
        return None if v is None else str(v)

    found = [["cross-device check", f["status"], f["category"], f["check"],
              ", ".join(f["devices"]), f.get("link"), flat(f.get("a")), flat(f.get("b")),
              f["message"], ", ".join(f.get("evidence") or [])] for f in a.get("checks") or []]
    found += [["possible risk", r["status"], None, r["kind"], ", ".join(r["devices"]), None,
               None, None, r["message"], None] for r in a.get("risks") or []]
    found += [["identity conflict", "CONFLICT", None, c.get("kind"),
               ", ".join(c.get("devices") or []), None, None, None, c.get("message"), None]
              for c in topo.identity_conflicts]
    known = {c.get("message") for c in topo.identity_conflicts}
    found += [["warning", "WARNING", None, None, None, None, None, None, w, None]
              for w in topo.warnings if w not in known]
    book.sheet("Findings", ("Kind", "Status", "Category", "Check", "Devices", "Link", "A", "B",
                            "Message", "Evidence"), found)


#: sheet -> where its data comes from (shown in the index of the overview)
_SOURCES = {"Manual Devices": "User documentation", "Manual Links": "User documentation",
            "Hidden Devices": "Workspace (audit)", "Removed Devices": "Workspace (audit)",
            "Export Exclusions": "Workspace (audit)", "Change History": "Workspace (audit)",
            INVENTORY: "Evidence + user documentation", "Findings": "Cross-device assurance",
            "Redundancy": "Cross-device assurance", "Port Channels": "Cross-device assurance"}


def _overview(book: _Book, topo: NetworkTopology, opts: DiagramOptions, ws: Workspace | None,
              scope: str) -> None:
    from openpyxl.styles import Font
    from openpyxl.worksheet.hyperlink import Hyperlink

    summ, a = topo.summary(), topo.assurance or {}
    rows: list[tuple[str, Any]] = [
        ("Title", opts.title), ("Topology ID", topo.topology_id or topo.fingerprint()),
        ("Evidence collected at", topo.collected_at), ("Layout", topo.layout)]
    if ws is not None:
        c, orig = ws.counts(), ws.original.summary()
        rows += [("Scope of this export", scope),
                 ("Devices discovered (original evidence)", orig["devices"]),
                 ("Devices in the workspace", c["total_devices"]),
                 ("Devices hidden", c["hidden_devices"]),
                 ("Devices removed", c["removed_devices"]),
                 ("Manual devices", c["manual_devices"]), ("Manual links", c["manual_links"])]
    rows += [("Devices in this export", summ["devices"]),
             ("Collected devices", summ["collected_devices"]),
             ("Discovered devices (not collected)", summ["discovered_devices"]),
             ("Physical links", summ["physical_links"]), ("Logical links", summ["logical_links"]),
             ("Assurance status", a.get("status")), ("Warnings", summ["warnings"])]
    rows += [(f"Links {k}", v) for k, v in summ["links_by_status"].items()]
    ws_ = book.wb.create_sheet("Overview", 0)
    ws_.append(["Field", "Value", None, "Sheet", "Rows", "Data source"])
    index = list(book.rows.items())
    for i in range(max(len(rows), len(index))):
        left = rows[i] if i < len(rows) else (None, None)
        right = (index[i][0], index[i][1], _SOURCES.get(index[i][0], "Collected evidence")) \
            if i < len(index) else (None, None, None)
        ws_.append([safe_cell(v) for v in (*left, None, *right)])
        if i < len(index):
            cell = ws_.cell(i + 2, 4)
            cell.hyperlink = Hyperlink(ref=cell.coordinate, location=f"'{index[i][0]}'!A1")
            cell.font = Font(color="0969DA", underline="single")
    for c in ws_[1]:
        c.font = Font(bold=True)
    for letter, width in zip("ABCDEF", (40, 42, 3, 24, 9, 32), strict=True):
        ws_.column_dimensions[letter].width = width
    ws_.freeze_panes = "A2"


def export(topo: NetworkTopology, path: Path, opts: DiagramOptions, ws: Workspace | None = None,
           scope: str = "visible") -> Path:
    book = _Book()
    _network(book, topo)
    _states(book, topo)
    _audit(book, topo, ws)
    _evidence(book, topo)
    _overview(book, topo, opts, ws, scope)
    book.wb.save(path)
    return path


__all__ = ["export"]

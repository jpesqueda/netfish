"""Topology data model (0.3.2): nodes, links and the versioned topology document.

One :class:`NetworkTopology` is built once (from a snapshot or a live collection)
and every exporter (HTML, VSDX, Draw.io, JSON, GraphML, SVG) and every assurance
check reads it: devices are never queried again per format.

Two things are kept separate on purpose:

* **discovery certainty** of a link (:class:`LinkStatus`): ``CONFIRMED`` (both
  ends report each other), ``INFERRED`` (one end reports it and the other end
  corroborates it without a discovery protocol), ``UNVERIFIED`` (one end only)
  and ``CONFLICT`` (the ends contradict each other);
* **operational state** of each end (``oper_status``) and the **validation**
  result of the cross-device checks.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any

SCHEMA = "netfish.topology"
#: 2 (0.3.3): classification, access-aware states, provenance and editor fields. Version 1
#: documents (0.3.2) are migrated when they are read (see :func:`migrate`).
SCHEMA_VERSION = 2


class LinkStatus(str, Enum):
    CONFIRMED = "CONFIRMED"
    INFERRED = "INFERRED"
    UNVERIFIED = "UNVERIFIED"
    CONFLICT = "CONFLICT"

    def __str__(self) -> str:
        return self.value


#: device roles (``UNKNOWN`` when the evidence is not enough)
ROLES = ("core", "distribution", "access", "spine", "leaf", "border-leaf", "wan-router",
         "router", "firewall", "load-balancer", "wireless-controller", "access-point",
         "server", "phone", "endpoint", "unknown")
#: drawing tier of each role (0 = top); used by hierarchical layouts
ROLE_TIER = {"wan-router": 0, "router": 0, "firewall": 0, "load-balancer": 1, "core": 1,
             "spine": 1, "distribution": 2, "border-leaf": 2, "leaf": 2,
             "wireless-controller": 2, "access": 3, "access-point": 4, "server": 4,
             "phone": 4, "endpoint": 4, "unknown": 3}
#: where a device or link comes from. ``MANUAL`` means documented by the user: it is
#: provenance, never proof that the element exists or works.
PROVENANCES = ("COLLECTED", "SNAPSHOT", "DISCOVERED", "MANUAL")
#: physical link kinds and logical link kinds
PHYSICAL_KINDS = ("ethernet", "stack")
LOGICAL_KINDS = ("port-channel", "ospf", "bgp", "eigrp", "hsrp", "vrrp")


@dataclass
class DeviceNode:
    id: str
    hostname: str
    management_ip: str | None = None
    vendor: str | None = None
    os: str | None = None
    os_version: str | None = None
    model: str | None = None
    serial: str | None = None
    family: str | None = None
    #: device type from evidence: switch, l3-switch, router, firewall, ...
    device_type: str = "unknown"
    role: str = "unknown"
    #: detected | user | default
    role_source: str = "default"
    role_evidence: list[str] = field(default_factory=list)
    site: str | None = None
    group: str | None = None
    stack_members: list[dict[str, Any]] = field(default_factory=list)
    #: HIGH (collected and identified), MEDIUM (collected), LOW (only seen as a neighbor)
    confidence: str = "LOW"
    #: VERIFIED | UNVERIFIED
    identity_status: str = "UNVERIFIED"
    #: COLLECTED | NOT_COLLECTED (in the inventory, collection failed) | DISCOVERED
    reachability: str = "DISCOVERED"
    in_inventory: bool = False
    capabilities: list[str] = field(default_factory=list)
    addresses: list[str] = field(default_factory=list)
    aliases: list[str] = field(default_factory=list)
    interfaces: dict[str, dict[str, Any]] = field(default_factory=dict)
    vlans: list[int] = field(default_factory=list)
    health: str | None = None
    evidence: list[str] = field(default_factory=list)
    position: dict[str, float] | None = None
    # --- 0.3.3: classification (what it is; the role is what it does) -------- #
    #: category slug (see :data:`netfish.topology.classify.CATEGORIES`) or a custom one
    category: str = "unknown"
    #: HIGH | MEDIUM | LOW | NONE
    classification_confidence: str = "NONE"
    classification_source: str = "none"
    classification_evidence: list[str] = field(default_factory=list)
    # --- 0.3.3: independent states (see :mod:`.states`) ---------------------- #
    discovery_status: str = "OBSERVED"
    access_status: str = "NOT_ATTEMPTED"
    access_reason: str | None = None
    collection_status: str = "NOT_COLLECTED"
    validation_status: str = "UNVERIFIED"
    operational_status: str = "UNKNOWN"
    # --- 0.3.3: provenance --------------------------------------------------- #
    provenance: str = "DISCOVERED"
    #: hops from the seed devices (0 = seed); independent of role and drawing tier
    discovery_depth: int | None = None
    chassis_id: str | None = None
    first_seen: str | None = None
    last_seen: str | None = None
    # --- 0.3.3: documentation (set by the user in the workspace) ------------- #
    display_name: str | None = None
    notes: str | None = None
    icon: str | None = None
    color: str | None = None
    locked: bool = False
    #: fields whose value was typed by the user (the evidence stays in the original)
    manual_fields: list[str] = field(default_factory=list)

    @property
    def manual(self) -> bool:
        return self.provenance == "MANUAL"

    @property
    def label(self) -> str:
        return self.display_name or self.hostname or self.id

    @property
    def verified(self) -> bool:
        return self.reachability == "COLLECTED"


@dataclass
class LinkEnd:
    device: str
    interface: str | None = None
    oper_status: str | None = None
    admin_status: str | None = None
    speed_mbps: float | None = None
    duplex: str | None = None
    mtu: int | None = None
    mode: str | None = None  # access | trunk | routed
    access_vlan: int | None = None
    native_vlan: int | None = None
    allowed_vlans: str | None = None
    port_channel: str | None = None
    #: LACP / bundle state of a member: bundled, suspended, hot-standby, down, ...
    bundle_state: str | None = None
    stp_state: str | None = None
    ipv4: str | None = None
    vrf: str | None = None
    description: str | None = None
    errors: int | None = None
    #: what the neighbor protocol says about this end (native VLAN, duplex)
    advertised: dict[str, Any] = field(default_factory=dict)


@dataclass
class TopologyLink:
    id: str
    a: LinkEnd
    b: LinkEnd
    #: physical | logical
    layer: str = "physical"
    kind: str = "ethernet"
    status: LinkStatus = LinkStatus.UNVERIFIED
    protocols: list[str] = field(default_factory=list)
    #: device names that reported this link
    reported_by: list[str] = field(default_factory=list)
    members: list[str] = field(default_factory=list)  # member link ids (port-channel)
    evidence: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    #: worst cross-device validation status (set by netfish.topology.validation)
    validation: str | None = None
    attributes: dict[str, Any] = field(default_factory=dict)
    #: 0.3.3: DISCOVERED | MANUAL (documented by the user, not technically verified)
    provenance: str = "DISCOVERED"
    #: what kind of link the user documented (fiber, trunk, wan, vpn, ...)
    link_type: str | None = None
    label: str | None = None
    #: free text of the user (``notes`` are netfish's own remarks)
    comment: str | None = None
    color: str | None = None
    manual_fields: list[str] = field(default_factory=list)
    #: OBSERVED | STALE | NOT_OBSERVED | DOCUMENTED (as for devices)
    discovery_status: str = "OBSERVED"

    @property
    def manual(self) -> bool:
        return self.provenance == "MANUAL"

    @property
    def devices(self) -> tuple[str, str]:
        return self.a.device, self.b.device

    def end_of(self, device: str) -> LinkEnd | None:
        return self.a if self.a.device == device else self.b if self.b.device == device \
            else None

    def other(self, device: str) -> LinkEnd | None:
        return self.b if self.a.device == device else self.a if self.b.device == device \
            else None

    @property
    def oper_up(self) -> bool | None:
        """True when both known ends are up, False when one is down, None if unknown."""
        states = [e.oper_status for e in (self.a, self.b) if e.oper_status]
        if not states:
            return None
        return all(s == "up" for s in states)


@dataclass
class NetworkTopology:
    nodes: dict[str, DeviceNode] = field(default_factory=dict)
    links: list[TopologyLink] = field(default_factory=list)
    topology_id: str = ""
    collected_at: str | None = None
    source: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    #: name -> {"members": [link ids or device names], "kind": ...}
    redundancy_groups: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: filled by netfish.topology.validation (findings, redundancy, risks)
    assurance: dict[str, Any] | None = None
    #: layout name -> node -> {"x", "y"} (all computed layouts, for the HTML viewer)
    layouts: dict[str, dict[str, dict[str, float]]] = field(default_factory=dict)
    layout: str = "automatic"
    #: 0.3.3: records that contradict each other (never merged silently)
    identity_conflicts: list[dict[str, Any]] = field(default_factory=list)

    # ------------------------------------------------------------------ #
    def physical_links(self) -> list[TopologyLink]:
        return [lk for lk in self.links if lk.layer == "physical"]

    def logical_links(self) -> list[TopologyLink]:
        return [lk for lk in self.links if lk.layer == "logical"]

    def link(self, link_id: str) -> TopologyLink | None:
        return next((lk for lk in self.links if lk.id == link_id), None)

    def sites(self) -> list[str]:
        return sorted({n.site for n in self.nodes.values() if n.site})

    def groups(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for n in self.nodes.values():
            if n.group:
                out.setdefault(n.group, []).append(n.id)
        return {k: sorted(v) for k, v in sorted(out.items())}

    def unverified_devices(self) -> list[str]:
        return sorted(n.id for n in self.nodes.values() if not n.verified)

    def summary(self) -> dict[str, Any]:
        phys = self.physical_links()
        by_status: dict[str, int] = {}
        for lk in phys:
            by_status[lk.status.value] = by_status.get(lk.status.value, 0) + 1
        roles: dict[str, int] = {}
        categories: dict[str, int] = {}
        for n in self.nodes.values():
            roles[n.role] = roles.get(n.role, 0) + 1
            categories[n.category] = categories.get(n.category, 0) + 1
        return {
            "devices": len(self.nodes),
            "collected_devices": sum(1 for n in self.nodes.values() if n.verified),
            "discovered_devices": sum(1 for n in self.nodes.values()
                                      if n.reachability == "DISCOVERED"),
            "physical_links": len(phys),
            "logical_links": len(self.logical_links()),
            "links_by_status": dict(sorted(by_status.items())),
            "roles": dict(sorted(roles.items())),
            "categories": dict(sorted(categories.items())),
            "manual_devices": sum(1 for n in self.nodes.values() if n.manual),
            "manual_links": sum(1 for lk in self.links if lk.manual),
            "sites": self.sites(),
            "warnings": len(self.warnings),
        }

    # ------------------------------------------------------------------ #
    def to_dict(self) -> dict[str, Any]:
        def link(lk: TopologyLink) -> dict[str, Any]:
            d = asdict(lk)
            d["status"] = lk.status.value
            return d

        return {
            "schema": SCHEMA, "schema_version": SCHEMA_VERSION,
            "topology_id": self.topology_id or self.fingerprint(),
            "collected_at": self.collected_at, "source": self.source,
            "layout": self.layout,
            "summary": self.summary(),
            "nodes": [asdict(n) for n in sorted(self.nodes.values(), key=lambda n: n.id)],
            "links": [link(lk) for lk in self.links],
            "redundancy_groups": self.redundancy_groups,
            "warnings": list(self.warnings),
            "assurance": self.assurance,
            "layouts": self.layouts,
            "identity_conflicts": list(self.identity_conflicts),
        }

    def fingerprint(self) -> str:
        """Stable ID of the observed nodes and links (same network -> same ID)."""
        body = json.dumps({"n": sorted(self.nodes), "l": sorted(lk.id for lk in self.links)},
                          sort_keys=True)
        return "topo-" + hashlib.sha256(body.encode()).hexdigest()[:16]

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> NetworkTopology:
        if not isinstance(data, dict) or data.get("schema") != SCHEMA:
            raise ValueError("not a netfish topology document (schema "
                             f"{data.get('schema') if isinstance(data, dict) else None!r})")
        if int(data.get("schema_version") or 0) > SCHEMA_VERSION:
            raise ValueError(f"topology schema version {data.get('schema_version')} is newer "
                             f"than this netfish ({SCHEMA_VERSION})")
        try:
            return cls._parse(migrate(data))
        except (KeyError, TypeError, AttributeError) as exc:
            raise ValueError(f"invalid topology document: {exc!r}") from exc

    @classmethod
    def _parse(cls, data: dict[str, Any]) -> NetworkTopology:
        node_fields = {f.name for f in fields(DeviceNode)}
        end_fields = {f.name for f in fields(LinkEnd)}
        link_fields = {f.name for f in fields(TopologyLink)}
        topo = cls(topology_id=data.get("topology_id") or "",
                   collected_at=data.get("collected_at"), source=data.get("source") or {},
                   warnings=list(data.get("warnings") or []),
                   redundancy_groups=dict(data.get("redundancy_groups") or {}),
                   assurance=data.get("assurance"), layouts=data.get("layouts") or {},
                   layout=data.get("layout") or "automatic",
                   identity_conflicts=list(data.get("identity_conflicts") or []))
        for n in data.get("nodes") or []:
            node = DeviceNode(**{k: v for k, v in n.items() if k in node_fields})
            topo.nodes[node.id] = node
        for lk in data.get("links") or []:
            kw = {k: v for k, v in lk.items() if k in link_fields and k not in ("a", "b")}
            kw["status"] = LinkStatus(kw.get("status", "UNVERIFIED"))
            topo.links.append(TopologyLink(
                a=LinkEnd(**{k: v for k, v in lk["a"].items() if k in end_fields}),
                b=LinkEnd(**{k: v for k, v in lk["b"].items() if k in end_fields}), **kw))
        return topo

    def save(self, path: str | Path) -> Path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(self.to_dict(), indent=2, ensure_ascii=False, default=str),
                     encoding="utf-8")
        return p

    @classmethod
    def load(cls, path: str | Path) -> NetworkTopology:
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"{path}: cannot read the topology: {exc}") from exc
        return cls.from_dict(data)


def migrate(data: dict[str, Any]) -> dict[str, Any]:
    """A version 1 document (0.3.2) with the fields of version 2; ``data`` is not changed.

    Only what the old document proves is filled in: the classification is computed from
    the recorded model, OS and capabilities, and the access state from the recorded
    reachability (0.3.2 did not keep *why* a device was not collected).
    """
    if int(data.get("schema_version") or 0) >= 2:
        return data
    from .classify import Evidence, classify

    nodes = []
    for old in data.get("nodes") or []:
        n = dict(old)
        collected = n.get("reachability") == "COLLECTED"
        model = n.get("model")
        c = classify(Evidence(model=model if collected else None,
                              cdp_platform=None if collected else model, os=n.get("os"),
                              capabilities=list(n.get("capabilities") or []),
                              hostname=n.get("hostname")))
        n.setdefault("category", c.category)
        n.setdefault("classification_confidence", c.confidence)
        n.setdefault("classification_source", c.source)
        n.setdefault("classification_evidence", c.evidence)
        n["family"] = c.family or n.get("family")
        n["vendor"] = n.get("vendor") or c.vendor
        n.setdefault("provenance", "SNAPSHOT" if n.get("in_inventory") else "DISCOVERED")
        n.setdefault("access_status", "ACCESSIBLE" if collected else
                     "CONNECTION_FAILED" if n.get("in_inventory") else "NOT_ATTEMPTED")
        n.setdefault("collection_status", "PARTIAL" if collected else
                     "FAILED" if n.get("in_inventory") else "NOT_COLLECTED")
        n.setdefault("operational_status", "UP" if collected else
                     "UNKNOWN" if n.get("in_inventory") else "SEEN")
        n.setdefault("discovery_depth", 0 if n.get("in_inventory") else 1)
        nodes.append(n)
    return {**data, "schema_version": SCHEMA_VERSION, "nodes": nodes}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


__all__ = ["LOGICAL_KINDS", "PHYSICAL_KINDS", "ROLES", "ROLE_TIER", "SCHEMA", "SCHEMA_VERSION",
           "DeviceNode", "LinkEnd", "LinkStatus", "NetworkTopology", "PROVENANCES",
           "TopologyLink", "migrate", "now_iso"]

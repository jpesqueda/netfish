"""Topology evidence from a saved snapshot (0.3.1 contract for the 0.4.0 builder).

The 0.4.0 topology builder, cross-device rules and drift detection must work from
snapshots without querying devices again. :func:`evidence_from_snapshot` gathers, per
device, the learn models that describe adjacency (CDP, LLDP, EtherChannel/LACP,
interfaces, switchport/trunk, ARP, MAC table, routing neighbors) together with the
verified identity and where each model came from. It only *reads* the snapshot: it
infers no link and adds no dependency.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..snapshot import Snapshot

#: learn models that a topology builder consumes, and what each one gives
TOPOLOGY_MODELS: dict[str, str] = {
    "cdp": "neighbor per local interface (both ends needed to confirm a link)",
    "lldp": "neighbor per local interface (both ends needed to confirm a link)",
    "etherchannel": "port-channel membership and bundle state",
    "interface": "interface addresses and state",
    "interface_detail": "speed, duplex, MTU, bandwidth (cross-device consistency)",
    "interface_status": "port status, VLAN, duplex and speed",
    "switchport": "access/trunk mode and VLANs",
    "trunk": "allowed and forwarding VLANs per trunk",
    "arp": "L3 adjacency hints (inferred only)",
    "mac_table": "L2 adjacency hints (inferred only)",
    "ospf": "routing neighbors", "bgp": "routing neighbors", "eigrp": "routing neighbors",
    "hsrp": "first-hop redundancy peers", "vrrp": "first-hop redundancy peers",
    "stp": "root bridge and port roles", "stack": "stack members",
}


@dataclass
class DeviceEvidence:
    device: str
    os: str | None
    identity: dict[str, Any]
    models: dict[str, Any] = field(default_factory=dict)
    #: model -> metadata (completeness, evidence commands, collected_at)
    provenance: dict[str, Any] = field(default_factory=dict)
    #: models in TOPOLOGY_MODELS that the snapshot does not hold
    missing: list[str] = field(default_factory=list)


@dataclass
class TopologyEvidence:
    snapshot_id: str | None
    taken_at: str | None
    devices: dict[str, DeviceEvidence] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"snapshot_id": self.snapshot_id, "taken_at": self.taken_at,
                "devices": {n: {"os": d.os, "identity": d.identity, "models": d.models,
                                "provenance": d.provenance, "missing": d.missing}
                            for n, d in self.devices.items()}}


def evidence_from_snapshot(snap: Snapshot) -> TopologyEvidence:
    """Adjacency-related models of every device of ``snap`` (read-only)."""
    meta = snap.metadata()
    out = TopologyEvidence(snapshot_id=meta.get("snapshot_id"), taken_at=meta.get("taken_at"))
    for dev in sorted(snap.devices):
        feats = snap.features.get(dev) or {}
        rec = snap.captures.get(dev)
        models = {k: feats[k] for k in TOPOLOGY_MODELS if k in feats}
        out.devices[dev] = DeviceEvidence(
            device=dev, os=getattr(rec, "os", None),
            identity=dict((snap.identities or {}).get(dev) or {}), models=models,
            provenance={k: v for k, v in ((snap.models or {}).get(dev) or {}).items()
                        if k in models},
            missing=[k for k in TOPOLOGY_MODELS if k not in feats])
    return out


__all__ = ["TOPOLOGY_MODELS", "DeviceEvidence", "TopologyEvidence", "evidence_from_snapshot"]

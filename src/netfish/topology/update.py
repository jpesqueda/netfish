"""Incremental discovery (0.3.3): new evidence merged into an existing original.

Nothing disappears because it was not seen this time:

* devices and links that are in the new evidence are ``OBSERVED``;
* one that is missing although a device that used to report it was collected again is
  ``STALE``;
* one that nothing collected this time could have reported is ``NOT_OBSERVED``.

None of these means "disconnected". A device collected before and only heard as a
neighbor now keeps its collected data.
"""

from __future__ import annotations

import copy
from typing import TYPE_CHECKING, Any

from .build import host_key
from .filters import subset
from .identity import match, rename
from .models import DeviceNode, NetworkTopology

if TYPE_CHECKING:
    from .workspace import Workspace


def _absent(reporters: set[str], collected: set[str]) -> str:
    return "STALE" if reporters & collected else "NOT_OBSERVED"


def _keep_collected(prev: DeviceNode, cur: DeviceNode) -> DeviceNode:
    """The device was collected before and not this time: keep the richer record."""
    node = copy.deepcopy(prev)
    node.last_seen = cur.last_seen
    node.discovery_status = "OBSERVED"
    node.addresses = [*prev.addresses, *(a for a in cur.addresses if a not in prev.addresses)]
    node.evidence = sorted({*prev.evidence, *cur.evidence})
    if cur.in_inventory:  # it was tried and failed: say so, and keep the old data
        node.reachability = "NOT_COLLECTED"
        node.access_status, node.access_reason = cur.access_status, cur.access_reason
        node.collection_status = cur.collection_status
        node.operational_status = cur.operational_status
        node.identity_status = "PARTIALLY_VERIFIED"
    return node


def merge(old: NetworkTopology, new: NetworkTopology, ws: Workspace | None = None
          ) -> tuple[NetworkTopology, dict[str, Any]]:
    old, new = copy.deepcopy(old), copy.deepcopy(new)
    found = match(old, new)
    conflicts = list(found.conflicts)
    # a new device whose ID is taken by another old device gets its own ID
    ids = dict(found.ids)
    used = {*old.nodes, *ids.values()}
    for nid in sorted(new.nodes):
        if nid in ids:
            continue
        node, target, n = new.nodes[nid], nid, 2
        if target in used:
            target = f"{nid} ({node.management_ip or node.serial or n})"
            while target in used:
                n += 1
                target = f"{nid} ({n})"
            for c in conflicts:
                c["devices"] = [c["devices"][0], *(target if d == nid else d
                                                   for d in c["devices"][1:])]
        ids[nid] = target
        used.add(target)
    rename(new, ids)
    collected = {n.id for n in new.nodes.values() if n.verified}
    out = NetworkTopology(collected_at=new.collected_at, source={**old.source, **new.source},
                          layout=old.layout)
    added = sorted(set(new.nodes) - set(old.nodes))
    absent: dict[str, str] = {}
    old_reporters: dict[str, set[str]] = {n: set() for n in old.nodes}
    for lk in old.links:
        for d in lk.devices:
            old_reporters[d] |= set(lk.reported_by) - {d}
    for nid, prev in old.nodes.items():
        cur = new.nodes.get(nid)
        if cur is None:
            node = prev
            node.discovery_status = _absent(old_reporters[nid], collected)
            absent[nid] = node.discovery_status
        elif prev.verified and not cur.verified:
            node = _keep_collected(prev, cur)
        else:
            node = cur
            if prev.role != "unknown" and (cur.role == "unknown" or not cur.verified):
                node.role, node.role_source = prev.role, prev.role_source
                node.role_evidence = prev.role_evidence
            if prev.category != "unknown" and cur.category == "unknown":
                for f in ("category", "family", "vendor", "model", "device_type",
                          "classification_confidence", "classification_source",
                          "classification_evidence"):
                    setattr(node, f, getattr(prev, f))
        node.first_seen = prev.first_seen or prev.last_seen
        out.nodes[nid] = node
    for nid in added:
        new.nodes[nid].first_seen = new.nodes[nid].last_seen
        out.nodes[nid] = new.nodes[nid]
    by_id = {lk.id: lk for lk in new.links}
    out.links = list(new.links)
    for lk in old.links:
        if lk.id in by_id:
            fresh = by_id[lk.id]
            missing = set(lk.reported_by) - set(fresh.reported_by) - collected
            if missing:  # the other reporter was not collected this time: keep its evidence
                fresh.reported_by = sorted({*fresh.reported_by, *missing})
                fresh.evidence = sorted({*fresh.evidence, *lk.evidence})
                if lk.status.value == "CONFIRMED" and fresh.status.value != "CONFLICT":
                    fresh.status, fresh.notes = lk.status, lk.notes
                for side in ("a", "b"):
                    if getattr(fresh, side).device not in collected:
                        setattr(fresh, side, getattr(lk, side))
        else:
            lk.discovery_status = _absent(set(lk.reported_by), collected)
            out.links.append(lk)
    if ws is not None:
        by_host = {host_key(r.get("hostname")): (mid, r)
                   for mid, r in ws.data["manual_devices"].items()}
        for nid in added:
            hit = by_host.get(host_key(out.nodes[nid].hostname))
            if hit:
                conflicts.append({
                    "kind": "manual-duplicate", "devices": [hit[0], nid],
                    "message": f"{nid} was discovered and a manual device with the same hostname "
                               f"exists ({hit[0]}): not merged, review it"})
    out.identity_conflicts = [*new.identity_conflicts, *conflicts]
    out.warnings = [*new.warnings, *(c["message"] for c in conflicts)]
    for c in conflicts:
        if "serial number changed" in c["message"]:
            for d in c["devices"][1:]:
                if d in out.nodes:
                    out.nodes[d].identity_status = "MISMATCH"
    out.redundancy_groups = {**old.redundancy_groups, **new.redundancy_groups}
    _validate(out)
    out.topology_id = out.fingerprint()
    report = {"added": added, "not_observed": absent, "conflicts": conflicts,
              "matched": {k: {"device": ids[k], "evidence": v}
                          for k, v in sorted(found.evidence.items())},
              "devices": len(out.nodes), "links": len(out.links)}
    return out, report


def _validate(topo: NetworkTopology) -> None:
    """Cross-device checks on what is observed now; the rest is UNVERIFIED."""
    from .states import apply_validation
    from .validation import validate

    seen = {n.id for n in topo.nodes.values() if n.discovery_status == "OBSERVED"}
    live = subset(topo, seen, lambda lk: lk.discovery_status == "OBSERVED")
    validate(live)
    topo.assurance = live.assurance
    for lk in topo.links:
        if lk.discovery_status != "OBSERVED":
            lk.validation = "UNVERIFIED"
    apply_validation(topo)


__all__ = ["merge"]

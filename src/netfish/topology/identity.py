"""Identity resolution between two topologies of the same network (0.3.3).

:func:`match` decides which device of a new discovery is which device of the existing
topology. The evidence, strongest first:

1. serial number (stack member serials included);
2. chassis ID / MAC address (also inside ``SEP<mac>`` phone names);
3. the same hostname **and** a common address;
4. the same hostname **and** the same neighbor port (a CDP/LLDP reporter sees it on the
   same interface).

A hostname alone or an address alone is never enough: such a pair is kept as two devices
and reported as a conflict. Contradicting serial numbers always win over names.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .build import host_key, mac_key
from .models import DeviceNode, NetworkTopology


@dataclass
class Match:
    #: new device id -> existing device id
    ids: dict[str, str] = field(default_factory=dict)
    evidence: dict[str, str] = field(default_factory=dict)
    conflicts: list[dict[str, Any]] = field(default_factory=list)


def serials(node: DeviceNode) -> set[str]:
    out = {str(node.serial)} if node.serial else set()
    return out | {str(m["serial"]) for m in node.stack_members if m.get("serial")}


def macs(node: DeviceNode) -> set[str]:
    return {k for k in (mac_key(node.chassis_id), mac_key(node.hostname)) if k}


def _ports(topo: NetworkTopology) -> dict[str, set[tuple[str, str]]]:
    """device -> {(hostname of a neighbor, neighbor interface)}."""
    out: dict[str, set[tuple[str, str]]] = {n: set() for n in topo.nodes}
    for lk in topo.physical_links():
        for me, other in ((lk.a, lk.b), (lk.b, lk.a)):
            if other.interface:
                key = host_key(topo.nodes[other.device].hostname) or other.device
                out[me.device].add((key, other.interface))
    return out


def match(old: NetworkTopology, new: NetworkTopology) -> Match:
    res = Match()
    by_serial = {s: n.id for n in old.nodes.values() for s in serials(n)}
    by_mac = {m: n.id for n in old.nodes.values() for m in macs(n)}
    by_host: dict[str, list[str]] = {}
    by_addr: dict[str, str] = {}
    for n in old.nodes.values():
        by_host.setdefault(host_key(n.hostname) or n.id, []).append(n.id)
        for a in {n.management_ip, *n.addresses} - {None}:
            by_addr.setdefault(str(a), n.id)
    old_ports, new_ports = _ports(old), _ports(new)
    taken: set[str] = set()

    def accept(node: DeviceNode, oid: str, why: str) -> None:
        res.ids[node.id] = oid
        res.evidence[node.id] = why
        taken.add(oid)

    order = sorted(new.nodes.values(), key=lambda n: (not n.verified, n.id))
    for node in order:  # serial numbers and MAC addresses first, for every device
        for s in sorted(serials(node)):
            if by_serial.get(s) and by_serial[s] not in taken:
                accept(node, by_serial[s], f"serial number {s}")
                break
        else:
            for m in sorted(macs(node)):
                oid = by_mac.get(m)
                if oid and oid not in taken and not _serial_clash(old.nodes[oid], node):
                    accept(node, oid, f"MAC address {m}")
                    break
    for node in order:
        if node.id in res.ids:
            continue
        addrs = {str(a) for a in {node.management_ip, *node.addresses} - {None}}
        homonyms = [o for o in by_host.get(host_key(node.hostname) or node.id, [])
                    if o not in taken]
        reason = "only the hostname is the same"
        for oid in homonyms:
            prev = old.nodes[oid]
            if _serial_clash(prev, node):
                reason = f"the serial number changed ({prev.serial} -> {node.serial})"
                continue
            common = addrs & {str(a) for a in {prev.management_ip, *prev.addresses} - {None}}
            if common:
                accept(node, oid, f"hostname and address {sorted(common)[0]}")
                break
            if old_ports[oid] & new_ports[node.id]:
                port = sorted(old_ports[oid] & new_ports[node.id])[0]
                accept(node, oid, f"hostname and neighbor port {port[0]}:{port[1]}")
                break
        if node.id in res.ids:
            continue
        if homonyms:
            res.conflicts.append({
                "kind": "hostname", "devices": [homonyms[0], node.id],
                "message": f"{node.hostname!r} was already in the topology, but {reason}: "
                           "kept as two devices"})
        else:
            owner = next((by_addr[a] for a in sorted(addrs) if a in by_addr), None)
            if owner is not None and owner not in taken:
                res.conflicts.append({
                    "kind": "address", "devices": [owner, node.id],
                    "message": f"{node.hostname!r} now uses an address of {owner}: not merged "
                               "(an address is not proof of the same device)"})
    return res


def _serial_clash(a: DeviceNode, b: DeviceNode) -> bool:
    sa, sb = serials(a), serials(b)
    return bool(sa and sb and not sa & sb)


def rename(topo: NetworkTopology, ids: dict[str, str]) -> None:
    """Rename devices in place (nodes, links, evidence of reporters, assurance)."""
    ids = {k: v for k, v in ids.items() if k != v}
    if not ids:
        return
    prefixes = {f"{k}:": f"{v}:" for k, v in ids.items()}

    def ref(text: str) -> str:
        return next((new + text[len(old):] for old, new in prefixes.items()
                     if text.startswith(old)), text)

    nodes = {}
    for node in topo.nodes.values():
        if node.id in ids:
            node.aliases = sorted({*node.aliases, node.id})
            node.id = ids[node.id]
        node.evidence = [ref(e) for e in node.evidence]
        nodes[node.id] = node
    topo.nodes = nodes
    links: dict[str, str] = {}
    for lk in topo.links:
        a0, b0 = lk.devices
        lk.a.device, lk.b.device = ids.get(a0, a0), ids.get(b0, b0)
        lk.reported_by = sorted(ids.get(r, r) for r in lk.reported_by)
        lk.evidence = [ref(e) for e in lk.evidence]
        if (a0, b0) == lk.devices:
            continue
        old_id = lk.id
        head = "" if lk.layer == "physical" else "po:" if lk.kind == "port-channel" else \
            f"{lk.kind}:{lk.attributes.get('scope')}:"
        ends = sorted([(lk.a.device, lk.a.interface), (lk.b.device, lk.b.interface)],
                      key=lambda e: (e[0], e[1] or ""))
        if lk.layer == "physical" or lk.kind == "port-channel":
            lk.id = f"{head}{ends[0][0]}:{ends[0][1] or '?'}--{ends[1][0]}:{ends[1][1] or '?'}"
            if (lk.a.device, lk.a.interface) != ends[0]:
                lk.a, lk.b = lk.b, lk.a
        else:
            lk.id = f"{head}{ends[0][0]}--{ends[1][0]}"
            if lk.a.device != ends[0][0]:
                lk.a, lk.b = lk.b, lk.a
        links[old_id] = lk.id
    for lk in topo.links:
        lk.members = [links.get(m, m) for m in lk.members]
    topo.redundancy_groups = {
        ref(k): {**g, "members": [links.get(m, ids.get(m, m)) for m in g.get("members") or []]}
        for k, g in topo.redundancy_groups.items()}


__all__ = ["Match", "macs", "match", "rename", "serials"]

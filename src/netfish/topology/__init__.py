"""Contracts for topology discovery, cross-device validation and drift (planned: 0.4.0).

**Not implemented in 0.3.x.** Since 0.3.1, :mod:`netfish.topology.evidence` reads the
adjacency models (CDP, LLDP, EtherChannel, interfaces, identity, ...) from a saved
snapshot, so the builder will not have to query devices again. These data models and
protocols fix the interfaces that the 0.4.0 topology builder, cross-device rules and
drift detection will implement, so other modules can be written against them. Nothing
here collects or infers links yet, and ``netfish topology`` / ``netfish drift`` only
say that they are planned.

Design rules the implementation must keep:

* a link is ``confirmed`` only when both ends report each other (for example CDP/LLDP
  on both devices); evidence from one side only is ``inferred`` and says why;
* no connection is invented from partial evidence;
* every link and node keeps the sources it came from (cdp, lldp, lacp, arp, mac, ...).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Protocol

PLANNED_VERSION = "0.4.0"


class LinkKind(str, Enum):
    PHYSICAL = "physical"
    PORT_CHANNEL = "port-channel"
    LOGICAL = "logical"  # routing adjacency, overlay peer, ...


class LinkState(str, Enum):
    UP = "up"
    DOWN = "down"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Endpoint:
    device: str
    interface: str | None = None


@dataclass
class Node:
    name: str
    platform: str | None = None
    model: str | None = None
    address: str | None = None
    sources: tuple[str, ...] = ()


@dataclass
class Link:
    a: Endpoint
    b: Endpoint
    kind: LinkKind = LinkKind.PHYSICAL
    state: LinkState = LinkState.UNKNOWN
    #: True only when both ends report the relationship
    confirmed: bool = False
    #: why an unconfirmed link is believed to exist
    inferred_from: str | None = None
    sources: tuple[str, ...] = ()
    members: tuple[Link, ...] = ()  # port-channel members


@dataclass
class Topology:
    nodes: dict[str, Node] = field(default_factory=dict)
    links: list[Link] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        def link(lk: Link) -> dict[str, Any]:
            return {"a": vars(lk.a), "b": vars(lk.b), "kind": lk.kind.value,
                    "state": lk.state.value, "confirmed": lk.confirmed,
                    "inferred_from": lk.inferred_from, "sources": list(lk.sources),
                    "members": [link(m) for m in lk.members]}

        return {"nodes": [vars(n) | {"sources": list(n.sources)} for n in self.nodes.values()],
                "links": [link(lk) for lk in self.links]}


class TopologyBuilder(Protocol):
    """Builds a :class:`Topology` from a snapshot (0.4.0)."""

    def build(self, snapshot: Any) -> Topology: ...


@dataclass
class CrossDeviceResult:
    rule: str
    a: Endpoint
    b: Endpoint
    status: str  # a ResultStatus value
    a_value: Any = None
    b_value: Any = None
    message: str = ""


class CrossDeviceRule(Protocol):
    """A check between the two ends of a link or a peer pair (MTU, VLANs, BGP AS, ...).

    Rules must follow the intended design: not every link needs identical settings.
    """

    name: str

    def evaluate(self, topology: Topology, snapshot: Any) -> list[CrossDeviceResult]: ...


class DriftKind(str, Enum):
    DEVICE_ADDED = "device_added"
    DEVICE_REMOVED = "device_removed"
    LINK_ADDED = "link_added"
    LINK_REMOVED = "link_removed"
    NEIGHBOR_CHANGED = "neighbor_changed"
    CONFIG = "config"
    ROUTING = "routing"
    VLAN = "vlan"
    HARDWARE_REPLACED = "hardware_replaced"
    SOFTWARE_CHANGED = "software_changed"


@dataclass
class DriftFinding:
    kind: DriftKind
    device: str | None
    detail: str
    baseline: Any = None
    current: Any = None


def not_available(feature: str) -> str:
    return (f"{feature} is planned for netfish {PLANNED_VERSION} and is not available in "
            "this version (see docs/roadmap.md)")


__all__ = ["PLANNED_VERSION", "CrossDeviceResult", "CrossDeviceRule", "DriftFinding",
           "DriftKind", "Endpoint", "Link", "LinkKind", "LinkState", "Node", "Topology",
           "TopologyBuilder", "not_available"]

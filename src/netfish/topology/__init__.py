"""Network topology, diagrams and cross-device assurance (0.3.2).

Implemented in 0.3.2 (read-only, from saved evidence or a live read-only collection):

* :mod:`.models` - :class:`NetworkTopology`, :class:`DeviceNode`, :class:`TopologyLink`
  (versioned JSON document, schema ``netfish.topology`` v1);
* :mod:`.build` - topology from snapshots: CDP/LLDP correlation (CONFIRMED /
  INFERRED / UNVERIFIED / CONFLICT), port-channels, OSPF/BGP/EIGRP/HSRP/VRRP
  adjacencies; links are never created from MAC/ARP tables alone and devices are
  never merged only by hostname or only by IP address;
* :mod:`.roles` - role detection with user overrides; :mod:`.layout` - deterministic
  layouts; :mod:`.graph` - articulation points / bridges / components;
* :mod:`.validation` - cross-device assurance, redundancy and possible single points
  of failure;
* :mod:`.exporters` - HTML (offline, interactive), VSDX, Draw.io, JSON, GraphML,
  SVG, Excel (PNG with the optional ``cairosvg``);
* :mod:`.synthetic` - synthetic scenarios for tests and benchmarks.

Still planned for 0.4.0: drift detection (``netfish drift``). The 0.3.1 contract
classes below (``Endpoint``, ``Node``, ``Link``, ``Topology``, the ``TopologyBuilder``
and ``CrossDeviceRule`` protocols, ``DriftKind`` ...) are kept unchanged for
compatibility; new code should use :mod:`.models`.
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


def __getattr__(name: str) -> Any:  # lazy: keep "import netfish.topology" light
    if name in ("NetworkTopology", "DeviceNode", "TopologyLink", "LinkEnd", "LinkStatus"):
        from . import models

        return getattr(models, name)
    if name == "build_topology":
        from .build import build_topology

        return build_topology
    if name == "validate":
        from .validation import validate

        return validate
    raise AttributeError(name)


__all__ = ["PLANNED_VERSION", "CrossDeviceResult", "CrossDeviceRule", "DriftFinding",
           "DriftKind", "Endpoint", "Link", "LinkKind", "LinkState", "Node", "Topology",
           "TopologyBuilder", "not_available"]  # 0.3.1 contracts; 0.3.2 API: see the docstring

"""Independent device states (0.3.3): access, collection, identity, validation, operation.

They answer different questions and are never derived from each other by guessing:

* **discovery** - was the device observed in the latest evidence?
* **access** - could netfish log in (and if not, why, or did it never try)?
* **collection** - how much was collected?
* **identity** - is it proven which device this is?
* **validation** - what did the cross-device checks say about it?
* **operational** - is there evidence that it is running? A failed login is *not*
  evidence of an outage, so this is never ``DOWN`` because SSH failed.
"""

from __future__ import annotations

from enum import Enum
from typing import Any

from .models import DeviceNode, NetworkTopology


class _S(str, Enum):
    def __str__(self) -> str:
        return str(self.value)


class AccessStatus(_S):
    ACCESSIBLE = "ACCESSIBLE"
    NO_CREDENTIALS = "NO_CREDENTIALS"
    AUTH_FAILED = "AUTH_FAILED"
    CONNECTION_TIMEOUT = "CONNECTION_TIMEOUT"
    CONNECTION_REFUSED = "CONNECTION_REFUSED"
    #: any other connection failure (DNS, unreachable, SSH negotiation); see the reason
    CONNECTION_FAILED = "CONNECTION_FAILED"
    NOT_ATTEMPTED = "NOT_ATTEMPTED"
    OUT_OF_SCOPE = "OUT_OF_SCOPE"
    EXCLUDED_BY_POLICY = "EXCLUDED_BY_POLICY"
    NO_MANAGEMENT_IP = "NO_MANAGEMENT_IP"
    UNSUPPORTED_PLATFORM = "UNSUPPORTED_PLATFORM"


class CollectionStatus(_S):
    COMPLETE = "COMPLETE"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"
    NOT_COLLECTED = "NOT_COLLECTED"


class IdentityStatus(_S):
    VERIFIED = "VERIFIED"
    PARTIALLY_VERIFIED = "PARTIALLY_VERIFIED"
    UNVERIFIED = "UNVERIFIED"
    MISMATCH = "MISMATCH"


class ValidationStatus(_S):
    PASS = "PASS"
    CHANGE = "CHANGE"
    WARNING = "WARNING"
    FAIL = "FAIL"
    EXPECTED = "EXPECTED"
    UNVERIFIED = "UNVERIFIED"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class DiscoveryState(_S):
    #: in the latest evidence
    OBSERVED = "OBSERVED"
    #: a device that used to report it was collected again and no longer reports it
    STALE = "STALE"
    #: nothing that could have seen it was collected in the latest run
    NOT_OBSERVED = "NOT_OBSERVED"
    #: documented by the user
    DOCUMENTED = "DOCUMENTED"


class OperationalStatus(_S):
    #: it answered during the collection
    UP = "UP"
    #: a neighbor heard it over CDP/LLDP
    SEEN = "SEEN"
    UNKNOWN = "UNKNOWN"


_CAPTURE_ACCESS = {
    "SUCCESS": AccessStatus.ACCESSIBLE, "PARTIAL": AccessStatus.ACCESSIBLE,
    "AUTHENTICATION_ERROR": AccessStatus.AUTH_FAILED,
    "TIMEOUT": AccessStatus.CONNECTION_TIMEOUT,
    "DETECTION_ERROR": AccessStatus.UNSUPPORTED_PLATFORM,
    "UNSUPPORTED": AccessStatus.UNSUPPORTED_PLATFORM,
}


def access_from_capture(connect_status: str | None, error: str | None) -> AccessStatus:
    """Access status of a device netfish tried to collect."""
    st = _CAPTURE_ACCESS.get(str(connect_status or ""))
    text = (error or "").lower()
    if st is None or st is AccessStatus.CONNECTION_TIMEOUT:
        if "refused" in text:
            return AccessStatus.CONNECTION_REFUSED
        if st is None and ("timed out" in text or "timeout" in text):
            return AccessStatus.CONNECTION_TIMEOUT
    return st or AccessStatus.CONNECTION_FAILED


def set_access(node: DeviceNode, status: AccessStatus, reason: str | None = None) -> None:
    node.access_status = status.value
    node.access_reason = reason


def _worst_finding(statuses: set[str]) -> str:
    for s in ("FAIL", "WARNING", "CHANGE", "UNVERIFIED", "EXPECTED", "PASS"):
        if s in statuses:
            return s
    return ValidationStatus.NOT_APPLICABLE.value


def apply_validation(topo: NetworkTopology) -> None:
    """Validation status per device from the cross-device assurance.

    ``PASS`` needs a collected device with at least one passed check; a device that
    was not collected is ``UNVERIFIED`` whatever its neighbors say.
    """
    seen: dict[str, set[str]] = {}
    for f in (topo.assurance or {}).get("checks") or []:
        for d in f.get("devices") or []:
            seen.setdefault(d, set()).add(str(f.get("status")))
    for node in topo.nodes.values():
        found = seen.get(node.id, set())
        st = _worst_finding(found)
        unproven = not node.verified and st in ("PASS", "EXPECTED", "NOT_APPLICABLE")
        if unproven or topo.assurance is None:
            st = ValidationStatus.UNVERIFIED.value
        node.validation_status = st


def access_report(topo: NetworkTopology) -> list[dict[str, Any]]:
    return [{"device": n.id, "management_ip": n.management_ip, "category": n.category,
             "access_status": n.access_status, "access_reason": n.access_reason,
             "collection_status": n.collection_status, "identity_status": n.identity_status,
             "operational_status": n.operational_status, "discovery_status": n.discovery_status}
            for n in sorted(topo.nodes.values(), key=lambda n: n.id)]


__all__ = ["AccessStatus", "CollectionStatus", "DiscoveryState", "IdentityStatus",
           "OperationalStatus", "ValidationStatus", "access_from_capture", "access_report",
           "apply_validation", "set_access"]

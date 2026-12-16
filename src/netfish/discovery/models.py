"""Data models of the discovery engine: identity, provenance and results."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any


class Confidence(str, Enum):
    """How much the discovered platform can be trusted (0.3.1).

    HIGH     the device's own identification output confirmed the platform
    MEDIUM   given by the user/inventory or reused from the cache, not contradicted
             but not re-verified in this run
    LOW      SSHDetect pattern match only (no identification output confirmed it)
    UNKNOWN  not identified (errors, ambiguous output)
    """

    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    UNKNOWN = "UNKNOWN"

    def __str__(self) -> str:
        return self.value


class DiscoveryStatus(str, Enum):
    #: platform identified and verified with the device's own output
    SUCCESS = "SUCCESS"
    #: platform reused from a valid cache entry (not re-verified this run)
    CACHED = "CACHED"
    #: platform given by the inventory or --platform (not detected)
    PROVIDED = "PROVIDED"
    #: SSHDetect matched but the verification command could not run
    UNVERIFIED = "UNVERIFIED"
    DETECTION_ERROR = "DETECTION_ERROR"
    CONNECTION_ERROR = "CONNECTION_ERROR"
    AUTHENTICATION_ERROR = "AUTHENTICATION_ERROR"
    TIMEOUT = "TIMEOUT"

    @property
    def ok(self) -> bool:
        return self in (DiscoveryStatus.SUCCESS, DiscoveryStatus.CACHED,
                        DiscoveryStatus.PROVIDED, DiscoveryStatus.UNVERIFIED)

    def __str__(self) -> str:
        return self.value


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


IDENTITY_FIELDS = (
    "hostname", "management_ip", "port", "fqdn", "vendor", "platform", "os_name",
    "model", "family", "software_version", "serial_number", "system_image", "uptime",
    "chassis", "stack_members", "stack_serials", "virtual", "role", "connection_backend",
    "connection_driver",
)


@dataclass
class DeviceIdentity:
    """What the device told us about itself. ``None`` means "not provided"."""

    management_ip: str
    port: int | None = None
    hostname: str | None = None
    fqdn: str | None = None
    vendor: str | None = None
    platform: str | None = None
    os_name: str | None = None
    model: str | None = None
    family: str | None = None
    software_version: str | None = None
    serial_number: str | None = None
    system_image: str | None = None
    uptime: str | None = None
    chassis: str | None = None
    stack_members: int | None = None
    #: 0.3.1: stack member number -> serial number (Catalyst StackWise), when printed
    stack_serials: dict[str, str] | None = None
    #: True/False only with evidence (virtual model names); None when unknown
    virtual: bool | None = None
    #: inferred role, only with evidence; None otherwise
    role: str | None = None
    connection_backend: str | None = None
    connection_driver: str | None = None
    #: field -> where its value came from ("show version", "sshdetect", "inventory"...)
    provenance: dict[str, str] = field(default_factory=dict)

    def set(self, name: str, value: Any, source: str) -> None:
        """Set ``name`` only when the device provided a value (never invent one)."""
        if value is None or value == "":
            return
        setattr(self, name, value)
        self.provenance[name] = source

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DeviceIdentity:
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        known.setdefault("management_ip", "")
        return cls(**known)


@dataclass
class DiscoveryResult:
    """Outcome of discovering one target."""

    name: str
    host: str
    port: int | None = None
    status: DiscoveryStatus = DiscoveryStatus.DETECTION_ERROR
    platform: str | None = None
    driver: str | None = None
    #: "inventory", "user", "pre-snapshot", "cache", "sshdetect", "sshdetect+cli", "cli"
    method: str | None = None
    #: heuristic confidence 0-100 (not a probability)
    score: int | None = None
    alternatives: dict[str, int] = field(default_factory=dict)
    evidence: list[dict[str, str]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    error: str | None = None
    duration: float = 0.0
    timestamp: str = field(default_factory=now)
    identity: DeviceIdentity | None = None
    #: capability name -> state (see :mod:`netfish.capabilities`)
    capabilities: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: command -> raw output collected while discovering (evidence)
    raw: dict[str, str] = field(default_factory=dict)
    #: 0.3.1: the platform was confirmed by the device's identification output
    verified: bool = False

    @property
    def ok(self) -> bool:
        return self.status.ok and self.platform is not None

    @property
    def confidence(self) -> Confidence:
        if not self.ok:
            return Confidence.UNKNOWN
        if self.verified:
            return Confidence.HIGH
        if self.status in (DiscoveryStatus.PROVIDED, DiscoveryStatus.CACHED):
            return Confidence.MEDIUM
        if self.status is DiscoveryStatus.UNVERIFIED:
            return Confidence.LOW
        return Confidence.UNKNOWN

    def summary(self) -> dict[str, Any]:
        """Discovery metadata stored in snapshots (no raw output)."""
        return {"method": self.method, "status": self.status.value, "driver": self.driver,
                "platform": self.platform, "match_score": self.score,
                "confidence": self.confidence.value, "verified": self.verified,
                "alternatives": dict(self.alternatives), "evidence": list(self.evidence),
                "warnings": list(self.warnings), "error": self.error,
                "duration": round(self.duration, 3), "timestamp": self.timestamp}

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "host": self.host, "port": self.port,
                **self.summary(),
                "identity": self.identity.to_dict() if self.identity else None,
                "capabilities": dict(self.capabilities)}


__all__ = ["IDENTITY_FIELDS", "Confidence", "DeviceIdentity", "DiscoveryResult",
           "DiscoveryStatus", "now"]

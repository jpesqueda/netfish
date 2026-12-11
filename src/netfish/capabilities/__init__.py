"""Device Capability Engine (hardware, software and operational capabilities)."""

from .engine import as_states, detect_capabilities
from .hardware import VERIFIED_FAMILIES, family_rule, hardware_family, is_virtual
from .registry import (
    CAPABILITIES,
    NOT_APPLICABLE,
    UNCERTAIN,
    Capability,
    CapabilityState,
)

__all__ = [
    "CAPABILITIES",
    "NOT_APPLICABLE",
    "UNCERTAIN",
    "VERIFIED_FAMILIES",
    "Capability",
    "CapabilityState",
    "as_states",
    "detect_capabilities",
    "family_rule",
    "hardware_family",
    "is_virtual",
]

"""Hardware family detection from the model string the device reports.

Families are derived only from the model (or chassis) text that the device
printed; nothing is assumed from the platform alone. :data:`VERIFIED_FAMILIES`
lists the families backed by fixtures in the test suite. The fixtures are
synthetic outputs written in the documented format of each OS, so they prove the
parsing logic, not compatibility with every real device or software release.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class FamilyRule:
    family: str
    vendor: str
    pattern: re.Pattern[str]
    #: chassis with field-replaceable line cards / supervisors
    modular: bool = False
    #: families that can form a StackWise / VSF stack
    stackable: bool = False
    #: virtual appliance (no physical hardware)
    virtual: bool = False


def _r(family: str, vendor: str, rx: str, **kw: bool) -> FamilyRule:
    return FamilyRule(family, vendor, re.compile(rx, re.IGNORECASE), **kw)


#: first match wins: more specific patterns first
RULES: tuple[FamilyRule, ...] = (
    # virtual platforms
    _r("Catalyst 8000V", "Cisco", r"\bC8000V\b", virtual=True),
    _r("CSR 1000V", "Cisco", r"\bCSR1000V\b", virtual=True),
    _r("Catalyst 9000V", "Cisco", r"\bC9KV\b", virtual=True),
    _r("Nexus 9000v", "Cisco", r"\bN9K-C9300v\b|\bNexus9000 C9300v\b|\bNexus9000v\b",
       virtual=True),
    _r("IOSv", "Cisco", r"\bIOSv\b|\bIOSvL2\b", virtual=True),
    _r("vEOS", "Arista", r"\bvEOS\b|\bcEOS\b", virtual=True),
    _r("BIG-IP Virtual Edition", "F5", r"\bBIG-IP Virtual Edition\b|\bZ100\b", virtual=True),
    _r("FortiGate-VM", "Fortinet", r"\bFortiGate-VM", virtual=True),
    _r("PA-VM", "Palo Alto Networks", r"\bPA-VM\b", virtual=True),
    _r("ASAv", "Cisco", r"\bASAv\d*\b", virtual=True),
    # Cisco Catalyst
    _r("Catalyst 2960", "Cisco", r"\bWS-C2960", stackable=True),
    _r("Catalyst 3650", "Cisco", r"\bWS-C3650", stackable=True),
    _r("Catalyst 3850", "Cisco", r"\bWS-C3850", stackable=True),
    _r("Catalyst 4500", "Cisco", r"\bWS-C45\d\dR?\b|\bWS-C4500X", modular=True),
    _r("Catalyst 6800", "Cisco", r"\bC68\d\d-|\bC6880-X\b", modular=True),
    _r("Catalyst 6500", "Cisco", r"\bWS-C65\d\d", modular=True),
    _r("Catalyst 9200", "Cisco", r"\bC9200", stackable=True),
    _r("Catalyst 9300", "Cisco", r"\bC9300", stackable=True),
    _r("Catalyst 9400", "Cisco", r"\bC94\d\dR?\b", modular=True),
    _r("Catalyst 9500", "Cisco", r"\bC9500"),
    _r("Catalyst 9600", "Cisco", r"\bC96\d\dR?\b", modular=True),
    _r("Catalyst 8000", "Cisco", r"\bC8[2-5]\d\d"),
    # Cisco Nexus (more specific 9300/9500 before the 9000 umbrella)
    _r("Nexus 9300", "Cisco", r"\bN9K-C93\d|\bNexus9000 C93\d"),
    _r("Nexus 9500", "Cisco", r"\bN9K-C95\d\d|\bNexus9000 C95\d\d", modular=True),
    _r("Nexus 9000", "Cisco", r"\bN9K-|\bNexus9000\b"),
    _r("Nexus 7000", "Cisco", r"\bN7K-|\bNexus7000\b|\bNexus 7\d00\b", modular=True),
    _r("Nexus 6000", "Cisco", r"\bN6K-|\bNexus 6\d\d\d\b"),
    _r("Nexus 5000", "Cisco", r"\bN5K-|\bNexus ?5\d\d\d\b"),
    _r("Nexus 3000", "Cisco", r"\bN3K-|\bNexus ?3\d\d\d\b"),
    # Cisco routing
    _r("ISR", "Cisco", r"\bISR\d{4}|\bC11\d\d|\bC1100|\bISR4\d\d\d"),
    _r("ASR 9000", "Cisco", r"\bASR-?9\d\d\d\b", modular=True),
    _r("ASR 1000", "Cisco", r"\bASR100\d", modular=True),
    _r("ASR 900", "Cisco", r"\bASR-?9\d\d\b"),
    _r("NCS", "Cisco", r"\bNCS-?\d+"),
    _r("ASA", "Cisco", r"\bASA ?55\d\d|\bASA\d{4}"),
    _r("Firepower", "Cisco", r"\bFPR-?\d+|\bFirepower\b"),
    # other vendors
    _r("Arista 7000", "Arista", r"\bDCS-7\d{3}"),
    _r("Arista 720", "Arista", r"\bCCS-720"),
    _r("BIG-IP", "F5", r"\bBIG-IP\b"),
    _r("Juniper MX", "Juniper", r"^mx\d+|\bmx\d{2,}\b"),
    _r("Juniper EX", "Juniper", r"^ex\d+|\bex\d{4}"),
    _r("Juniper QFX", "Juniper", r"^qfx\d+|\bqfx\d{4}"),
    _r("Juniper SRX", "Juniper", r"^srx\d+|\bsrx\d{3,4}"),
    _r("FortiGate", "Fortinet", r"\bFortiGate-\d+"),
    _r("Palo Alto PA", "Palo Alto Networks", r"\bPA-\d{3,4}"),
)

#: families exercised by fixtures in tests/fixtures/discovery (synthetic outputs)
VERIFIED_FAMILIES = frozenset({
    "Catalyst 2960", "Catalyst 9300", "Catalyst 9400", "Catalyst 9500", "Nexus 9300",
    "Nexus 9500", "ISR", "Arista 7000", "BIG-IP",
})


def family_rule(model: str | None) -> FamilyRule | None:
    if not model:
        return None
    return next((r for r in RULES if r.pattern.search(model)), None)


def hardware_family(model: str | None) -> str | None:
    """Family of ``model`` (``"C9300-48P"`` -> ``"Catalyst 9300"``), or None if unknown."""
    rule = family_rule(model)
    return rule.family if rule else None


def is_virtual(model: str | None) -> bool | None:
    """True for known virtual platforms, False for known hardware, None when unknown."""
    rule = family_rule(model)
    return None if rule is None else rule.virtual


__all__ = ["RULES", "VERIFIED_FAMILIES", "FamilyRule", "family_rule", "hardware_family",
           "is_virtual"]

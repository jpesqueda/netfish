"""Platform fingerprints from the device's own identification output.

The patterns match the banner lines that each OS prints in its version
command. They are deliberately anchored on vendor/OS names, not on models,
so a new model of a known OS is still recognized. Every match keeps the line
that proved it (the *evidence*).

The match score is a heuristic confidence used to rank candidates, not a
statistical probability.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Fingerprint:
    platform: str
    score: int
    evidence: str
    command: str = ""


@dataclass
class FingerprintResult:
    best: Fingerprint | None = None
    candidates: list[Fingerprint] = field(default_factory=list)

    @property
    def platform(self) -> str | None:
        return self.best.platform if self.best else None

    @property
    def conclusive(self) -> bool:
        """One clear winner: a strong match and no other platform with the same score."""
        if self.best is None or self.best.score < 80:
            return False
        rivals = [c for c in self.candidates
                  if c.platform != self.best.platform and c.score >= self.best.score]
        return not rivals


#: (platform, score, pattern). Order matters only for documentation; all are tried.
_PATTERNS: tuple[tuple[str, int, re.Pattern[str]], ...] = tuple(
    (plat, score, re.compile(rx, re.IGNORECASE | re.MULTILINE)) for plat, score, rx in (
        ("iosxe", 99, r"^.*Cisco IOS[ -]XE Software.*$"),
        ("iosxe", 97, r"^.*Cisco IOS Software.*IOS-XE Software.*$"),
        ("iosxe", 90, r"^.*Cisco IOS Software \[[A-Za-z]+\].*$"),  # 16.x/17.x code names
        ("ios", 95, r"^.*Cisco IOS Software(?!.*IOS[ -]XE)(?! \[).*$"),
        ("ios", 90, r"^.*Cisco Internetwork Operating System Software.*$"),
        ("iosxr", 99, r"^.*Cisco IOS XR Software.*$"),
        ("nxos", 99, r"^.*Cisco Nexus Operating System \(NX-OS\) Software.*$"),
        ("nxos", 95, r"^\s*NXOS: version .*$"),
        ("asa", 99, r"^.*Cisco Adaptive Security Appliance Software Version.*$"),
        ("eos", 99, r"^.*Arista .*$(?:\n.*)*?^Software image version:.*$"),
        ("eos", 90, r"^Arista \S+.*$"),
        ("junos", 99, r"^\s*JUNOS (?:Software Release|OS Kernel|Base OS|.*\[).*$"),
        ("junos", 95, r"^\s*Junos: \S+.*$"),
        ("f5", 99, r"^\s*Product\s+BIG-IP\s*$"),
        ("f5", 90, r"^.*BIG-IP \d+\.\d+.*$"),
        ("fortios", 99, r"^Version: Forti\w+.*$"),
        ("panos", 99, r"^sw-version: .*$(?:\n.*)*?^family: .*$"),
    ))


def fingerprint(output: str, command: str = "") -> FingerprintResult:
    """Platforms that ``output`` points to, best first."""
    found: dict[str, Fingerprint] = {}
    for plat, score, pattern in _PATTERNS:
        m = pattern.search(output)
        if m is None:
            continue
        line = m.group(0).splitlines()[0].strip()[:200]
        if plat not in found or found[plat].score < score:
            found[plat] = Fingerprint(plat, score, line, command)
    if "iosxe" in found and "ios" in found:
        # "Cisco IOS Software, IOS-XE Software" matches both: XE is the specific one
        found.pop("ios")
    cands = sorted(found.values(), key=lambda f: -f.score)
    return FingerprintResult(cands[0] if cands else None, cands)


def ssh_banner_hint(banner: str) -> tuple[str | None, str]:
    """Vendor hint from an SSH server banner (``SSH-2.0-Cisco-1.25``).

    Only a hint: many platforms run OpenSSH. Returns (vendor or None, banner).
    """
    text = banner.strip()
    low = text.lower()
    if "cisco" in low:
        return "Cisco", text
    if "rosssh" in low:
        return "MikroTik", text
    if "huawei" in low or "hua wei" in low:
        return "Huawei", text
    if "fortissh" in low or "forti" in low:
        return "Fortinet", text
    return None, text


__all__ = ["Fingerprint", "FingerprintResult", "fingerprint", "ssh_banner_hint"]

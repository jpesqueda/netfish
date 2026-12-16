"""Parse device uptime strings into seconds (Cisco, NX-OS, EOS styles)."""

from __future__ import annotations

import re

_UNITS = {"year": 365 * 86400, "yr": 365 * 86400, "y": 365 * 86400,
          "week": 7 * 86400, "wk": 7 * 86400, "w": 7 * 86400,
          "day": 86400, "d": 86400, "hour": 3600, "hr": 3600, "h": 3600,
          "minute": 60, "min": 60, "m": 60, "second": 1, "sec": 1, "s": 1}
_PART = re.compile(r"(\d+)\s*(years?|yrs?|y|weeks?|wks?|w|days?|d|hours?|hrs?|h|minutes?|"
                   r"mins?|m|seconds?|secs?|s)(?![a-z])", re.IGNORECASE)
_HMS = re.compile(r"(?:(\d+)\s*days?,?\s*)?(\d+):(\d{2})(?::(\d{2}))?")


def uptime_seconds(text: object) -> int | None:
    """``"12 weeks, 3 days, 4 hours, 15 minutes"`` -> seconds; None when unknown.

    Also ``"12w3d"`` (routing tables), ``"3 day(s), 4 hour(s)"`` (NX-OS) and
    ``"2 days, 04:15:00"`` / ``"04:15:00"`` (EOS, BSD-like).
    """
    if isinstance(text, (int, float)):
        return int(text)
    if not isinstance(text, str) or not text.strip():
        return None
    s = text.replace("(s)", "s")
    total, found = 0, False
    m = _HMS.search(s)
    if m and not _PART.search(s.replace(m.group(0), "")):
        days = int(m.group(1) or 0)
        return days * 86400 + int(m.group(2)) * 3600 + int(m.group(3)) * 60 + int(
            m.group(4) or 0)
    for num, unit in _PART.findall(s):
        u = unit.lower()
        key = next((k for k in sorted(_UNITS, key=len, reverse=True)
                    if u == k or u == k + "s"), None)
        if key is None:
            continue
        total += int(num) * _UNITS[key]
        found = True
    return total if found else None


__all__ = ["uptime_seconds"]

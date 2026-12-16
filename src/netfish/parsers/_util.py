"""Helpers shared by the native parsers (not a parser module: never registered)."""

from __future__ import annotations

import re
from typing import Any

_INT = re.compile(r"^-?\d+$")
_FLOAT = re.compile(r"^-?\d+(?:\.\d+)?$")
SEPARATOR = re.compile(r"^[\s\-=+*_|]+$")


def to_int(value: str | None) -> int | None:
    if value is None:
        return None
    v = value.strip().replace(",", "")
    return int(v) if _INT.match(v) else None


def to_float(value: str | None) -> float | None:
    if value is None:
        return None
    v = value.strip()
    return float(v) if _FLOAT.match(v) else None


def key_of(text: str) -> str:
    """'Output buffers swapped out' -> 'output_buffers_swapped_out'."""
    return re.sub(r"[^a-z0-9]+", "_", text.strip().lower()).strip("_")


def unique_key(table: dict[str, Any], key: str) -> str:
    """``key`` or ``key #2``, ``key #3``... when it is already used."""
    if key not in table:
        return key
    n = 2
    while f"{key} #{n}" in table:
        n += 1
    return f"{key} #{n}"


def expand_vlans(text: str | None, limit: int = 4094) -> list[int] | None:
    """'1-3,10' -> [1, 2, 3, 10]; 'ALL' / 'none' / unparsable -> None."""
    if not text:
        return None
    t = text.strip().lower()
    if t in ("all", "none", "") or not re.fullmatch(r"[\d,\-\s]+", t):
        return None
    out: set[int] = set()
    for part in t.replace(" ", "").split(","):
        if not part:
            continue
        if "-" in part:
            a, _, b = part.partition("-")
            if a.isdigit() and b.isdigit():
                lo, hi = int(a), min(int(b), limit)
                if hi - lo > limit:
                    return None
                out.update(range(lo, hi + 1))
        elif part.isdigit():
            out.add(int(part))
    return sorted(out)


def header_positions(header: str, names: list[str]) -> dict[str, int] | None:
    """Column start of every name in a table header (None if one is missing)."""
    pos: dict[str, int] = {}
    for name in names:
        idx = header.find(name)
        if idx < 0:
            return None
        pos[name] = idx
    return pos


def state_ok(text: str | None) -> bool | None:
    """True / False / None (unknown) for an environment or status word.

    Only words with a clear meaning are classified; anything else is None, so a
    state Netfish does not understand is never reported as healthy.
    """
    if not text:
        return None
    t = text.strip().lower()
    good = ("ok", "good", "green", "normal", "pass", "active", "on", "up", "running")
    bad = ("fail", "faulty", "fault", "bad", "not ok", "red", "critical", "shutdown",
           "alarm", "down", "error", "major", "minor", "warning", "yellow", "amber",
           "no input", "not responding", "power lost")
    if any(t == g or t.startswith(g + " ") for g in good):
        return True
    if any(b in t for b in bad):
        return False
    return None

"""Conservative RAW output normalization for comparisons (0.3.2).

Used only to *compare* RAW evidence when no parser could build a model. The
original RAW output stored in the snapshot is never modified.

Removed by default (artifacts of the CLI session, never device state):

* line endings (``\\r\\n`` / ``\\r`` -> ``\\n``);
* ANSI escape sequences (colours, cursor movement);
* pagination artifacts (``--More--``, ``<--- More --->`` and the backspaces /
  blanks the terminal uses to erase them);
* trailing white space of every line, and blank lines at the start and end;
* the command echo and the device prompt when they are the first or last line.

Nothing else is touched: numbers, internal spaces and other lines are kept.
Extra per-command rules (``{"pattern": regex, "replace": text}``) can be given
by the user, e.g. to mask the time in ``show clock``.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b[()][A-Za-z0-9]|\x1b[=>]")
_MORE = re.compile(r"[ \t]*(?:--\s?More\s?--|<-+\s*More\s*-+>)[ \t]*(?:\x08+[ \t]*\x08*)*",
                   re.IGNORECASE)
_BACKSPACES = re.compile(r"\x08+")
_PROMPT = re.compile(r"^[A-Za-z0-9_.\-()/:@]{1,64}(?:\([A-Za-z0-9\-]+\))?[#>]\s*(?P<rest>.*)$")


def normalize_raw(text: str, *, command: str | None = None,
                  rules: Iterable[Mapping[str, Any]] = ()) -> str:
    out = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    out = _ANSI.sub("", out)
    out = _MORE.sub("", out)
    out = _BACKSPACES.sub("", out)
    lines = [ln.rstrip() for ln in out.split("\n")]
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()
    cmd = " ".join(command.split()).lower() if command else None
    if lines and cmd:
        first = " ".join(lines[0].split()).lower()
        m = _PROMPT.match(lines[0])
        if first == cmd or (m and " ".join(m.group("rest").split()).lower() == cmd):
            lines.pop(0)
    if lines:
        m = _PROMPT.match(lines[-1])
        if m and not m.group("rest"):
            lines.pop()
    while lines and not lines[-1]:
        lines.pop()
    result = "\n".join(lines)
    for rule in rules:
        try:
            result = re.sub(str(rule["pattern"]), str(rule.get("replace", "")), result,
                            flags=re.MULTILINE)
        except (KeyError, re.error):
            continue
    return result


__all__ = ["normalize_raw"]

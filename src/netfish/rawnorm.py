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

Generic normalization keeps numbers and internal spaces. The separate
paired Cisco rules below distinguish known operational telemetry from changes.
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



# Only normalize shapes we recognize exactly; unknown output stays comparable.
_LACP_ROW = re.compile(r"^(?P<port>\S+)\s+(?P<nums>\d+(?:\s+\d+){6})\s*$")
_LACP_GROUP = re.compile(r"^\s*Channel group:\s*(\d+)\s*$", re.I)
_GROUP = re.compile(r"^\s*Group:\s*(\d+)\s*$", re.I)
_PORT = re.compile(r"^\s*Port(?:-channel)?:\s*(\S+)")
_AGE = re.compile(
    r"^(\s*Age of the (?:port in the current state|Port-channel)\s*[:=]\s*)"
    r"(\d+)d:(\d+)h:(\d+)m:(\d+)s\s*$", re.I)
_PARTNER_AGE = re.compile(
    r"^(\s*\S+\s+\S+\s+\d+\s+[0-9a-f.]+\s+)(\d+s)"
    r"(\s+0x[0-9a-f]+\s+0x[0-9a-f]+\s+0x[0-9a-f]+\s+0x[0-9a-f]+\s*)$", re.I)
_LACP_FIELDS = ("lacp_sent", "lacp_received", "marker_sent", "marker_received",
                "marker_response_sent", "marker_response_received", "packet_errors")


def _lacp_rows(lines: list[str]) -> dict[tuple[str, str], tuple[int, list[int]]]:
    rows: dict[tuple[str, str], tuple[int, list[int]]] = {}
    duplicates = set()
    group = None
    for i, line in enumerate(lines):
        g = _LACP_GROUP.match(line)
        if g:
            group = g[1]
            continue
        m = _LACP_ROW.match(line.strip())
        if group is not None and m:
            key = (group, m["port"])
            if key in rows:
                duplicates.add(key)
            rows[key] = (i, [int(n) for n in m["nums"].split()])
    return {k: v for k, v in rows.items() if k not in duplicates}


def _ether_ages(lines: list[str]) -> dict[tuple[str, str, str], tuple[int, int, str]]:
    ages: dict[tuple[str, str, str], tuple[int, int, str]] = {}
    duplicates = set()
    group, port = "", ""
    for i, line in enumerate(lines):
        g, p = _GROUP.match(line), _PORT.match(line)
        if g:
            group, port = g[1], ""
        if p:
            port = p[1]
        m = _AGE.match(line)
        if m and group and port:
            d, h, mins, sec = (int(m[k]) for k in range(2, 6))
            key = (group, port, m[1].strip().lower())
            if key in ages:
                duplicates.add(key)
            ages[key] = (i, d * 86400 + h * 3600 + mins * 60 + sec, m[1])
    return {k: v for k, v in ages.items() if k not in duplicates}


def normalize_raw_pair(before: str, after: str, *, command: str,
                       platform: str = "",
                       rules: Iterable[Mapping[str, Any]] = ()
                       ) -> tuple[str, str, list[dict[str, Any]]]:
    """Comparison-only telemetry normalization. Raw evidence is untouched.

    Ordinary LACP transmit/receive increments do not constitute changes.
    Error counters and decreasing counters remain visible; added/removed rows
    remain comparable. In EtherChannel detail, ignore partner age ticks and
    increasing state ages, but retain state-age resets.
    """
    rules = tuple(rules)
    a = normalize_raw(before, command=command, rules=rules).split("\n")
    b = normalize_raw(after, command=command, rules=rules).split("\n")
    telemetry: list[dict[str, Any]] = []
    cmd = " ".join(command.lower().split())
    if platform.lower() not in {"ios", "iosxe"}:
        return "\n".join(a), "\n".join(b), telemetry
    if cmd == "show lacp counters":
        aa, bb = _lacp_rows(a), _lacp_rows(b)
        for key in aa.keys() & bb.keys():
            i, x = aa[key]
            j, y = bb[key]
            left, right = list(map(str, x)), list(map(str, y))
            for k, (v, w) in enumerate(zip(x, y, strict=True)):
                if v == w:
                    continue
                normal = k < 6 and w >= v
                telemetry.append({"object": f"Group {key[0]} / {key[1]}",
                                  "field": _LACP_FIELDS[k], "pre": v, "post": w,
                                  "delta": w - v, "status": "INFO" if normal else "WARNING",
                                  "note": "normal counter increment" if normal else
                                  "counter reset/decrease" if w < v else "error counter increased"})
                if normal:
                    left[k] = right[k] = "<counter>"
            if left != list(map(str, x)) or right != list(map(str, y)):
                a[i], b[j] = key[1] + " " + " ".join(left), key[1] + " " + " ".join(right)
    elif cmd == "show etherchannel detail":
        for lines in (a, b):
            partner = False
            for i, line in enumerate(lines):
                if "Partner's information:" in line:
                    partner = True
                elif _PORT.match(line) or "Local information:" in line or _GROUP.match(line):
                    partner = False
                if partner:
                    m = _PARTNER_AGE.match(line)
                    if m:
                        lines[i] = m[1] + "<age>" + m[3]
        aa_age, bb_age = _ether_ages(a), _ether_ages(b)
        for age_key in aa_age.keys() & bb_age.keys():
            i, xage, prefix = aa_age[age_key]
            j, yage, prefix_b = bb_age[age_key]
            if xage != yage:
                normal = yage >= xage
                telemetry.append({"object": f"Group {age_key[0]} / {age_key[1]}",
                                  "field": age_key[2], "pre": xage, "post": yage,
                                  "delta": yage - xage, "status": "INFO" if normal else "WARNING",
                                  "note": ("elapsed state time" if normal else
                                           "state age decreased")})
                if normal:
                    a[i], b[j] = prefix + "<age>", prefix_b + "<age>"
    return "\n".join(a), "\n".join(b), sorted(telemetry,
                                               key=lambda r: (r["object"], r["field"]))


__all__ = ["normalize_raw", "normalize_raw_pair"]

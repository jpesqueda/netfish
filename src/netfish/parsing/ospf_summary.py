"""Strict IOS OSPF database summary model, rebuilt from saved RAW evidence.

The NTC summary may omit LSA type, sequence and checksum. Never identify
an LSA by its changing age, or silently discard an unrecognized row.
"""
from __future__ import annotations

import re
from typing import Any

_HEADER = re.compile(r"OSPF Router with ID \(([^)]+)\) \(Process ID (\d+)\)", re.I)
_SECTION = re.compile(
    r"((?:Router|Net|Network|Summary Net|Summary ASB|Type-5 AS External|"
    r"Type-7 AS External|AS External|Opaque Area|Opaque Link|Opaque AS) Link States)"
    r"(?: \(Area ([^)]+)\))?", re.I)
_COLUMNS = re.compile(
    r"Link ID ADV Router Age Seq# Checksum(?: (Link count|Tag|Route Tag))?", re.I)
_ROW = re.compile(
    r"(\d{1,3}(?:\.\d{1,3}){3}) (\d{1,3}(?:\.\d{1,3}){3}) "
    r"(\d+) (0x[0-9a-f]+) (0x[0-9a-f]+)(?: (\d+))?", re.I)


def parse_ospf_summary(text: str) -> dict[str, dict[str, Any]] | None:
    """Return complete recognized summary rows, or None for an unknown format."""
    objects: dict[str, dict[str, Any]] = {}
    router = process = section = area = ""
    column: str | None = None
    saw_columns = False
    for raw in text.splitlines():
        line = " ".join(raw.split())
        if not line:
            continue
        if m := _HEADER.fullmatch(line):
            router, process = m.groups()
            section = area = ""
            saw_columns = False
        elif m := _SECTION.fullmatch(line):
            if not router:
                return None
            section, area = m[1].lower(), m[2] or "AS"
            saw_columns = False
        elif m := _COLUMNS.fullmatch(line):
            if not section:
                return None
            column = m[1]
            saw_columns = True
        elif m := _ROW.fullmatch(line):
            if not saw_columns or bool(column) != (m[6] is not None):
                return None
            link, adv = m[1], m[2]
            key = f"{router} | {process} | {area} | {section} | {link} | {adv}"
            if key in objects:
                return None
            age = int(m[3])
            if age > 3600:
                return None
            obj: dict[str, Any] = {
                "router_id": router, "process_id": process, "area": area,
                "lsa_type": section, "link_id": link, "adv_router": adv,
                "age": age, "maxage": age == 3600,
                "sequence": m[4].lower(), "checksum": m[5].lower(),
            }
            if column:
                obj[column.lower().replace(" ", "_")] = int(m[6])
            objects[key] = obj
        else:
            # Unknown rows and detailed LSA output cannot be validated by this model.
            return None
    return objects if objects else None

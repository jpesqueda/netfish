"""Hierarchical running-configuration parser and comparison (0.3.2).

``show running-config`` is a special case: it is always kept as RAW evidence
(the configuration backup), and this module adds a *structural* view of it for
comparisons. A configuration does not need to be fully modelled to be backed up
or compared: every line belongs to exactly one section.

* Indentation defines the hierarchy (IOS / IOS-XE / NX-OS / EOS style).
* Sections are classified: ``global``, ``interface``, ``vlan``, ``routing``
  (``router ...``), ``acl`` (named ``ip access-list`` and numbered
  ``access-list N``), ``route-map``, ``prefix-list``, ``line``, ``aaa`` and
  ``other`` blocks.
* Order is preserved where it has operational meaning (ACL entries, route-map
  sequences, prefix-list entries): those sections are compared as sequences;
  the others as sets of lines.
* Secrets are masked with :func:`netfish.redaction.redact` before anything is
  stored or compared; volatile header lines (``Building configuration``,
  ``! Last configuration change at ...``) are ignored.
"""

from __future__ import annotations

import difflib
import fnmatch
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

ORDERED_KINDS = frozenset({"acl", "route-map", "prefix-list", "other"})
VOLATILE = ("Building configuration*", "Current configuration :*",
            "! Last configuration change at*", "! NVRAM config last updated at*",
            "! No configuration change since last restart*", "!Time:*",
            "!Running configuration last done at:*", "!Command: show running-config*",
            "! Command: show running-config*", "ntp clock-period *", "! device: *")


@dataclass
class Section:
    key: str
    kind: str
    lines: list[str] = field(default_factory=list)

    @property
    def ordered(self) -> bool:
        return self.kind in ORDERED_KINDS

    def to_dict(self) -> dict[str, Any]:
        return {"key": self.key, "kind": self.kind, "ordered": self.ordered,
                "lines": list(self.lines)}


def _kind(head: str) -> str:
    h = head.lower()
    if h.startswith("interface "):
        return "interface"
    if h.startswith("vlan "):
        return "vlan"
    if h.startswith(("router ", "address-family ")):
        return "routing"
    if h.startswith(("ip access-list ", "ipv6 access-list ", "mac access-list ",
                     "access-list ", "ip access-list")):
        return "acl"
    if h.startswith("route-map "):
        return "route-map"
    if h.startswith(("ip prefix-list ", "ipv6 prefix-list ")):
        return "prefix-list"
    if h.startswith("line "):
        return "line"
    if h.startswith("aaa "):
        return "aaa"
    return "other"


def _flat_group(line: str) -> tuple[str, str] | None:
    """Top-level lines that belong to a named group (numbered ACLs, prefix lists)."""
    m = re.match(r"^(access-list\s+\S+)\s", line)
    if m:
        return m.group(1), "acl"
    m = re.match(r"^((?:ip|ipv6)\s+prefix-list\s+\S+)\s", line)
    if m:
        return m.group(1), "prefix-list"
    if line.startswith("aaa "):
        return "aaa", "aaa"
    return None


def parse_config(text: str, *, redact_secrets: bool = True) -> dict[str, Section]:
    """Split a configuration into sections (ordered by first appearance)."""
    from .redaction import redact

    body = redact(text) if redact_secrets else text
    sections: dict[str, Section] = {}
    current: Section | None = None
    parents: list[tuple[int, str]] = []
    for raw in body.replace("\r", "").splitlines():
        line = raw.rstrip()
        stripped = line.strip()
        if not stripped or stripped == "end":
            continue
        if stripped == "!":
            if not line[:1].isspace():
                current = None  # a top-level "!" closes the block
                parents.clear()
            continue
        if any(fnmatch.fnmatchcase(line.strip(), p) for p in VOLATILE):
            continue
        indented = line[:1].isspace()
        if indented and current is not None:
            depth = len(line.expandtabs(8)) - len(line.expandtabs(8).lstrip())
            while parents and parents[-1][0] >= depth:
                parents.pop()
            # Keep ancestry, so moving a neighbor between address families
            # cannot be mistaken for reordering independent lines.
            current.lines.append(" > ".join([*(x[1] for x in parents), stripped]))
            parents.append((depth, stripped))
            continue
        if indented:  # orphan indented line: keep it in the global section
            sections.setdefault("global", Section("global", "global")).lines.append(
                line.strip())
            continue
        parents.clear()
        head = line.strip()
        grp = _flat_group(head)
        if grp is not None:
            key, kind = grp
            sec = sections.setdefault(key, Section(key, kind))
            sec.lines.append(head)
            current = None
            continue
        if head.lower().startswith("route-map "):
            name = " ".join(head.split()[:2])  # entries of one route-map, in order
            sec = sections.setdefault(name, Section(name, "route-map"))
            sec.lines.append(head)
            current = sec
            parents.append((0, head))
            continue
        kind = _kind(head)
        if kind == "other":
            # a block only when indented lines follow; decided lazily
            sec = sections.setdefault(head, Section(head, "other"))
            current = sec
            continue
        sec = sections.setdefault(head, Section(head, kind))
        current = sec
    # one-line "other" sections are global settings
    out: dict[str, Section] = {}
    glob = sections.pop("global", None) or Section("global", "global")
    for key, sec in sections.items():
        if sec.kind == "other" and not sec.lines:
            glob.lines.append(key)
        else:
            out[key] = sec
    if glob.lines:
        out = {"global": glob, **out}
    return out


@dataclass
class SectionDiff:
    key: str
    kind: str
    change: str  # added | removed | modified
    removed: list[str] = field(default_factory=list)
    added: list[str] = field(default_factory=list)
    reordered: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {"key": self.key, "kind": self.kind, "change": self.change,
                "removed": list(self.removed), "added": list(self.added),
                "reordered": self.reordered}


def compare_config(before: str, after: str, *, ignore: Iterable[str] = ()
                   ) -> list[SectionDiff]:
    """Section-level differences between two configurations (secrets masked)."""
    from .redaction import redact

    # Compare original values privately; mask only emitted differences.
    a, b = parse_config(before, redact_secrets=False), parse_config(after, redact_secrets=False)
    pats = tuple(ignore)

    def keep(lines: list[str]) -> list[str]:
        return [ln for ln in lines if not any(fnmatch.fnmatchcase(ln, p) for p in pats)]

    diffs: list[SectionDiff] = []
    for key in list(dict.fromkeys([*a, *b])):
        sa, sb = a.get(key), b.get(key)
        if sa is None and sb is not None:
            diffs.append(SectionDiff(key, sb.kind, "added", added=keep(sb.lines)))
            continue
        if sb is None and sa is not None:
            diffs.append(SectionDiff(key, sa.kind, "removed", removed=keep(sa.lines)))
            continue
        assert sa is not None and sb is not None
        la, lb = keep(sa.lines), keep(sb.lines)
        if sa.ordered:
            if la == lb:
                continue
            d = SectionDiff(key, sa.kind, "modified")
            for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, la, lb,
                                                               autojunk=False).get_opcodes():
                if tag in ("delete", "replace"):
                    d.removed.extend(la[i1:i2])
                if tag in ("insert", "replace"):
                    d.added.extend(lb[j1:j2])
            d.reordered = sorted(la) == sorted(lb)
            diffs.append(d)
        else:
            rem = list((Counter(la) - Counter(lb)).elements())
            add = list((Counter(lb) - Counter(la)).elements())
            if rem or add:
                diffs.append(SectionDiff(key, sa.kind, "modified", removed=rem, added=add))
    for d in diffs:
        d.key = redact(d.key)
        # A nested line is redacted component-wise to catch anchored key rules.
        def mask(line: str) -> str:
            return " > ".join(redact(" " + part).strip() for part in line.split(" > "))
        d.removed = [mask(ln) for ln in d.removed]
        d.added = [mask(ln) for ln in d.added]
    return diffs


__all__ = ["ORDERED_KINDS", "Section", "SectionDiff", "compare_config", "parse_config"]

"""Selective discovery (0.3.3): which discovered neighbors netfish logs in to.

:func:`pick` is the terminal menu, :func:`from_options` the non-interactive version
(``--select``, ``--select-category``, ``--select-family``, ``--select-all``). Both return
device names; :class:`~netfish.topology.discovery.DiscoveryPolicy` still has the last word.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping

from .classify import category_label, category_slug, slug
from .discovery import Decision
from .filters import field_matches
from .models import NetworkTopology


class Cancelled(Exception):
    """The user left the selection menu."""


def _groups(topo: NetworkTopology, ids: Iterable[str], attr: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for i in ids:
        out.setdefault(str(getattr(topo.nodes[i], attr) or "unknown"), []).append(i)
    return dict(sorted(out.items(), key=lambda kv: (-len(kv[1]), kv[0])))


def parse_ids(text: str, count: int) -> list[int]:
    """``"1,3-5"`` -> ``[1, 3, 4, 5]``; raises ``ValueError`` outside ``1..count``."""
    out: list[int] = []
    for part in text.replace(" ", ",").split(","):
        if not part:
            continue
        first, dash, last = part.partition("-")
        if not first.isdigit() or (dash and not last.isdigit()):
            raise ValueError(f"{part!r} is not a number or a range")
        a, b = int(first), int(last) if dash else int(first)
        if not 1 <= a <= b <= count:
            raise ValueError(f"{part!r} is outside 1-{count}")
        out += range(a, b + 1)
    return list(dict.fromkeys(out))


def from_options(names: Iterable[str] = (), categories: Iterable[str] = (),
                 families: Iterable[str] = (), everything: bool = False
                 ) -> Callable[[NetworkTopology, Mapping[str, Decision]], list[str]]:
    wanted, cats, fams = list(names), list(categories), list(families)

    def select(topo: NetworkTopology, decisions: Mapping[str, Decision]) -> list[str]:
        out = []
        for i, dec in sorted(decisions.items()):
            node = topo.nodes[i]
            by_name = any(w in (i, node.hostname, node.management_ip) or
                          field_matches(node, "hostname", w) for w in wanted)
            if by_name or (dec.collect and (
                    everything or any(field_matches(node, "category", c) for c in cats)
                    or any(field_matches(node, "family", f) for f in fams))):
                out.append(i)
        return out

    return select


MENU = """
Select the devices netfish may log in to (read-only):
  [1] All authorized devices
  [2] Individual devices
  [3] By category
  [4] By family
  [5] Exclude devices from the selection
  [6] Continue without SSH
  [C] Connect to the selection
  [Q] Return"""


def pick(topo: NetworkTopology, decisions: Mapping[str, Decision], *,
         ask: Callable[[str], str] = input, say: Callable[[str], None] = print,
         table: Callable[..., None] | None = None) -> list[str]:
    """The interactive menu; raises :class:`Cancelled` with [Q]."""
    from ..cli import _table

    ids = sorted(decisions, key=lambda i: (topo.nodes[i].category, i))
    if not ids:
        say("No neighbors were discovered.")
        return []
    show = table or _table
    show(("ID", "Hostname", "IP Address", "Category", "Family", "Access"),
         [(str(n), topo.nodes[i].hostname, topo.nodes[i].management_ip or "-",
           category_label(topo.nodes[i].category), topo.nodes[i].family or "-",
           "authorized" if decisions[i].collect else decisions[i].reason)
          for n, i in enumerate(ids, 1)])
    allowed = [i for i in ids if decisions[i].collect]
    chosen: list[str] = []

    def add(found: Iterable[str]) -> None:
        for i in found:
            if not decisions[i].collect:
                say(f"  {i}: {decisions[i].reason}")
            elif i not in chosen:
                chosen.append(i)

    def group(attr: str, norm: Callable[[object], str]) -> None:
        groups = _groups(topo, allowed, attr)
        names = list(groups)
        for n, g in enumerate(names, 1):
            text = category_label(g, True) if attr == "category" else g
            say(f"  [{n}] {text} ({len(groups[g])})")
        reply = ask("  Numbers or names: ").strip()
        try:
            picked = [names[n - 1] for n in parse_ids(reply, len(names))]
        except ValueError:
            wanted = {norm(x.strip()) for x in reply.split(",") if x.strip()}
            picked = [g for g in names if norm(g) in wanted]
            if not picked:
                say("  nothing matches")
        for g in picked:
            add(groups[g])

    while True:
        say(MENU)
        say(f"Selected: {len(chosen)} of {len(allowed)} authorized")
        key = ask("Option: ").strip().lower()
        if key == "q":
            raise Cancelled
        if key == "6":
            return []
        if key == "c":
            if chosen:
                return chosen
            say("  nothing selected")
        elif key == "1":
            add(allowed)
        elif key in ("2", "5"):
            try:
                found = [ids[n - 1] for n in parse_ids(ask("  IDs (e.g. 1,3-5): "), len(ids))]
            except ValueError as exc:
                say(f"  {exc}")
                continue
            if key == "2":
                add(found)
            else:
                chosen = [i for i in chosen if i not in found]
        elif key == "3":
            group("category", category_slug)
        elif key == "4":
            group("family", slug)
        else:
            say("  unknown option")


__all__ = ["Cancelled", "from_options", "parse_ids", "pick"]

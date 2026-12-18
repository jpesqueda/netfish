"""Statuses of the semantic comparison (0.3.1)."""

from __future__ import annotations

from collections.abc import Iterable
from enum import Enum


class SemanticStatus(str, Enum):
    """Result of comparing one object, feature, device or activity.

    PASS            compared with evidence on both sides; nothing relevant changed
    EXPECTED        (0.3.2) changed, and every change matches an expected-change rule
    CHANGE          something changed that is not a degradation by itself
    WARNING         a change that needs a human look (root bridge moved, client
                    counts dropped beyond the threshold, a device reloaded...)
    FAIL            degradation (interface down, neighbor lost, PSU failed...)
    UNVERIFIED      not enough evidence to decide (missing on one side, counter
                    reset, parser could not build the model...)
    NOT_APPLICABLE  nothing to compare here (feature absent on both sides)
    """

    PASS = "PASS"
    EXPECTED = "EXPECTED"
    CHANGE = "CHANGE"
    WARNING = "WARNING"
    FAIL = "FAIL"
    UNVERIFIED = "UNVERIFIED"
    NOT_APPLICABLE = "NOT_APPLICABLE"

    def __str__(self) -> str:
        return self.value

    @property
    def rank(self) -> int:
        return _RANK[self]


#: roll-up order: the worst status wins. UNVERIFIED ranks above WARNING and
#: CHANGE so that missing evidence can never be hidden behind a PASS.
_RANK = {SemanticStatus.NOT_APPLICABLE: 0, SemanticStatus.PASS: 1,
         SemanticStatus.EXPECTED: 2, SemanticStatus.CHANGE: 3, SemanticStatus.WARNING: 4,
         SemanticStatus.UNVERIFIED: 5, SemanticStatus.FAIL: 6}


def worst(statuses: Iterable[SemanticStatus],
          default: SemanticStatus = SemanticStatus.NOT_APPLICABLE) -> SemanticStatus:
    out = default
    for s in statuses:
        if s.rank > out.rank:
            out = s
    return out


__all__ = ["SemanticStatus", "worst"]

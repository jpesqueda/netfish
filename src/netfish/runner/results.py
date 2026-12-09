"""Resultados de ejecución y su agregación."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class Result(str, Enum):
    PASSED = "passed"
    SKIPPED = "skipped"
    BLOCKED = "blocked"
    FAILED = "failed"
    ERRORED = "errored"

    @property
    def rank(self) -> int:
        return _RANK[self]

    @property
    def ok(self) -> bool:
        return self in (Result.PASSED, Result.SKIPPED)

    def __str__(self) -> str:
        return self.value.upper()


_RANK = {Result.PASSED: 0, Result.SKIPPED: 1, Result.BLOCKED: 2, Result.FAILED: 3,
         Result.ERRORED: 4}


def rollup(results: list[Result]) -> Result:
    """Peor resultado; si todo se saltó -> SKIPPED; vacío -> PASSED."""
    relevant = [r for r in results if r is not Result.SKIPPED]
    if not relevant:
        return Result.SKIPPED if results else Result.PASSED
    return max(relevant, key=lambda r: r.rank)


@dataclass
class SectionResult:
    name: str
    kind: str  # script | common_setup | testcase | common_cleanup | setup | test | cleanup | step
    result: Result = Result.PASSED
    reason: str = ""
    duration: float = 0.0
    children: list[SectionResult] = field(default_factory=list)
    logs: list[str] = field(default_factory=list)
    parameters: dict[str, Any] = field(default_factory=dict)

    @property
    def uid(self) -> str:
        return self.name

    def walk(self) -> Any:
        yield self
        for c in self.children:
            yield from c.walk()

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            "result": self.result.value,
            "reason": self.reason,
            "duration": round(self.duration, 3),
            "parameters": {k: repr(v) for k, v in self.parameters.items()},
            "logs": self.logs,
            "children": [c.to_dict() for c in self.children],
        }

    def summary(self) -> dict[str, int]:
        """Cuenta resultados a nivel de testcase (y common setup/cleanup)."""
        counts = {r.value: 0 for r in Result}
        for sec in self.walk():
            if sec.kind in ("common_setup", "testcase", "common_cleanup"):
                counts[sec.result.value] += 1
        counts["total"] = sum(counts[r.value] for r in Result)
        return counts

"""Validation coverage: how many rules were really evaluated, and why the rest were not.

Every rule of a rule set ends in exactly one bucket::

    total = executed + skipped + unmatched + unsupported + missing_data
    executed = passed + failed

Definitions (per rule, over every device and object it applies to):

``unmatched``
    The rule applies to no device: no device name matches ``devices``
    (``DEVICE_NOT_FOUND``) or none of them is on ``platforms``
    (``PLATFORM_NOT_MATCHED``).
``failed``
    At least one object was evaluated and failed (``FAIL``). A known failure
    is reported even when other devices had missing data.
``missing_data``
    Otherwise, at least one device or object could not be evaluated because
    data was missing (``PARTIAL``/``ERROR``: feature not collected, field
    absent, no object matched...).
``unsupported``
    Otherwise, the feature is unsupported on the platform (``UNSUPPORTED``).
``passed``
    Otherwise, at least one object was evaluated (``PASS``, ``WARNING``,
    ``EXPECTED``).
``skipped``
    Everything else: only ``SKIP`` results (optional rules or objects).

A rule that found data and was evaluated counts as *executed* whatever its
result. *Required coverage* is ``executed required rules / required rules``
(100% when there are no required rules); optional rules never lower it.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Any

from ..status import ResultStatus

if TYPE_CHECKING:
    from .engine import CheckResult
    from .schema import RuleSet

R = ResultStatus


class Reason(str, Enum):
    """Why a check could not be evaluated (``CheckResult.reason``)."""

    RULE_NOT_MATCHED = "RULE_NOT_MATCHED"
    DEVICE_NOT_FOUND = "DEVICE_NOT_FOUND"
    PLATFORM_NOT_MATCHED = "PLATFORM_NOT_MATCHED"
    OBJECT_NOT_MATCHED = "OBJECT_NOT_MATCHED"
    REQUIRED_DATA_MISSING = "REQUIRED_DATA_MISSING"
    FEATURE_NOT_COLLECTED = "FEATURE_NOT_COLLECTED"
    FEATURE_NOT_SUPPORTED = "FEATURE_NOT_SUPPORTED"
    INSUFFICIENT_COVERAGE = "INSUFFICIENT_COVERAGE"

    def __str__(self) -> str:
        return self.value


_UNMATCHED = {Reason.DEVICE_NOT_FOUND.value, Reason.PLATFORM_NOT_MATCHED.value,
              Reason.RULE_NOT_MATCHED.value}
_EVALUATED_OK = {R.PASS, R.WARNING, R.EXPECTED, R.CHANGE}
_GAPS = {R.PARTIAL, R.ERROR}


@dataclass
class RuleCoverage:
    rule_id: int
    name: str
    feature: str
    required: bool
    bucket: str  # passed, failed, skipped, unmatched, unsupported, missing_data
    devices: int = 0
    reasons: list[str] = field(default_factory=list)

    @property
    def executed(self) -> bool:
        return self.bucket in ("passed", "failed")

    def to_dict(self) -> dict[str, Any]:
        return {"rule_id": self.rule_id, "name": self.name, "feature": self.feature,
                "required": self.required, "bucket": self.bucket, "executed": self.executed,
                "devices": self.devices, "reasons": list(self.reasons)}


@dataclass
class ValidationCoverage:
    rules: list[RuleCoverage] = field(default_factory=list)

    def _count(self, *buckets: str, required: bool | None = None) -> int:
        return sum(1 for r in self.rules if r.bucket in buckets
                   and (required is None or r.required is required))

    @property
    def total(self) -> int:
        return len(self.rules)

    @property
    def required(self) -> int:
        return sum(1 for r in self.rules if r.required)

    @property
    def optional(self) -> int:
        return self.total - self.required

    @property
    def executed(self) -> int:
        return self._count("passed", "failed")

    @property
    def matched(self) -> int:
        return self.total - self.unmatched

    @property
    def passed(self) -> int:
        return self._count("passed")

    @property
    def failed(self) -> int:
        return self._count("failed")

    @property
    def skipped(self) -> int:
        return self._count("skipped")

    @property
    def unmatched(self) -> int:
        return self._count("unmatched")

    @property
    def unsupported(self) -> int:
        return self._count("unsupported")

    @property
    def missing_data(self) -> int:
        return self._count("missing_data")

    @property
    def required_coverage(self) -> float:
        """Percent of required rules that were executed (100.0 with none)."""
        if not self.required:
            return 100.0
        return 100.0 * self._count("passed", "failed", required=True) / self.required

    def below(self, minimum: float | None) -> bool:
        return minimum is not None and self.required_coverage + 1e-9 < minimum

    def reasons(self) -> dict[str, int]:
        return dict(Counter(reason for r in self.rules for reason in r.reasons))

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_rules": self.total, "required_rules": self.required,
            "optional_rules": self.optional, "matched": self.matched,
            "executed": self.executed, "passed": self.passed, "failed": self.failed,
            "skipped": self.skipped, "unmatched": self.unmatched,
            "unsupported": self.unsupported, "missing_data": self.missing_data,
            "required_coverage": round(self.required_coverage, 2),
            "reasons": self.reasons(),
            "rules": [r.to_dict() for r in self.rules],
        }

    def render(self, overall: ResultStatus | None = None) -> str:
        rule = "=" * 68
        rows = [("Total rules", self.total), ("Required rules", self.required),
                ("Optional rules", self.optional), None,
                ("Executed", self.executed), ("Passed", self.passed),
                ("Failed", self.failed), ("Skipped", self.skipped),
                ("Unmatched", self.unmatched), ("Unsupported", self.unsupported),
                ("Missing data", self.missing_data), None,
                ("Required coverage", f"{self.required_coverage:.2f}%")]
        if overall is not None:
            rows += [None, ("Overall status", overall.value)]
        lines = [rule, "VALIDATION COVERAGE".center(68), rule, ""]
        for row in rows:
            lines.append("" if row is None else f"    {row[0]:<20} : {row[1]}")
        lines.append(rule)
        return "\n".join(lines)


def _bucket(results: list[CheckResult]) -> str:
    statuses = {r.status for r in results}
    if any(r.reason in _UNMATCHED for r in results):
        return "unmatched"
    if R.FAIL in statuses:
        return "failed"
    if statuses & _GAPS:
        return "missing_data"
    if R.UNSUPPORTED in statuses:
        return "unsupported"
    if statuses & _EVALUATED_OK:
        return "passed"
    return "skipped"


def compute_coverage(rules: RuleSet, results: Iterable[CheckResult]) -> ValidationCoverage:
    """Coverage of ``rules`` from the results of :func:`~netfish.validation.evaluate_rules`."""
    by_rule: dict[int, list[CheckResult]] = {}
    for r in results:
        if r.rule_id is not None and r.source == "rule":
            by_rule.setdefault(r.rule_id, []).append(r)
    cov = ValidationCoverage()
    for idx, rule in enumerate(rules.rules):
        res = by_rule.get(idx, [])
        bucket = _bucket(res) if res else "unmatched"
        reasons = sorted({r.reason for r in res if r.reason})
        if not res:
            reasons = [Reason.RULE_NOT_MATCHED.value]
        devices = len({r.device for r in res if r.reason not in _UNMATCHED})
        cov.rules.append(RuleCoverage(idx, rule.name, rule.feature, not rule.optional,
                                      bucket, devices, reasons))
    return cov


__all__ = ["Reason", "RuleCoverage", "ValidationCoverage", "compute_coverage"]

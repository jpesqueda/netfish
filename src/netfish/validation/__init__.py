"""Declarative validation: YAML rules, expected changes and their results."""

from .coverage import Reason, RuleCoverage, ValidationCoverage, compute_coverage
from .engine import (
    CheckResult,
    ValidationReport,
    classify_changes,
    evaluate_rules,
    expand,
    get_path,
    validate,
)
from .operators import OPERATORS
from .schema import (
    Expectation,
    ExpectedChanges,
    Policy,
    Rule,
    RuleSet,
    ValidationConfigError,
    load_expected,
    load_rules,
    parse_path,
)

__all__ = [
    "Reason",
    "RuleCoverage",
    "ValidationCoverage",
    "compute_coverage",
    "OPERATORS",
    "CheckResult",
    "Expectation",
    "ExpectedChanges",
    "Policy",
    "Rule",
    "RuleSet",
    "ValidationConfigError",
    "ValidationReport",
    "classify_changes",
    "evaluate_rules",
    "expand",
    "get_path",
    "load_expected",
    "load_rules",
    "parse_path",
    "validate",
]

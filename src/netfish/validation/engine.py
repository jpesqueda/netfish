"""Validation engine: declarative rules + expected changes over snapshots.

::

    from netfish.validation import validate, load_rules, load_expected

    report = validate(post, pre=pre, rules=load_rules("rules.yaml"),
                      expected=load_expected("expected.yaml")[1])
    print(report)              # one line per check, then the summary
    report.status              # PASS / EXPECTED / CHANGE / WARNING / FAIL / ERROR / PARTIAL ...
    report.exit_code           # see docs/exit-codes.md

Nothing is PASS unless it was verified: a rule whose data was not captured is
``PARTIAL`` (or ``ERROR`` when the device was unreachable), an expected change
that did not happen is ``FAIL``, and an unexpected change is ``CHANGE`` (or
``FAIL``, per the rules' policy).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from typing import TYPE_CHECKING, Any

from ..diff import Change
from ..status import CaptureStatus, ExitCode, ResultStatus, worst_exit
from .coverage import Reason, ValidationCoverage, compute_coverage
from .operators import MISSING, OPERATORS, Params
from .schema import Expectation, PathSpec, Policy, Rule, RuleSet

if TYPE_CHECKING:
    from ..snapshot import ComparisonReport, DeviceCapture, Snapshot

R = ResultStatus


@dataclass
class CheckResult:
    """Outcome of one check on one object of one device."""

    device: str
    feature: str
    check: str
    status: ResultStatus
    path: str = ""
    pre: Any = None
    post: Any = None
    expected: Any = None
    message: str = ""
    #: "rule", "expected", "change", "collection", "coverage"
    source: str = "rule"
    #: machine-readable reason when the check could not be evaluated
    #: (see :class:`~netfish.validation.coverage.Reason`)
    reason: str | None = None
    #: index of the rule in its rule set (rule results only)
    rule_id: int | None = None

    def to_dict(self) -> dict[str, Any]:
        out = {"device": self.device, "feature": self.feature, "check": self.check,
               "status": self.status.value, "path": self.path, "pre": _jsonable(self.pre),
               "post": _jsonable(self.post), "expected": _jsonable(self.expected),
               "message": self.message, "source": self.source}
        if self.reason:
            out["reason"] = self.reason
        if self.rule_id is not None:
            out["rule_id"] = self.rule_id
        return out


def _jsonable(value: Any) -> Any:
    return None if value is MISSING else value


_EXIT: dict[ResultStatus, ExitCode] = {
    R.PASS: ExitCode.OK, R.SKIP: ExitCode.OK, R.EXPECTED: ExitCode.OK,
    R.WARNING: ExitCode.OK, R.CHANGE: ExitCode.FAILED, R.FAIL: ExitCode.FAILED,
    R.PARTIAL: ExitCode.INCOMPLETE, R.UNSUPPORTED: ExitCode.INCOMPLETE,
    R.ERROR: ExitCode.COLLECTION_FAILED,
}


#: statuses that mean "this check was actually evaluated against data"
EVALUATED = frozenset({R.PASS, R.EXPECTED, R.CHANGE, R.WARNING, R.FAIL})


@dataclass
class ValidationReport:
    results: list[CheckResult] = field(default_factory=list)
    change_id: str | None = None
    #: WARNING counts as a failure (exit 1) when strict
    strict: bool = False
    #: rule coverage (None when no rule set was given)
    coverage: ValidationCoverage | None = None

    @property
    def verified(self) -> bool:
        """True when at least one check was evaluated against real data."""
        return any(r.status in EVALUATED for r in self.results)

    @property
    def status(self) -> ResultStatus:
        if not self.results or not self.verified:
            # nothing was verified: no checks, or every check skipped / unsupported
            worst = R.worst(r.status for r in self.results)
            return worst if worst.severity > R.PARTIAL.severity else R.PARTIAL
        return R.worst(r.status for r in self.results)

    @property
    def exit_code(self) -> ExitCode:
        if not self.results or not self.verified:
            worst = worst_exit(*(_EXIT[r.status] for r in self.results))
            return worst_exit(worst, ExitCode.INCOMPLETE)
        codes = [_EXIT[r.status] for r in self.results]
        if self.strict and any(r.status is R.WARNING for r in self.results):
            codes.append(ExitCode.FAILED)
        return worst_exit(*codes)

    def counts(self) -> dict[str, int]:
        out = {s.value: 0 for s in ResultStatus}
        for r in self.results:
            out[r.status.value] += 1
        return out

    def by_status(self, *statuses: ResultStatus) -> list[CheckResult]:
        return [r for r in self.results if r.status in statuses]

    def __str__(self) -> str:
        rows = [("Device", "Feature", "Check", "Result", "Detail")]
        for r in sorted(self.results, key=lambda r: (r.device, r.feature, -r.status.severity)):
            detail = r.message if not r.path else f"{r.path}: {r.message}"
            rows.append((r.device, r.feature, r.check, r.status.value, detail[:100]))
        widths = [max(len(row[i]) for row in rows) for i in range(4)]
        lines = []
        for i, row in enumerate(rows):
            lines.append("  ".join(c.ljust(w) for c, w in zip(row[:4], widths, strict=True))
                         + "  " + row[4])
            if i == 0:
                lines.append("  ".join("-" * w for w in widths) + "  " + "-" * 6)
        counts = self.counts()
        summary = ", ".join(f"{k} {v}" for k, v in counts.items() if v)
        if self.coverage is not None:
            lines += ["", self.coverage.render(self.status)]
        lines += ["", f"Validation status: {self.status.value} ({summary or 'no checks'})"]
        return "\n".join(lines)

    def to_dict(self) -> dict[str, Any]:
        return {"status": self.status.value, "exit_code": int(self.exit_code),
                "change_id": self.change_id, "counts": self.counts(),
                "coverage": self.coverage.to_dict() if self.coverage else None,
                "results": [r.to_dict() for r in self.results]}


# --------------------------------------------------------------------------- #
# Paths
# --------------------------------------------------------------------------- #
def get_path(data: Any, path: Sequence[str]) -> Any:
    cur = data
    for seg in path:
        if isinstance(cur, Mapping):
            if seg in cur:
                cur = cur[seg]
                continue
            hit = next((v for k, v in cur.items() if str(k) == seg), MISSING)
            if hit is MISSING:
                return MISSING
            cur = hit
        elif isinstance(cur, list) and seg.isdigit() and int(seg) < len(cur):
            cur = cur[int(seg)]
        else:
            return MISSING
    return cur


def expand(data: Any, pattern: Sequence[str], prefix: PathSpec = ()) -> list[PathSpec]:
    """Concrete paths in ``data`` matching ``pattern`` (``*``/fnmatch per segment)."""
    if not pattern:
        return [prefix]
    head, rest = pattern[0], pattern[1:]
    if isinstance(data, Mapping):
        keys = [str(k) for k in data]
    elif isinstance(data, list):
        keys = [str(i) for i in range(len(data))]
    else:
        return []
    out: list[PathSpec] = []
    for key in keys:
        if key == head or (any(c in head for c in "*?[") and fnmatchcase(key, head)):
            out.extend(expand(get_path(data, [key]), rest, (*prefix, key)))
    return out


def _path_matches(path: Sequence[str], pattern: Sequence[str]) -> bool:
    """``pattern`` matches ``path`` or one of its ancestors."""
    if len(pattern) > len(path):
        return False
    return all(fnmatchcase(p, q) for p, q in zip(path, pattern, strict=False))


def _same(a: Any, b: Any) -> bool:
    if a == b:
        return True
    if isinstance(a, (dict, list)) or isinstance(b, (dict, list)):
        return False
    return str(a).lower() == str(b).lower()


# --------------------------------------------------------------------------- #
# Rules
# --------------------------------------------------------------------------- #
def _feature_problem(rec: DeviceCapture | None, feature: str, label: str
                     ) -> tuple[ResultStatus, str] | None:
    """Why ``feature`` cannot be checked on a snapshot, or None when it can."""
    if rec is None:
        return R.ERROR, f"device not present in the {label} snapshot"
    if not rec.connected:
        return R.ERROR, f"{label}: {rec.connect_status.value}"
    item = rec.features.get(feature)
    if item is None:
        if any(s.startswith(f"feature {feature}:") for s in rec.skipped):
            return R.SKIP, f"{label}: feature not supported on {rec.os}"
        return R.PARTIAL, f"{label}: feature {feature!r} was not collected"
    if item.status is CaptureStatus.UNSUPPORTED:
        return R.UNSUPPORTED, f"{label}: {item.error or 'unsupported'}"
    if not item.ok:
        return R.PARTIAL, f"{label}: feature capture {item.status.value}"
    return None


def evaluate_rules(rules: RuleSet, post: Snapshot, pre: Snapshot | None = None
                   ) -> list[CheckResult]:
    """Evaluate every rule on every device it applies to.

    A rule that applies to no device at all is never dropped silently: it
    yields one result with reason ``DEVICE_NOT_FOUND`` or
    ``PLATFORM_NOT_MATCHED`` (``PARTIAL``, or ``SKIP`` for an optional rule).
    """
    results: list[CheckResult] = []
    post_recs = post.records()
    pre_recs = pre.records() if pre is not None else {}
    devices = sorted(set(post.devices) | (set(pre.devices) if pre is not None else set()))
    for idx, rule in enumerate(rules.rules):
        by_name = [d for d in devices if any(fnmatchcase(d, pat) for pat in rule.devices)]
        matched = 0
        for dev in by_name:
            rec = post_recs.get(dev) or pre_recs.get(dev)
            if rule.platforms and (rec is None or rec.os not in rule.platforms):
                continue
            matched += 1
            for r in _eval_rule(rule, dev, post, post_recs.get(dev), pre,
                                pre_recs.get(dev) if pre is not None else None):
                r.rule_id = idx
                results.append(r)
        if not matched:
            if not by_name:
                reason = Reason.DEVICE_NOT_FOUND
                msg = f"no device matches {', '.join(rule.devices)}"
            else:
                reason = Reason.PLATFORM_NOT_MATCHED
                msg = (f"{len(by_name)} device(s) matched by name, none on platform "
                       f"{', '.join(rule.platforms)}")
            results.append(CheckResult(
                ",".join(rule.devices), rule.feature, rule.name,
                R.SKIP if rule.optional else R.PARTIAL, message=f"rule not matched: {msg}",
                reason=reason.value, rule_id=idx))
    return results


#: operators for which an absent value is a meaningful answer, not missing data
_ABSENCE_OK = frozenset({"exists", "not_exists", "not_contains", "unchanged", "added",
                         "removed", "subset", "superset"})


def _missing_value(rule: Rule, pre: Any, post: Any) -> str | None:
    """Why the rule cannot be evaluated on this object, or None."""
    field = ".".join(rule.field) or "value"
    if rule.operator == "unchanged" and pre is MISSING and post is MISSING:
        # "unchanged" on a field that exists on neither side proves nothing
        return f"{field} not present in PRE nor POST data"
    if rule.operator in _ABSENCE_OK:
        return None
    if post is MISSING or post is None:
        return f"{field} not present in POST data"
    if rule.needs_pre and (pre is MISSING or pre is None):
        return f"{field} not present in PRE data"
    return None


def _eval_rule(rule: Rule, dev: str, post: Snapshot, prec: DeviceCapture | None,
               pre: Snapshot | None, prerec: DeviceCapture | None) -> list[CheckResult]:
    def result(status: ResultStatus, message: str, **kw: Any) -> CheckResult:
        return CheckResult(dev, rule.feature, rule.name, status, message=message, **kw)

    problem = _feature_problem(prec, rule.feature, "POST")
    if problem is None and rule.needs_pre:
        if pre is None:
            problem = (R.PARTIAL, f"operator {rule.operator!r} needs a PRE snapshot")
        else:
            problem = _feature_problem(prerec, rule.feature, "PRE")
    if problem is not None:
        return [result(problem[0], problem[1], reason=Reason.FEATURE_NOT_COLLECTED.value
                       if problem[0] is not R.SKIP else Reason.FEATURE_NOT_SUPPORTED.value)]

    data_post = post.features.get(dev, {}).get(rule.feature, {})
    data_pre = pre.features.get(dev, {}).get(rule.feature, {}) if pre is not None else {}
    paths = expand(data_post, rule.select)
    if rule.needs_pre:
        paths = list(dict.fromkeys([*expand(data_pre, rule.select), *paths]))
    op = OPERATORS[rule.operator]
    params = Params(rule.value, rule.min, rule.max, rule.counter, rule.counter_bits)
    out: list[CheckResult] = []
    for path in paths:
        obj_post = get_path(data_post, path)
        obj_pre = get_path(data_pre, path) if rule.needs_pre else MISSING
        filt = obj_pre if rule.needs_pre else obj_post
        if rule.where and not (isinstance(filt, Mapping) and all(
                _same(get_path(filt, [k]), v) for k, v in rule.where.items())):
            continue
        v_post = get_path(obj_post, rule.field) if obj_post is not MISSING else MISSING
        v_pre = get_path(obj_pre, rule.field) if obj_pre is not MISSING else MISSING
        where = ".".join((*path, *rule.field))
        gap = _missing_value(rule, v_pre, v_post)
        if gap:
            out.append(result(R.SKIP if rule.optional else R.PARTIAL, gap, path=where,
                              pre=v_pre if rule.needs_pre else None, post=v_post,
                              reason=Reason.REQUIRED_DATA_MISSING.value))
            continue
        outcome = op.func(v_pre if rule.needs_pre else None, v_post, params)
        if outcome.ok:
            status = R.WARNING if outcome.warning else R.PASS
        else:
            status = R.FAIL if rule.severity == "fail" else R.WARNING
        out.append(result(status, outcome.message, path=where,
                          pre=v_pre if rule.needs_pre else None, post=v_post,
                          expected=rule.value))
    if not out:
        status = R.SKIP if rule.optional else R.PARTIAL
        out.append(result(status, "no object matched the rule's select/where",
                          reason=Reason.OBJECT_NOT_MATCHED.value))
    return out


# --------------------------------------------------------------------------- #
# Expected changes
# --------------------------------------------------------------------------- #
def _match_expectation(change: Change, exp: Expectation) -> bool:
    if exp.kind == "modified":
        return tuple(change.path) == exp.path
    return (change.kind == exp.kind and tuple(change.path[:-1]) == exp.path
            and change.path[-1] in exp.keys)


def _check_modified(change: Change, exp: Expectation) -> tuple[bool, str]:
    before = change.before if change.kind != "added" else MISSING
    after = change.after if change.kind != "removed" else MISSING
    problems = []
    if exp.has_before and not _same(before, exp.before):
        problems.append(f"before was {_jsonable(before)!r}, expected {exp.before!r}")
    if exp.has_after and not _same(after, exp.after):
        problems.append(f"changed to {_jsonable(after)!r}, expected {exp.after!r}")
    return (not problems, "; ".join(problems) or f"{exp.before!r} -> {exp.after!r}")


def _describe(change: Change) -> str:
    if change.kind == "modified":
        return f"modified: {change.before!r} -> {change.after!r}"
    if change.kind == "added":
        return f"added: {change.after!r}"
    return f"removed: {change.before!r}"


def classify_changes(report: ComparisonReport, expected: Iterable[Expectation] = (),
                     policy: Policy | None = None) -> list[CheckResult]:
    """Turn a PRE/POST comparison into EXPECTED / CHANGE / FAIL / PARTIAL / ERROR results."""
    policy = policy or Policy()
    exps = list(expected)
    satisfied: set[int] = set()
    results: list[CheckResult] = []
    unexpected = {"change": R.CHANGE, "warning": R.WARNING, "fail": R.FAIL}[
        policy.unexpected_changes]

    for dev, feats in sorted(report.diffs.items()):
        for feat, diff_result in sorted(feats.items()):
            if not diff_result:
                results.append(CheckResult(dev, feat, "no unexpected changes", R.PASS,
                                           message="no changes", source="change"))
                continue
            for change in diff_result:
                path = ".".join(change.path)
                hits = [i for i, e in enumerate(exps) if e.device == dev and e.feature == feat
                        and _match_expectation(change, e)]
                if hits:
                    satisfied.update(hits)
                    exp = exps[hits[0]]
                    ok, msg = (_check_modified(change, exp) if exp.kind == "modified"
                               else (True, f"{change.kind} as expected"))
                    results.append(CheckResult(
                        dev, feat, "expected change", R.EXPECTED if ok else R.FAIL, path=path,
                        pre=change.before, post=change.after, expected=exp.after
                        if exp.kind == "modified" else list(exp.keys), message=msg,
                        source="expected"))
                    continue
                critical = any(_path_matches(change.path, pat)
                               for pat in policy.critical.get(feat, []))
                results.append(CheckResult(
                    dev, feat, "unexpected change", R.FAIL if critical else unexpected,
                    path=path, pre=change.before, post=change.after,
                    message=_describe(change) + (" (critical path)" if critical else ""),
                    source="change"))

    for dev, cdiff in sorted(report.config_diffs.items()):
        exp_cfg = [(i, e) for i, e in enumerate(exps) if e.device == dev
                   and e.feature in ("config", "running-config")]
        if not cdiff:
            results.append(CheckResult(dev, "config", "no unexpected changes", R.PASS,
                                       message="no changes", source="change"))
        for change in cdiff:
            line = str(change.after if change.kind == "added" else change.before).strip()
            hit = next((i for i, e in exp_cfg if e.kind == change.kind
                        and any(_same(line, k.strip()) for k in e.keys)), None)
            if hit is not None:
                satisfied.add(hit)
                results.append(CheckResult(dev, "config", "expected change", R.EXPECTED,
                                           path=change.path[0], post=line,
                                           message=f"{change.kind} as expected",
                                           source="expected"))
            else:
                results.append(CheckResult(dev, "config", "unexpected change", unexpected,
                                           path=change.path[0], post=line,
                                           message=change.kind, source="change"))

    for dev, cmds in sorted(report.command_diffs.items()):
        for cmd, d in sorted(cmds.items()):
            status = unexpected if d else R.PASS
            results.append(CheckResult(dev, cmd, "raw output", status,
                                       message=f"{len(d)} line(s) changed" if d else
                                       "no changes", source="change"))

    issue_keys: set[tuple[str, str]] = set()
    for issue in report.issues:
        status = R.ERROR if issue.scope == "device" and issue.status.is_connection_failure \
            else R.PARTIAL
        name = issue.name if issue.scope != "device" else "*"
        issue_keys.add((issue.device, name))
        results.append(CheckResult(issue.device, name, "collection", status,
                                   message=str(issue), source="collection"))

    for i, exp in enumerate(exps):
        if i in satisfied:
            continue
        if (exp.device, exp.feature) in issue_keys or (exp.device, "*") in issue_keys:
            status, msg = R.PARTIAL, "cannot verify: data not compared"
        elif exp.feature in ("config", "running-config") and exp.device not in \
                report.config_diffs:
            status, msg = R.PARTIAL, "cannot verify: no configuration backup compared"
        elif exp.feature not in ("config", "running-config") and \
                exp.feature not in report.diffs.get(exp.device, {}):
            status, msg = R.PARTIAL, "cannot verify: feature not compared for this device"
        else:
            status, msg = R.FAIL, "expected change did not happen"
        results.append(CheckResult(exp.device, exp.feature, "expected change", status,
                                   path=".".join(exp.path), expected=exp.describe(),
                                   message=msg, source="expected"))
    return results


def validate(
    post: Snapshot,
    *,
    pre: Snapshot | None = None,
    rules: RuleSet | None = None,
    expected: Iterable[Expectation] = (),
    comparison: ComparisonReport | None = None,
    strict: bool = False,
    min_coverage: float | None = None,
) -> ValidationReport:
    """Validate ``post`` (optionally against ``pre``) with rules and expected changes.

    When ``pre`` is given, the PRE/POST comparison is classified: changes that
    match ``expected`` are EXPECTED, others follow the rules' policy, expected
    changes that did not happen FAIL.

    ``min_coverage`` (percent of *required* rules executed) adds an
    ``INSUFFICIENT_COVERAGE`` result when the coverage is lower. Independently
    of it, a rule set where no rule could be evaluated is never a pass.
    """
    from ..snapshot import compare

    report = ValidationReport(change_id=post.change_id, strict=strict)
    if rules is not None:
        report.results.extend(evaluate_rules(rules, post, pre))
    exps = list(expected)
    if pre is not None:
        comp = comparison or compare(pre, post)
        changes = classify_changes(comp, exps, rules.policy if rules else None)
        expected_paths = {(r.device, r.feature, r.path) for r in changes
                          if r.status is R.EXPECTED}
        for r in report.results:  # a rule broken by a declared change is not a failure
            if r.status in (R.FAIL, R.WARNING) and (r.device, r.feature, r.path) in \
                    expected_paths:
                r.status = R.EXPECTED
                r.message += " (covered by an expected change)"
        report.results.extend(changes)
    elif exps:
        report.results.extend(
            CheckResult(e.device, e.feature, "expected change", R.PARTIAL,
                        path=".".join(e.path), expected=e.describe(),
                        message="cannot verify without a PRE snapshot", source="expected")
            for e in exps)
    if rules is not None:
        report.coverage = compute_coverage(rules, report.results)
        if rules.rules and report.coverage.executed == 0:
            report.results.append(CheckResult(
                "*", "*", "validation coverage", R.PARTIAL,
                message="no rule could be evaluated against the collected data",
                source="coverage", reason=Reason.INSUFFICIENT_COVERAGE.value))
        elif report.coverage.below(min_coverage):
            report.results.append(CheckResult(
                "*", "*", "validation coverage", R.PARTIAL,
                message=f"required coverage {report.coverage.required_coverage:.2f}% is below "
                        f"the minimum {min_coverage:.2f}%",
                source="coverage", reason=Reason.INSUFFICIENT_COVERAGE.value))
    return report

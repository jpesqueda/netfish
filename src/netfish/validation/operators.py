"""Validation operators: a closed table, never ``eval()``.

Every operator receives the PRE value (``None`` when there is no PRE snapshot or
the object did not exist), the POST/actual value, and the rule's parameters,
and returns an :class:`Outcome`. Operators that compare two snapshots declare
``needs_pre``; the engine reports them as not verifiable without a PRE.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

MISSING: Any = type("Missing", (), {"__repr__": lambda self: "<missing>"})()


@dataclass(frozen=True)
class Outcome:
    ok: bool
    message: str = ""
    #: True for "passed, but worth a look" (counter reset detected...)
    warning: bool = False


@dataclass(frozen=True)
class Params:
    value: Any = None
    min: float | None = None
    max: float | None = None
    counter: bool = False
    counter_bits: int | None = None


@dataclass(frozen=True)
class Operator:
    name: str
    func: Callable[[Any, Any, Params], Outcome]
    needs_pre: bool = False
    needs_value: bool = False
    needs_bounds: bool = False


def _num(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip().rstrip("%"))
        except ValueError:
            return None
    return None


def _cmp(name: str, test: Callable[[float, float], bool]) -> Callable[[Any, Any, Params], Outcome]:
    def run(pre: Any, post: Any, p: Params) -> Outcome:
        a, b = _num(post), _num(p.value)
        if a is None or b is None:
            return Outcome(False, f"not numeric: {post!r} {name} {p.value!r}")
        return Outcome(test(a, b), f"{post!r} {name} {p.value!r}")
    return run


def _equals(pre: Any, post: Any, p: Params) -> Outcome:
    ok = post == p.value or (post is not MISSING and str(post) == str(p.value)
                             and not isinstance(post, (dict, list)))
    return Outcome(ok, f"{post!r}" if ok else f"got {post!r}, expected {p.value!r}")


def _not_equals(pre: Any, post: Any, p: Params) -> Outcome:
    return Outcome(not _equals(pre, post, p).ok, f"{post!r} != {p.value!r}")


def _contains(pre: Any, post: Any, p: Params) -> Outcome:
    if isinstance(post, str):
        return Outcome(str(p.value) in post, f"{p.value!r} in {post!r}")
    if isinstance(post, Mapping):
        return Outcome(str(p.value) in {str(k) for k in post}, f"{p.value!r} in keys")
    if isinstance(post, (list, tuple, set)):
        return Outcome(p.value in post or str(p.value) in {str(x) for x in post},
                       f"{p.value!r} in list")
    return Outcome(False, f"cannot search in {type(post).__name__}")


def _not_contains(pre: Any, post: Any, p: Params) -> Outcome:
    if post is MISSING:
        return Outcome(True, "value absent")
    res = _contains(pre, post, p)
    return Outcome(not res.ok, f"{p.value!r} not in value")


def _exists(pre: Any, post: Any, p: Params) -> Outcome:
    return Outcome(post is not MISSING and post is not None, "exists")


def _not_exists(pre: Any, post: Any, p: Params) -> Outcome:
    return Outcome(post is MISSING or post is None, "does not exist")


def _regex(pre: Any, post: Any, p: Params) -> Outcome:
    if post is MISSING or post is None:
        return Outcome(False, "value absent")
    return Outcome(re.search(str(p.value), str(post)) is not None, f"{post!r} ~ /{p.value}/")


def _unchanged(pre: Any, post: Any, p: Params) -> Outcome:
    return Outcome(pre == post, f"{pre!r} -> {post!r}")


def _keys(value: Any) -> set[str] | None:
    if isinstance(value, Mapping):
        return {str(k) for k in value}
    if isinstance(value, (list, tuple, set)):
        return {str(x) for x in value}
    if value is MISSING or value is None:
        return set()
    return None


def _added(pre: Any, post: Any, p: Params) -> Outcome:
    a, b = _keys(pre), _keys(post)
    if a is None or b is None:
        return Outcome(False, "added/removed need collections")
    wanted = {str(x) for x in _as_list(p.value)} if p.value is not None else None
    new = b - a
    if wanted is None:
        return Outcome(bool(new), f"added: {sorted(new)}")
    missing = wanted - new
    return Outcome(not missing, f"added: {sorted(new)}"
                   + (f"; expected but not added: {sorted(missing)}" if missing else ""))


def _removed(pre: Any, post: Any, p: Params) -> Outcome:
    a, b = _keys(pre), _keys(post)
    if a is None or b is None:
        return Outcome(False, "added/removed need collections")
    wanted = {str(x) for x in _as_list(p.value)} if p.value is not None else None
    gone = a - b
    if wanted is None:
        return Outcome(bool(gone), f"removed: {sorted(gone)}")
    missing = wanted - gone
    return Outcome(not missing, f"removed: {sorted(gone)}"
                   + (f"; expected but not removed: {sorted(missing)}" if missing else ""))


def _subset(pre: Any, post: Any, p: Params) -> Outcome:
    b = _keys(post)
    ref = _keys(p.value) if p.value is not None else _keys(pre)
    if b is None or ref is None:
        return Outcome(False, "subset/superset need collections")
    extra = b - ref
    return Outcome(not extra, "subset" + (f"; unexpected: {sorted(extra)}" if extra else ""))


def _superset(pre: Any, post: Any, p: Params) -> Outcome:
    b = _keys(post)
    ref = _keys(p.value) if p.value is not None else _keys(pre)
    if b is None or ref is None:
        return Outcome(False, "subset/superset need collections")
    missing = ref - b
    return Outcome(not missing, "superset" + (f"; missing: {sorted(missing)}" if missing else ""))


def _delta_value(pre: Any, post: Any, p: Params) -> tuple[float | None, str]:
    a, b = _num(pre), _num(post)
    if a is None or b is None:
        return None, f"not numeric: {pre!r} -> {post!r}"
    if p.counter and b < a:
        if p.counter_bits and a > 2 ** p.counter_bits * 0.9:
            return b + 2 ** p.counter_bits - a, "counter rollover"
        return b, "counter reset detected (reload or clear counters?)"
    return b - a, ""


def _bounded(value: float, p: Params) -> bool:
    return (p.min is None or value >= p.min) and (p.max is None or value <= p.max)


def _delta(pre: Any, post: Any, p: Params) -> Outcome:
    d, note = _delta_value(pre, post, p)
    if d is None:
        return Outcome(False, note)
    msg = f"{pre!r} -> {post!r} (delta {d:g}, allowed {_bounds(p)})" + (f"; {note}" if note else "")
    return Outcome(_bounded(d, p), msg, warning="reset" in note)


def _percentage_delta(pre: Any, post: Any, p: Params) -> Outcome:
    a, b = _num(pre), _num(post)
    if a is None or b is None:
        return Outcome(False, f"not numeric: {pre!r} -> {post!r}")
    if a == 0:
        pct = 0.0 if b == 0 else float("inf") * (1 if b > 0 else -1)
    else:
        pct = (b - a) / abs(a) * 100
    return Outcome(_bounded(pct, p), f"{pre!r} -> {post!r} ({pct:+.2f}%, allowed {_bounds(p)})")


def _increased(pre: Any, post: Any, p: Params) -> Outcome:
    d, note = _delta_value(pre, post, p)
    return Outcome(d is not None and d > 0, f"{pre!r} -> {post!r}" + (f"; {note}" if note else ""))


def _decreased(pre: Any, post: Any, p: Params) -> Outcome:
    a, b = _num(pre), _num(post)
    return Outcome(a is not None and b is not None and b < a, f"{pre!r} -> {post!r}")


def _bounds(p: Params) -> str:
    lo = "-inf" if p.min is None else f"{p.min:g}"
    hi = "+inf" if p.max is None else f"{p.max:g}"
    return f"[{lo}, {hi}]"


def _as_list(value: Any) -> list[Any]:
    return list(value) if isinstance(value, (list, tuple, set)) else [value]


OPERATORS: dict[str, Operator] = {op.name: op for op in (
    Operator("equals", _equals, needs_value=True),
    Operator("not_equals", _not_equals, needs_value=True),
    Operator("greater_than", _cmp(">", lambda a, b: a > b), needs_value=True),
    Operator("less_than", _cmp("<", lambda a, b: a < b), needs_value=True),
    Operator("greater_or_equal", _cmp(">=", lambda a, b: a >= b), needs_value=True),
    Operator("less_or_equal", _cmp("<=", lambda a, b: a <= b), needs_value=True),
    Operator("contains", _contains, needs_value=True),
    Operator("not_contains", _not_contains, needs_value=True),
    Operator("exists", _exists),
    Operator("not_exists", _not_exists),
    Operator("regex", _regex, needs_value=True),
    Operator("unchanged", _unchanged, needs_pre=True),
    Operator("added", _added, needs_pre=True),
    Operator("removed", _removed, needs_pre=True),
    Operator("increased", _increased, needs_pre=True),
    Operator("decreased", _decreased, needs_pre=True),
    Operator("delta", _delta, needs_pre=True, needs_bounds=True),
    Operator("percentage_delta", _percentage_delta, needs_pre=True, needs_bounds=True),
    Operator("subset", _subset),
    Operator("superset", _superset),
)}

"""YAML schemas of validation rules and expected changes.

Rules file::

    version: 1
    policy:
      unexpected_changes: change     # change (review) | warning | fail
      critical:                      # unexpected changes here are always FAIL
        interface: ["*.oper_status"]
    rules:
      - name: Interfaces that were up stay up
        feature: interface
        select: "*"                  # objects to check (path pattern, "*" = any key)
        where: {oper_status: up}     # keep objects whose PRE values match
        field: oper_status           # value inside each object (optional)
        operator: unchanged
      - name: Target software version
        feature: platform
        field: version
        operator: equals
        value: "17.12.5"
        devices: ["CORE-*"]          # fnmatch on device names (optional)
        platforms: [iosxe]           # optional
        severity: fail               # fail (default) | warning

Paths are dotted (``a.b.c``) or YAML lists (``[GigabitEthernet0/0.10, ipv4]``)
when a key itself contains a dot. ``*`` matches any single key.

Expected changes file::

    change_id: CHG12345
    expected_changes:
      CORE-SW01:
        platform:
          version: {before: "17.9.4", after: "17.12.5"}
        interface:
          GigabitEthernet1/0/24:
            enabled: {before: true, after: false}
          added: [Loopback100]       # keys added at this level
          removed: [Loopback99]
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from ..exceptions import NetfishError
from .operators import OPERATORS

PathSpec = tuple[str, ...]


class ValidationConfigError(NetfishError, ValueError):
    """Invalid rules or expected-changes file."""


def parse_path(value: Any) -> PathSpec:
    """``"a.b"`` / ``["a.b", "c"]`` / ``""`` -> path segments."""
    if value is None or value == "":
        return ()
    if isinstance(value, (list, tuple)):
        return tuple(str(v) for v in value)
    return tuple(str(value).split("."))


class Rule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    feature: str
    operator: str
    select: PathSpec = ()
    where: dict[str, Any] = Field(default_factory=dict)
    field: PathSpec = ()
    value: Any = None
    min: float | None = None
    max: float | None = None
    counter: bool = False
    counter_bits: Literal[32, 64] | None = None
    devices: list[str] = Field(default_factory=lambda: ["*"])
    platforms: list[str] = Field(default_factory=list)
    severity: Literal["fail", "warning"] = "fail"
    #: no matching object is SKIP instead of PARTIAL
    optional: bool = False

    @field_validator("select", "field", mode="before")
    @classmethod
    def _path(cls, value: Any) -> PathSpec:
        return parse_path(value)

    @field_validator("platforms", mode="before")
    @classmethod
    def _lower(cls, value: Any) -> Any:
        return [str(p).lower() for p in value or []]

    @model_validator(mode="after")
    def _check(self) -> Rule:
        op = OPERATORS.get(self.operator)
        if op is None:
            raise ValueError(f"unknown operator {self.operator!r}; "
                             f"available: {', '.join(sorted(OPERATORS))}")
        if op.needs_value and self.value is None:
            raise ValueError(f"operator {self.operator!r} needs 'value'")
        if op.needs_bounds and self.min is None and self.max is None:
            raise ValueError(f"operator {self.operator!r} needs 'min' and/or 'max'")
        if self.operator == "regex":
            try:
                re.compile(str(self.value))
            except re.error as exc:
                raise ValueError(f"invalid regex {self.value!r}: {exc}") from exc
        return self

    @property
    def needs_pre(self) -> bool:
        op = OPERATORS[self.operator]
        return op.needs_pre or (self.operator in ("subset", "superset") and self.value is None)


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    unexpected_changes: Literal["change", "warning", "fail"] = "change"
    #: feature -> path patterns where any unexpected change is FAIL
    critical: dict[str, list[PathSpec]] = Field(default_factory=dict)

    @field_validator("critical", mode="before")
    @classmethod
    def _paths(cls, value: Any) -> Any:
        if not isinstance(value, Mapping):
            return value
        return {str(f): [parse_path(p) for p in (v or [])] for f, v in value.items()}


class RuleSet(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: Literal[1] = 1
    policy: Policy = Field(default_factory=Policy)
    rules: list[Rule] = Field(default_factory=list)

    def check_features(self) -> RuleSet:
        from ..ops import list_features

        known = set(list_features())
        unknown = sorted({r.feature for r in self.rules} - known)
        unknown += sorted(set(self.policy.critical) - known - set(unknown))
        if unknown:
            raise ValidationConfigError(
                f"unknown feature(s) {', '.join(map(repr, unknown))}; "
                f"available: {', '.join(sorted(known))}")
        return self


# --------------------------------------------------------------------------- #
# Expected changes
# --------------------------------------------------------------------------- #
class Expectation(BaseModel):
    """One expected change, flattened from the nested YAML."""

    model_config = ConfigDict(frozen=True)

    device: str
    feature: str
    path: PathSpec
    kind: Literal["modified", "added", "removed"]
    before: Any = None
    after: Any = None
    has_before: bool = False
    has_after: bool = False
    #: for added/removed: the keys at ``path``
    keys: tuple[str, ...] = ()

    def describe(self) -> str:
        where = ".".join(self.path) or "<root>"
        if self.kind == "modified":
            return f"{where}: {self.before!r} -> {self.after!r}"
        return f"{where}: {self.kind} {list(self.keys)}"


class ExpectedChanges(BaseModel):
    model_config = ConfigDict(extra="forbid")

    change_id: str | None = None
    expected_changes: dict[str, dict[str, Any]] = Field(default_factory=dict)

    def flatten(self) -> list[Expectation]:
        out: list[Expectation] = []
        for device, feats in self.expected_changes.items():
            if not isinstance(feats, Mapping):
                raise ValidationConfigError(f"{device}: expected a mapping of features")
            for feature, tree in feats.items():
                if not isinstance(tree, Mapping):
                    raise ValidationConfigError(f"{device}.{feature}: expected a mapping")
                _walk(str(device), str(feature), (), tree, out)
        return out


def _walk(device: str, feature: str, path: PathSpec, node: Mapping[str, Any],
          out: list[Expectation]) -> None:
    keys = set(node)
    if keys and keys <= {"before", "after"}:
        out.append(Expectation(
            device=device, feature=feature, path=path, kind="modified",
            before=node.get("before"), after=node.get("after"),
            has_before="before" in node, has_after="after" in node))
        return
    for key, value in node.items():
        if key in ("added", "removed") and not isinstance(value, Mapping):
            items = value if isinstance(value, list) else [value]
            out.append(Expectation(device=device, feature=feature, path=path, kind=key,
                                   keys=tuple(str(i) for i in items)))
        elif isinstance(value, Mapping):
            _walk(device, feature, (*path, str(key)), value, out)
        else:
            where = ".".join((*path, str(key)))
            raise ValidationConfigError(
                f"{device}.{feature}.{where}: use {{before: ..., after: ...}}, "
                "or 'added'/'removed' lists")


# --------------------------------------------------------------------------- #
# Loading
# --------------------------------------------------------------------------- #
def _load_yaml(path: str | Path) -> Any:
    p = Path(path)
    if not p.is_file():
        raise ValidationConfigError(f"file not found: {p}")
    try:
        return yaml.safe_load(p.read_text(encoding="utf-8-sig"))
    except yaml.YAMLError as exc:
        raise ValidationConfigError(f"{p.name}: invalid YAML: {exc}") from exc


def _errors(exc: ValidationError) -> str:
    return "; ".join(f"{'.'.join(map(str, e['loc'])) or '<root>'}: {e['msg']}"
                     for e in exc.errors())


def load_rules(source: str | Path | Mapping[str, Any]) -> RuleSet:
    data = source if isinstance(source, Mapping) else _load_yaml(source)
    if not isinstance(data, Mapping):
        raise ValidationConfigError("rules file must be a YAML mapping")
    try:
        return RuleSet.model_validate(data).check_features()
    except ValidationError as exc:
        raise ValidationConfigError(f"invalid rules: {_errors(exc)}") from exc


def load_expected(source: str | Path | Mapping[str, Any]) -> tuple[ExpectedChanges,
                                                                   list[Expectation]]:
    data = source if isinstance(source, Mapping) else _load_yaml(source)
    if not isinstance(data, Mapping):
        raise ValidationConfigError("expected-changes file must be a YAML mapping")
    try:
        model = ExpectedChanges.model_validate(data)
    except ValidationError as exc:
        raise ValidationConfigError(f"invalid expected changes: {_errors(exc)}") from exc
    return model, model.flatten()

"""Smart command comparison: PRE / POST per device, command, object and field (0.3.2).

For every command collected in both snapshots:

1. **Execution** - the command must have succeeded on both sides; otherwise the
   result is ``UNVERIFIED`` (missing evidence), or ``NOT_APPLICABLE`` when the
   device does not support it on both sides.
2. **Structured comparison first** - when both sides were parsed and their
   results normalize to the *same* netfish schema
   (:mod:`netfish.parsing.schemas`), objects are matched by their stable key
   (interface, VLAN, VLAN+MAC, neighbor ...), never by row order, and every field
   is compared with its policy: ``volatile`` (uptime, ages, timers: recorded,
   never a change), ``counter`` (a decrease is a reset -> ``WARNING``),
   ``error_counter`` (an increase -> ``WARNING``), ``uptime`` (a decrease is a
   restart/flap -> ``WARNING``).
3. **RAW fallback** - without a usable model (``NO_PARSER``, ``RAW_ONLY``,
   ``PARSE_ERROR``, incompatible schemas) the RAW outputs are normalized
   conservatively (:mod:`netfish.rawnorm`) and diffed line by line; the
   semantic validation is then ``UNVERIFIED``.
4. ``show running-config`` is compared per configuration section
   (:mod:`netfish.config_tree`), with secrets masked.

Statuses (:class:`netfish.semantic.SemanticStatus`): ``PASS`` (compared, no
relevant change), ``CHANGE`` (a change that is not a degradation by itself),
``WARNING`` (needs a look: neighbor lost, interface down, restart, errors
increasing), ``FAIL`` (only from an explicit rule of the command policy),
``UNVERIFIED`` (not enough evidence: never reported as PASS),
``NOT_APPLICABLE``. Execution, parser, comparison and validation statuses are
kept separately in every result.
"""

from __future__ import annotations

import difflib
import fnmatch
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from ..semantic.status import SemanticStatus, worst

if TYPE_CHECKING:
    from ..snapshot import Snapshot

S = SemanticStatus
STRUCTURED, RAW, CONFIG, NONE = "STRUCTURED", "RAW", "CONFIG", "NONE"
#: parser statuses whose data can be compared as a model
_MODEL = ("PARSED", "VALID_EMPTY", "PARTIALLY_PARSED")
_UNSUPPORTED = ("UNSUPPORTED", "COMMAND_NOT_SUPPORTED", "NOT_APPLICABLE")
#: field values meaning "healthy" for the generic state heuristic
_GOOD = {"up", "connected", "ok", "ready", "active", "full", "bndl", "yes", "true", "auth",
         "synchronized", "established", "in use", "forwarding", "fwd"}
_STATE_FIELDS = ("*status", "*state", "protocol", "oper_status", "link_ok", "bundled",
                 "*_status", "*_state")
MAX_FIELD_CHANGES = 200
MAX_RAW_DIFF_LINES = 400


class CommandPolicyError(ValueError):
    pass


@dataclass
class CommandRule:
    command: str = "*"
    device: str = "*"
    object: str = "*"
    field: str = "*"
    when: str = "any"  # any | changed | added | removed | increased | decreased
    status: str = "WARNING"
    expected: bool = False
    reason: str = ""

    WHEN = ("any", "changed", "added", "removed", "increased", "decreased")

    def matches(self, device: str, command: str, obj: str, fld: str, change: str) -> bool:
        return (fnmatch.fnmatchcase(device, self.device)
                and fnmatch.fnmatchcase(command.lower(), self.command.lower())
                and fnmatch.fnmatchcase(obj, self.object)
                and fnmatch.fnmatchcase(fld, self.field)
                and (self.when == "any" or self.when == change))

    def to_dict(self) -> dict[str, Any]:
        return {"command": self.command, "device": self.device, "object": self.object,
                "field": self.field, "when": self.when, "status": self.status,
                "expected": self.expected, "reason": self.reason}


@dataclass
class CommandPolicy:
    """The ``commands:`` section of an assurance policy."""

    rules: list[CommandRule] = field(default_factory=list)
    #: "command:object:field" globs whose changes are not relevant
    ignore: list[str] = field(default_factory=list)
    #: command -> field -> dynamic policy (extends the schema catalog)
    dynamic: dict[str, dict[str, str]] = field(default_factory=dict)
    #: command -> extra RAW normalization rules [{pattern, replace}]
    raw_rules: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    #: increase of an error counter tolerated before WARNING
    error_counter_threshold: float = 0
    #: compare fields only present in one backend when PRE/POST parsers differ
    strict_fields: bool = False

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> CommandPolicy:
        data = data or {}
        if not isinstance(data, Mapping):
            raise CommandPolicyError("commands: a mapping is expected")
        known = {"rules", "ignore", "dynamic", "raw_rules", "error_counter_threshold",
                 "strict_fields"}
        if set(data) - known:
            raise CommandPolicyError(f"commands: unknown keys {sorted(set(data) - known)}")
        pol = cls(ignore=[str(x) for x in data.get("ignore") or []],
                  dynamic={str(c): {str(f): str(p) for f, p in (v or {}).items()}
                           for c, v in (data.get("dynamic") or {}).items()},
                  raw_rules={str(c): [dict(r) for r in v or []]
                             for c, v in (data.get("raw_rules") or {}).items()},
                  error_counter_threshold=float(data.get("error_counter_threshold") or 0),
                  strict_fields=bool(data.get("strict_fields", False)))
        for i, r in enumerate(data.get("rules") or []):
            rule = CommandRule(**{k: r[k] for k in r if k in CommandRule.__dataclass_fields__})
            if rule.when not in CommandRule.WHEN:
                raise CommandPolicyError(f"commands.rules[{i}]: when must be one of "
                                         f"{CommandRule.WHEN}")
            if rule.status not in ("PASS", "CHANGE", "WARNING", "FAIL"):
                raise CommandPolicyError(f"commands.rules[{i}]: status must be PASS, CHANGE, "
                                         "WARNING or FAIL")
            pol.rules.append(rule)
        from ..parsing.schemas import DYNAMIC_POLICIES

        for c, fields in pol.dynamic.items():
            bad = {p for p in fields.values() if p not in DYNAMIC_POLICIES}
            if bad:
                raise CommandPolicyError(f"commands.dynamic.{c}: unknown policies {sorted(bad)}")
        return pol

    def rule_for(self, device: str, command: str, obj: str, fld: str, change: str
                 ) -> CommandRule | None:
        return next((r for r in self.rules if r.matches(device, command, obj, fld, change)),
                    None)

    def ignored(self, command: str, obj: str, fld: str) -> bool:
        return any(fnmatch.fnmatchcase(f"{command.lower()}:{obj}:{fld}", p.lower())
                   for p in self.ignore)

    def to_dict(self) -> dict[str, Any]:
        return {"rules": [r.to_dict() for r in self.rules], "ignore": list(self.ignore),
                "dynamic": self.dynamic, "raw_rules": self.raw_rules,
                "error_counter_threshold": self.error_counter_threshold,
                "strict_fields": self.strict_fields}


# --------------------------------------------------------------------------- #
# Results
# --------------------------------------------------------------------------- #
@dataclass
class FieldChange:
    field: str
    before: Any
    after: Any
    policy: str | None = None
    #: change | dynamic | counter | warning | fail | expected | ignored
    significance: str = "change"
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        out = {"field": self.field, "before": self.before, "after": self.after,
               "significance": self.significance}
        if self.policy:
            out["policy"] = self.policy
        if self.note:
            out["note"] = self.note
        return out


@dataclass
class ObjectChange:
    key: str
    change: str  # added | removed | modified
    status: SemanticStatus = S.CHANGE
    fields: list[FieldChange] = field(default_factory=list)
    before: dict[str, Any] | None = None
    after: dict[str, Any] | None = None
    note: str = ""
    expected: bool = False

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"key": self.key, "change": self.change,
                               "status": self.status.value,
                               "fields": [f.to_dict() for f in self.fields]}
        if self.before is not None:
            out["before"] = self.before
        if self.after is not None:
            out["after"] = self.after
        if self.note:
            out["note"] = self.note
        if self.expected:
            out["expected"] = True
        return out


@dataclass
class CommandComparison:
    device: str
    command: str
    platform: str = ""
    method: str = NONE
    status: SemanticStatus = S.UNVERIFIED
    execution: dict[str, str | None] = field(default_factory=dict)
    parser: dict[str, dict[str, Any]] = field(default_factory=dict)
    validation_status: str = "NOT_EVALUATED"
    schema: str | None = None
    counts: Counter[str] = field(default_factory=Counter)
    objects: list[ObjectChange] = field(default_factory=list)
    raw_diff: list[str] = field(default_factory=list)
    telemetry: list[dict[str, Any]] = field(default_factory=list)
    config: list[dict[str, Any]] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(any(o.status is not S.PASS or o.expected for o in self.objects)
                    or self.raw_diff or self.config)

    def to_dict(self) -> dict[str, Any]:
        return {"device": self.device, "command": self.command, "platform": self.platform,
                "method": self.method, "status": self.status.value,
                "execution": dict(self.execution), "parser": self.parser,
                "validation_status": self.validation_status, "schema": self.schema,
                "counts": dict(self.counts),
                "objects": [o.to_dict() for o in self.objects],
                "raw_diff": list(self.raw_diff), "config": list(self.config),
                "telemetry": list(self.telemetry),
                "reasons": list(self.reasons), "warnings": list(self.warnings),
                "changed": self.changed}

    def line(self) -> str:
        c = self.counts
        parts = [f"{self.status.value:<14} {self.method:<10}"]
        if self.method == STRUCTURED:
            parts.append(f"+{c['added']} -{c['removed']} ~{c['modified']} ={c['unchanged']}")
            if c["dynamic"]:
                parts.append(f"({c['dynamic']} dynamic field change(s) ignored)")
        elif self.method in (RAW, CONFIG):
            parts.append(f"{len(self.raw_diff) or len(self.config)} difference(s)")
        if self.reasons:
            parts.append("- " + "; ".join(self.reasons[:2]))
        return " ".join(parts)


@dataclass
class CommandAssuranceReport:
    results: list[CommandComparison] = field(default_factory=list)
    policy: CommandPolicy | None = None

    @property
    def status(self) -> SemanticStatus:
        return worst((r.status for r in self.results), default=S.NOT_APPLICABLE)

    def by_device(self) -> dict[str, list[CommandComparison]]:
        out: dict[str, list[CommandComparison]] = {}
        for r in self.results:
            out.setdefault(r.device, []).append(r)
        return out

    def counts(self) -> dict[str, int]:
        return dict(Counter(r.status.value for r in self.results))

    def to_dict(self) -> dict[str, Any]:
        methods = Counter(r.method for r in self.results)
        return {"status": self.status.value, "counts": self.counts(),
                "methods": dict(methods),
                "devices": {d: worst(r.status for r in rs).value
                            for d, rs in self.by_device().items()},
                "results": [r.to_dict() for r in self.results],
                "policy": self.policy.to_dict() if self.policy else None}

    def lines(self, *, max_objects: int = 8) -> list[str]:
        out: list[str] = []
        for dev, rs in self.by_device().items():
            out.append(f"--- {dev}: {worst(r.status for r in rs).value}")
            for r in rs:
                out.append(f"    {r.command:<40} {r.line()}")
                shown = 0
                for o in r.objects:
                    if o.status in (S.PASS,) and not o.fields:
                        continue
                    if shown >= max_objects:
                        out.append(f"        ... {len(r.objects) - shown} more object change(s)")
                        break
                    flds = ", ".join(f"{f.field}: {f.before!r} -> {f.after!r}"
                                     for f in o.fields if f.significance not in
                                     ("dynamic", "ignored", "counter"))[:160]
                    out.append(f"        {o.status.value:<8} {o.change:<8} {o.key}"
                               + (f"  {flds}" if flds else "")
                               + (f"  ({o.note})" if o.note else ""))
                    shown += 1
                if r.method in (RAW, CONFIG) and r.raw_diff:
                    for ln in r.raw_diff[:max_objects]:
                        out.append(f"        {ln}")
                    if len(r.raw_diff) > max_objects:
                        out.append(f"        ... {len(r.raw_diff) - max_objects} more line(s)")
        return out


# --------------------------------------------------------------------------- #
# Engine
# --------------------------------------------------------------------------- #
def _side(snap: Snapshot, dev: str, cmd: str, platform: str
          ) -> tuple[str | None, str, dict[str, Any], Any, str | None]:
    """(execution status, RAW, parser info, parsed data, note) of one side.

    A command that was not requested as a raw command but whose output was
    collected for a learn feature (``raw/``) is reused (Collect Once) and parsed
    offline here with the same selector; it is never executed again.
    """
    rec = snap.records().get(dev)
    if rec is not None and cmd in rec.commands:
        item_cap = rec.commands[cmd]
        outputs = snap.commands.get(dev, {})
        # The capture records the actual execution. A stale or skipped plan item
        # must not override a successful collection, nor turn a failed one green.
        status = item_cap.status.value
        if item_cap.ok and cmd not in outputs:
            status = "MISSING_DATA"
        plan_status = _plan_status(snap, dev, cmd)
        note = (f"collection plan {plan_status}; actual capture {status} used"
                if plan_status and plan_status != status else None)
        return (status, outputs.get(cmd, ""), _parser_info(snap, dev, cmd),
                snap.parsed.get(dev, {}).get(cmd), note)
    raw = snap.raw.get(dev, {}).get(cmd)
    if raw is None:
        st = _plan_status(snap, dev, cmd) if rec is not None else None
        return (st if st and st != "SUCCESS" else None), "", {}, None, None
    from ..parsing import get_selector

    outcome = get_selector().parse(platform, cmd, raw)
    info = {k: v for k, v in outcome.to_dict().items()
            if k in ("status", "parser", "parser_version", "schema", "normalization_version")
            and v is not None}
    return ("SUCCESS", raw, info, outcome.data if outcome.status.has_data else None,
            "reused from learn-feature evidence and parsed at comparison time")


def _plan_status(snap: Snapshot, dev: str, cmd: str) -> str | None:
    """Plan status is advisory; actual capture status takes precedence."""
    for item in (snap.plans.get(dev) or {}).get("items") or ():
        if cmd in (item.get("requested") or ()) or item.get("command") == cmd:
            st = item.get("status") or item.get("decision")
            if st:
                return "SUCCESS" if st == "RUN" else str(st)
    return None


def _parser_info(snap: Snapshot, dev: str, cmd: str) -> dict[str, Any]:
    info = dict((snap.parsing.get(dev) or {}).get(cmd) or {})
    return {k: info.get(k) for k in ("status", "parser", "parser_version", "schema",
                                     "normalization_version") if info.get(k) is not None}


def _is_good(value: Any) -> bool:
    if value is True:
        return True
    return isinstance(value, str) and value.strip().lower() in _GOOD


def _num(v: Any) -> float | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    return None


def _compare_objects(cc: CommandComparison, pre: Any, post: Any, policy: CommandPolicy,
                     same_parser: bool) -> None:
    from ..normalize import duration_seconds
    from ..parsing.schemas import field_policy

    entry = pre.catalog or post.catalog
    extra_dyn = {k.lower(): v for k, v in policy.dynamic.items()}.get(cc.command.lower(), {})
    crit = list(entry.critical) if entry is not None else []
    removed_status = S(entry.removed) if entry is not None and entry.removed else (
        S.WARNING if (entry is not None and entry.kind == "neighbor") else S.CHANGE)
    keys = list(dict.fromkeys([*pre.objects, *post.objects]))
    for key in keys:
        a, b = pre.objects.get(key), post.objects.get(key)
        if a is not None and b is None:
            rule = policy.rule_for(cc.device, cc.command, key, "*", "removed")
            oc = ObjectChange(key, "removed", removed_status, before=a)
            if rule is not None:
                oc.status, oc.expected, oc.note = S(rule.status), rule.expected, rule.reason
            elif removed_status is S.WARNING:
                oc.note = "object present in PRE is missing in POST"
            cc.objects.append(oc)
            cc.counts["removed"] += 1
            continue
        if a is None and b is not None:
            rule = policy.rule_for(cc.device, cc.command, key, "*", "added")
            oc = ObjectChange(key, "added", S.CHANGE, after=b)
            if rule is not None:
                oc.status, oc.expected, oc.note = S(rule.status), rule.expected, rule.reason
            cc.objects.append(oc)
            cc.counts["added"] += 1
            continue
        assert a is not None and b is not None
        changes: list[FieldChange] = []
        names = list(dict.fromkeys([*a, *b]))
        for fld in names:
            in_a, in_b = fld in a, fld in b
            va, vb = a.get(fld), b.get(fld)
            if in_a and in_b and va == vb:
                continue
            if (in_a != in_b) and not same_parser and not policy.strict_fields:
                continue  # the other backend does not report this field
            pol = extra_dyn.get(fld) or field_policy(entry, fld, command=cc.command)
            fc = FieldChange(fld, va, vb, pol)
            if policy.ignored(cc.command, key, fld):
                fc.significance = "ignored"
            elif pol == "volatile" or pol == "gauge":
                fc.significance = "dynamic"
            elif pol in ("counter", "error_counter") and _num(va) is not None \
                    and _num(vb) is not None:
                na, nb = _num(va), _num(vb)
                assert na is not None and nb is not None
                if nb < na:
                    fc.significance, fc.note = "warning", "counter decreased: reset or restart"
                elif pol == "error_counter" and nb - na > policy.error_counter_threshold:
                    fc.significance, fc.note = "warning", f"error counter increased by {nb - na:g}"
                else:
                    fc.significance = "counter"
            elif pol == "uptime":
                sa, sb = duration_seconds(va), duration_seconds(vb)
                if isinstance(sa, (int, float)) and isinstance(sb, (int, float)) and sb < sa:
                    fc.significance, fc.note = "warning", "uptime decreased: restart or flap"
                else:
                    fc.significance = "dynamic"
            rule = policy.rule_for(cc.device, cc.command, key, fld,
                                   _direction(va, vb, in_a, in_b))
            if rule is not None and fc.significance != "ignored":
                fc.significance = "expected" if rule.expected else {
                    "FAIL": "fail", "WARNING": "warning", "CHANGE": "change",
                    "PASS": "ignored"}[rule.status]
                fc.note = rule.reason or fc.note
            elif fc.significance == "change":
                for c in crit:
                    if fnmatch.fnmatchcase(fld, str(c.get("field"))) and \
                            _value_in(va, c.get("from") or ()) and \
                            not _value_in(vb, c.get("from") or ()):
                        fc.significance = "warning" if c.get("status", "WARNING") == \
                            "WARNING" else "fail" if c.get("status") == "FAIL" else "change"
                        fc.note = f"left {va!r}"
                        break
                else:
                    if any(fnmatch.fnmatchcase(fld.rsplit(".", 1)[-1], p)
                           for p in _STATE_FIELDS) and _is_good(va) and not _is_good(vb):
                        fc.significance, fc.note = "warning", f"state left {va!r}"
            changes.append(fc)
        if not changes:
            cc.counts["unchanged"] += 1
            continue
        sig = {f.significance for f in changes}
        cc.counts["dynamic"] += sum(f.significance == "dynamic" for f in changes)
        cc.counts["counter_changes"] += sum(f.significance == "counter" for f in changes)
        relevant = sig - {"dynamic", "ignored", "counter"}
        if not relevant:
            cc.counts["unchanged"] += 1
            if any(f.significance in ("counter", "dynamic") for f in changes):
                cc.objects.append(ObjectChange(key, "modified", S.PASS, changes[
                    :MAX_FIELD_CHANGES], note="telemetry only"))
            continue
        status = S.FAIL if "fail" in sig else S.WARNING if "warning" in sig else S.CHANGE
        expected = relevant == {"expected"}
        if expected:
            status = S.PASS
        cc.objects.append(ObjectChange(key, "modified", status, changes[:MAX_FIELD_CHANGES],
                                       expected=expected))
        cc.counts["modified"] += 1
    for oc in cc.objects:
        if oc.expected:
            cc.counts["expected"] += 1


def _direction(va: Any, vb: Any, in_a: bool, in_b: bool) -> str:
    if not in_a:
        return "added"
    if not in_b:
        return "removed"
    na, nb = _num(va), _num(vb)
    if na is not None and nb is not None:
        return "increased" if nb > na else "decreased"
    return "changed"


def _value_in(value: Any, choices: Iterable[Any]) -> bool:
    for c in choices:
        if isinstance(c, bool) or isinstance(value, bool):
            if value is c:
                return True
        elif str(value).strip().lower() == str(c).strip().lower():
            return True
    return False


def _rollup(cc: CommandComparison) -> SemanticStatus:
    statuses = [o.status for o in cc.objects if not o.expected]
    if not statuses:
        changed = [o for o in cc.objects if o.expected and o.status is not S.PASS]
        return S.EXPECTED if changed else S.PASS
    return worst(statuses, default=S.PASS)


def _raw_compare(cc: CommandComparison, before: str, after: str, policy: CommandPolicy
                 ) -> None:
    from ..rawnorm import normalize_raw_pair

    rules = {k.lower(): v for k, v in policy.raw_rules.items()}.get(cc.command.lower(), [])
    left, right, cc.telemetry = normalize_raw_pair(before, after, command=cc.command,
                                                     platform=cc.platform, rules=rules)
    a, b = left.split("\n"), right.split("\n")
    diff = [ln for ln in difflib.unified_diff(a, b, "PRE", "POST", n=0, lineterm="")
            if not ln.startswith(("---", "+++"))]
    cc.raw_diff = diff[:MAX_RAW_DIFF_LINES]
    if len(diff) > MAX_RAW_DIFF_LINES:
        cc.warnings.append(f"RAW diff truncated to {MAX_RAW_DIFF_LINES} lines")
    cc.counts["raw_added"] = sum(1 for ln in diff if ln.startswith("+"))
    cc.counts["raw_removed"] = sum(1 for ln in diff if ln.startswith("-"))


def compare_commands(pre: Snapshot, post: Snapshot, *, policy: CommandPolicy | None = None
                     ) -> CommandAssuranceReport:
    from ..collection.registry import get_registry
    from ..parsing.ospf_summary import parse_ospf_summary
    from ..parsing.schemas import NormalizedResult, compatible, normalize_result

    policy = policy or CommandPolicy()
    report = CommandAssuranceReport(policy=policy)
    rb, ra = pre.records(), post.records()
    evidence = set(pre.evidence_only) | set(post.evidence_only)
    for dev in sorted(set(rb) & set(ra)):
        pb, pa = rb[dev], ra[dev]
        if not (pb.connected and pa.connected):
            continue  # reported by the device-level comparison
        platform = pa.os or pb.os
        config_cmd = "show running-config"
        commands = set(pb.commands) | set(pa.commands)
        if (pb.backup is not None or pa.backup is not None
                or dev in pre.backups or dev in post.backups) and platform.lower() in {
                    "ios", "iosxe", "nxos", "eos"}:
            commands.add(config_cmd)
        for cmd in sorted(commands):
            cc = CommandComparison(device=dev, command=cmd, platform=platform)
            report.results.append(cc)
            eb, raw_b, ib, db, note_b = _side(pre, dev, cmd, platform)
            ea, raw_a, ia, da, note_a = _side(post, dev, cmd, platform)
            if cmd == config_cmd:
                if pb.backup is not None or dev in pre.backups:
                    eb = pb.backup.status.value if pb.backup else "SUCCESS"
                    raw_b = pre.backups.get(dev, "")
                    ib, note_b = {}, "configuration backup used"
                if pa.backup is not None or dev in post.backups:
                    ea = pa.backup.status.value if pa.backup else "SUCCESS"
                    raw_a = post.backups.get(dev, "")
                    ia, note_a = {}, "configuration backup used"
            cc.execution = {"pre": eb, "post": ea}
            cc.parser = {"pre": ib, "post": ia}
            for side, note in (("PRE", note_b), ("POST", note_a)):
                if note:
                    cc.warnings.append(f"{side}: {note}")
            if cmd in evidence and cmd != config_cmd:
                cc.status, cc.method = S.NOT_APPLICABLE, NONE
                cc.reasons.append("saved as evidence only (profile): not compared")
                continue
            if eb in _UNSUPPORTED and ea in _UNSUPPORTED:
                cc.status = S.NOT_APPLICABLE
                cc.reasons.append(f"not supported/applicable on the device ({eb} / {ea})")
                continue
            if eb != "SUCCESS" or ea != "SUCCESS":
                if cmd == config_cmd:
                    cc.method = CONFIG
                cc.status = S.UNVERIFIED
                cc.validation_status = "UNVERIFIED"
                cc.reasons.append(f"missing evidence: PRE {eb or 'not collected'}, "
                                  f"POST {ea or 'not collected'}")
                continue
            spec = get_registry().lookup(platform, cmd)
            if cmd == config_cmd or (spec is not None and spec.sensitive
                                     and "running-config" in spec.command):
                _config_compare(cc, raw_b, raw_a, policy)
                continue
            sb, sa = ib.get("status"), ia.get("status")
            ospf_summary = (platform.lower() in {"ios", "iosxe"} and
                            " ".join(cmd.lower().split()) == "show ip ospf database")
            if ospf_summary:
                from ..rawnorm import normalize_raw

                before_lsas = parse_ospf_summary(normalize_raw(raw_b, command=cmd))
                after_lsas = parse_ospf_summary(normalize_raw(raw_a, command=cmd))
                if before_lsas is not None and after_lsas is not None:
                    cc.method, cc.schema = STRUCTURED, "ospf.database.summary.v1"
                    cc.reasons.append("LSA summary compared from saved RAW; stored parser "
                                      "evidence is unchanged. LSA body is not validated.")
                    parser = "netfish:ospf_summary"
                    _compare_objects(
                        cc, NormalizedResult(cc.schema, parser, before_lsas),
                        NormalizedResult(cc.schema, parser, after_lsas), policy, True)
                    cc.status = _rollup(cc)
                    cc.validation_status = "VERIFIED"
                    continue
                cc.warnings.append("unrecognized OSPF summary format; using conservative RAW "
                                   "comparison instead of incomplete generic row identity")
            structured = False
            if not ospf_summary and sb in _MODEL and sa in _MODEL:
                nb = normalize_result(platform, cmd, ib.get("parser"), db if db is not None
                                      else {})
                na = normalize_result(platform, cmd, ia.get("parser"), da if da is not None
                                      else {})
                if sb == "VALID_EMPTY":
                    nb.schema, nb.normalization_version = na.schema, na.normalization_version
                if sa == "VALID_EMPTY":
                    na.schema, na.normalization_version = nb.schema, nb.normalization_version
                ok, why = compatible(nb, na)
                cc.warnings.extend(dict.fromkeys([*nb.warnings, *na.warnings]))
                if ok:
                    structured = True
                    cc.method, cc.schema = STRUCTURED, nb.schema
                    same = ib.get("parser") == ia.get("parser") or "VALID_EMPTY" in (sb, sa)
                    if not same:
                        cc.warnings.append(
                            f"PRE parsed by {ib.get('parser')}, POST by {ia.get('parser')}: "
                            f"compared through the common schema {nb.schema}")
                    _compare_objects(cc, nb, na, policy, same)
                    cc.status = _rollup(cc)
                    cc.validation_status = "VERIFIED"
                    if "PARTIALLY_PARSED" in (sb, sa):
                        _raw_compare(cc, raw_b, raw_a, policy)
                        if cc.raw_diff and cc.status is S.PASS:
                            cc.status = S.UNVERIFIED
                            cc.reasons.append("partially parsed and the RAW outputs differ in "
                                              "lines the parser did not read")
                        cc.validation_status = "UNVERIFIED"
                else:
                    cc.reasons.append(f"{why}; use 'netfish parser reparse' to parse both "
                                      "snapshots with the same parsers")
            if structured:
                continue
            # RAW fallback
            cc.method = RAW
            _raw_compare(cc, raw_b, raw_a, policy)
            cc.validation_status = "UNVERIFIED"
            not_struct = [f"PRE {sb or 'NO_PARSER'}", f"POST {sa or 'NO_PARSER'}"]
            if any(r.startswith("incompatible schemas") or "normalization versions" in r
                   for r in cc.reasons):
                cc.status = S.UNVERIFIED
            else:
                cc.status = S.CHANGE if cc.raw_diff else S.PASS
                cc.reasons.append(f"RAW comparison ({', '.join(not_struct)}): semantic "
                                  "validation UNVERIFIED")
                if "PARSE_ERROR" in (sb, sa):
                    cc.warnings.append("a parser failed on this output: see the parser "
                                       "coverage report")
    _apply_rules_status(report, policy)
    return report


def _config_compare(cc: CommandComparison, before: str, after: str,
                    policy: CommandPolicy) -> None:
    from ..config_tree import compare_config, parse_config
    from ..status import looks_like_cli_error

    cc.method, cc.schema = CONFIG, "config.hierarchy.v2"
    if (not before.strip() or not after.strip() or
            looks_like_cli_error(before) or looks_like_cli_error(after) or
            not parse_config(before) or not parse_config(after)):
        cc.status = S.UNVERIFIED
        cc.validation_status = "UNVERIFIED"
        cc.reasons.append("missing or invalid configuration evidence")
        return
    diffs = compare_config(before, after)
    for d in diffs:
        # Removals are warnings by default, FAIL only when a user rule requires it.
        status = S.WARNING if d.removed or d.change == "removed" or d.reordered else S.CHANGE
        rule = policy.rule_for(cc.device, cc.command, d.key, "configuration", d.change)
        if rule:
            status = S(rule.status)
        expected = bool(rule and rule.expected)
        note = (rule.reason if rule else "") or (
            "configuration removed or replaced; review impact" if status is S.WARNING
            else "configuration changed")
        if d.reordered:
            note = "ordered configuration changed sequence"
        payload = d.to_dict()
        payload.update(status=status.value, expected=expected, note=note)
        cc.config.append(payload)
        cc.objects.append(ObjectChange(d.key, d.change, status,
                          fields=[FieldChange("configuration", d.removed, d.added,
                                              significance="expected" if expected else
                                              status.value.lower(), note=note)],
                          note=note, expected=expected))
        cc.raw_diff.extend(f"- [{d.key}] {ln}" for ln in d.removed)
        cc.raw_diff.extend(f"+ [{d.key}] {ln}" for ln in d.added)
        cc.counts[d.change] += 1
    cc.counts["sections_changed"] = len(diffs)
    cc.status = _rollup(cc)
    cc.validation_status = "VERIFIED"
    cc.reasons.append("hierarchical configuration diff; known secrets masked; "
                      "review impact against operational checks")


def _apply_rules_status(report: CommandAssuranceReport, policy: CommandPolicy) -> None:
    """Commands named by a rule get a validation status (PASS / FAIL)."""
    if not policy.rules:
        return
    for r in report.results:
        hit = [rule for rule in policy.rules
               if fnmatch.fnmatchcase(r.device, rule.device)
               and fnmatch.fnmatchcase(r.command.lower(), rule.command.lower())]
        if not hit or r.validation_status == "UNVERIFIED":
            continue
        r.validation_status = "FAIL" if r.status is S.FAIL else "PASS"


__all__ = ["CONFIG", "RAW", "STRUCTURED", "CommandAssuranceReport", "CommandComparison",
           "CommandPolicy", "CommandPolicyError", "CommandRule", "FieldChange",
           "ObjectChange", "compare_commands"]

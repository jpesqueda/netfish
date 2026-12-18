"""Parser coverage of a snapshot: where to extend Netfish next.

Built only from what the snapshot recorded (collection plans, parser selection
outcomes and model metadata). Four groups are never mixed:

* **collection**: executed / unsupported or not applicable / failed (timeout,
  connection, authorization...) - a command the device does not support is not
  a parsing problem;
* **parsing** of the executed commands: parsed, partially parsed, valid empty,
  no parser, parse error, RAW only (sensitive or declared RAW);
* **models**: complete / partial / failed / empty learn models;
* **semantic**: models with semantic rules vs. models compared as plain diffs.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..snapshot import Snapshot

PARSE_KEYS = ("PARSED", "PARTIALLY_PARSED", "VALID_EMPTY", "NO_PARSER", "PARSE_ERROR",
              "RAW_ONLY", "UNSUPPORTED")
#: how the parser coverage percentage is computed (also in docs/parser-coverage.md)
COVERAGE_FORMULA = ("(PARSED + VALID_EMPTY) / eligible collections; eligible = commands "
                    "executed successfully that are meant to be parsed (RAW_ONLY evidence such "
                    "as the running-config, unsupported commands and failed collections are "
                    "excluded). PARTIALLY_PARSED counts as not covered.")
UNSUPPORTED = ("UNSUPPORTED", "NOT_APPLICABLE", "SKIPPED")
FAILED = ("TIMEOUT", "AUTH_ERROR", "CONNECTION_ERROR", "AUTHORIZATION_ERROR",
          "COMMAND_ERROR")


def snapshot_coverage(snap: Snapshot) -> dict[str, Any]:
    from ..semantic.rules import RULES

    devices: dict[str, Any] = {}
    by_platform: dict[str, Counter[str]] = defaultdict(Counter)
    by_feature: dict[str, Counter[str]] = defaultdict(Counter)
    commands_without_parser: Counter[tuple[str, str]] = Counter()
    unsupported: list[dict[str, Any]] = []
    records = snap.records()
    for dev, rec in sorted(records.items()):
        plat = rec.os or "?"
        plan = snap.plans.get(dev) or {}
        parsing = snap.parsing.get(dev) or {}
        c: Counter[str] = Counter()
        for item in plan.get("items") or ():
            st = item.get("status") or item.get("decision")
            if item.get("decision") in ("NOT_APPLICABLE", "UNSUPPORTED", "SKIPPED") or \
                    st in UNSUPPORTED:
                c["unsupported"] += 1
                unsupported.append({"device": dev, "platform": plat,
                                    "command": item.get("command"),
                                    "status": st, "reason": item.get("reason")
                                    or item.get("error")})
            elif st == "SUCCESS":
                c["executed"] += 1
            elif st in FAILED:
                c["failed"] += 1
                c[f"failed_{st.lower()}"] += 1
        if not plan:  # snapshots older than 0.3.1: derive from the capture record
            for item in rec.commands.values():
                c["executed" if item.ok else "failed"] += 1
        for cmd, out in parsing.items():
            st = str(out.get("status"))
            c[f"parse_{st.lower()}"] += 1
            by_platform[plat][st] += 1
            if st in ("NO_PARSER", "PARSE_ERROR", "PARTIALLY_PARSED"):
                commands_without_parser[(plat, f"{cmd} [{st}]")] += 1
        for feat, meta in (snap.models.get(dev) or {}).items():
            comp = str(meta.get("completeness", "?"))
            by_feature[feat][comp] += 1
            kind = ("counter_deltas" if feat == "interface_counters" else
                    "semantic_rules" if feat in RULES else "plain_diff")
            by_feature[feat][kind] += 1
            c[f"model_{comp.lower()}"] += 1
        parsed_ok = c["parse_parsed"] + c["parse_valid_empty"]
        total_parse = sum(c[f"parse_{k.lower()}"] for k in PARSE_KEYS
                          if k not in ("RAW_ONLY", "UNSUPPORTED"))
        devices[dev] = {"platform": plat, "counts": dict(c),
                        "parse_coverage": round(100.0 * parsed_ok / total_parse, 1)
                        if total_parse else None}
    plat_out = {}
    for plat, cnt in sorted(by_platform.items()):
        total = sum(v for k, v in cnt.items() if k not in ("RAW_ONLY", "UNSUPPORTED"))
        ok = cnt["PARSED"] + cnt["VALID_EMPTY"]
        plat_out[plat] = {**{k: cnt.get(k, 0) for k in PARSE_KEYS},
                          "coverage": round(100.0 * ok / total, 1) if total else None}
    extra = _breakdowns(snap)
    return {
        "snapshot_id": snap.snapshot_id,
        **extra,
        "devices": devices,
        "by_platform": plat_out,
        "by_feature": {f: dict(c) for f, c in sorted(by_feature.items())},
        "to_extend": [{"platform": p, "command": cmd, "devices": n}
                      for (p, cmd), n in commands_without_parser.most_common()],
        "unsupported": unsupported,
    }


def _pct(ok: int, total: int) -> float | None:
    return round(100.0 * ok / total, 1) if total else None


def _breakdowns(snap: Snapshot) -> dict[str, Any]:
    """0.3.2: totals and coverage per device model, command and parser backend."""
    totals: Counter[str] = Counter()
    by_backend: Counter[str] = Counter()
    by_model: dict[str, Counter[str]] = defaultdict(Counter)
    by_command: dict[str, Counter[str]] = defaultdict(Counter)
    records = snap.records()
    for dev, rec in records.items():
        model = str((snap.identities.get(dev) or {}).get("model")
                    or (snap.identities.get(dev) or {}).get("platform_model") or "unknown")
        parsing = snap.parsing.get(dev) or {}
        for cmd, item in rec.commands.items():
            totals["requested"] += 1
            if not item.ok:
                st = item.status.value
                key = "unsupported" if st in ("UNSUPPORTED", "NOT_APPLICABLE") else "failed"
                totals[key] += 1
                by_command[cmd][key] += 1
                continue
            totals["collected"] += 1
            out = parsing.get(cmd) or {}
            st = str(out.get("status") or "NO_PARSER")
            totals[st] += 1
            by_command[cmd][st] += 1
            by_model[model][st] += 1
            if out.get("parser") and st in ("PARSED", "PARTIALLY_PARSED", "VALID_EMPTY"):
                by_backend[str(out["parser"]).split(":", 1)[0]] += 1
            elif st == "VALID_EMPTY":
                by_backend["feature-not-enabled"] += 1

    def cov(c: Counter[str]) -> float | None:
        eligible = sum(c[k] for k in ("PARSED", "PARTIALLY_PARSED", "VALID_EMPTY",
                                      "NO_PARSER", "PARSE_ERROR"))
        return _pct(c["PARSED"] + c["VALID_EMPTY"], eligible)

    summary = {
        "total_requested": totals["requested"],
        "successful_collections": totals["collected"],
        "failed_collections": totals["failed"],
        "unsupported": totals["unsupported"] + totals["UNSUPPORTED"],
        "parsed": totals["PARSED"], "valid_empty": totals["VALID_EMPTY"],
        "partially_parsed": totals["PARTIALLY_PARSED"], "raw_only": totals["RAW_ONLY"],
        "no_parser": totals["NO_PARSER"], "parse_errors": totals["PARSE_ERROR"],
        "eligible": sum(totals[k] for k in ("PARSED", "PARTIALLY_PARSED", "VALID_EMPTY",
                                            "NO_PARSER", "PARSE_ERROR")),
        "parser_coverage": cov(totals),
        "formula": COVERAGE_FORMULA,
    }
    return {
        "summary": summary,
        "by_backend": dict(sorted(by_backend.items())),
        "by_model": {m: {**dict(c), "coverage": cov(c)} for m, c in sorted(by_model.items())},
        "by_command": {cmd: {**dict(c), "coverage": cov(c)}
                       for cmd, c in sorted(by_command.items())},
    }


__all__ = ["COVERAGE_FORMULA", "snapshot_coverage"]

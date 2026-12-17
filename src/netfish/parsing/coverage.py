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
              "RAW_ONLY")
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
        total_parse = sum(c[f"parse_{k.lower()}"] for k in PARSE_KEYS if k != "RAW_ONLY")
        devices[dev] = {"platform": plat, "counts": dict(c),
                        "parse_coverage": round(100.0 * parsed_ok / total_parse, 1)
                        if total_parse else None}
    plat_out = {}
    for plat, cnt in sorted(by_platform.items()):
        total = sum(v for k, v in cnt.items() if k != "RAW_ONLY")
        ok = cnt["PARSED"] + cnt["VALID_EMPTY"]
        plat_out[plat] = {**{k: cnt.get(k, 0) for k in PARSE_KEYS},
                          "coverage": round(100.0 * ok / total, 1) if total else None}
    return {
        "snapshot_id": snap.snapshot_id,
        "devices": devices,
        "by_platform": plat_out,
        "by_feature": {f: dict(c) for f, c in sorted(by_feature.items())},
        "to_extend": [{"platform": p, "command": cmd, "devices": n}
                      for (p, cmd), n in commands_without_parser.most_common()],
        "unsupported": unsupported,
    }


__all__ = ["snapshot_coverage"]

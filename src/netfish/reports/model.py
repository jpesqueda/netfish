"""Report model shared by every output format."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..exceptions import NetfishError
from ..redaction import RedactionMode, Sanitizer
from ..redaction import scrub as _scrub
from ..status import ExitCode, ResultStatus, worst_exit

if TYPE_CHECKING:
    from ..snapshot import ComparisonReport, Snapshot

R = ResultStatus
FORMATS = ("json", "html", "xlsx", "junit")
_CAPTURE_STATUS = {ExitCode.OK: R.PASS, ExitCode.INCOMPLETE: R.PARTIAL,
                   ExitCode.COLLECTION_FAILED: R.ERROR}
_EXIT = {R.PASS: ExitCode.OK, R.SKIP: ExitCode.OK, R.EXPECTED: ExitCode.OK,
         R.WARNING: ExitCode.OK, R.CHANGE: ExitCode.FAILED, R.FAIL: ExitCode.FAILED,
         R.PARTIAL: ExitCode.INCOMPLETE, R.UNSUPPORTED: ExitCode.INCOMPLETE,
         R.ERROR: ExitCode.COLLECTION_FAILED}


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def scrub(value: Any) -> Any:
    """Mask secrets in every string of a JSON-like structure."""
    return _scrub(value, "redacted")


def sanitizer_for(*snaps: Snapshot | None) -> Sanitizer:
    """A :class:`~netfish.redaction.Sanitizer` that knows the snapshots' names and serials."""
    hosts: set[str] = set()
    serials: set[str] = set()
    for snap in snaps:
        if snap is None:
            continue
        hosts.update(snap.devices)
        for ident in (snap.identities or {}).values():
            hosts.update(str(ident.get(k)) for k in ("hostname", "fqdn") if ident.get(k))
            if ident.get("serial_number"):
                serials.add(str(ident["serial_number"]))
            serials.update(str(x) for x in ident.get("stack_serials") or [] if x)
        for feats in snap.features.values():
            plat = feats.get("platform") or {}
            if isinstance(plat, dict):
                if plat.get("hostname"):
                    hosts.add(str(plat["hostname"]))
                if plat.get("serial"):
                    serials.add(str(plat["serial"]))
    return Sanitizer(hostnames=hosts, serials=serials)


def _integrity(snap: Snapshot | None) -> dict[str, Any] | None:
    if snap is None or snap.integrity is None:
        return None
    return snap.integrity.to_dict()


def _snapshot_info(snap: Snapshot | None, path: Path | None) -> dict[str, Any] | None:
    if snap is None:
        return None
    return {**snap.metadata(), "path": str(path) if path else "", "summary": snap.summary(),
            "status": snap.status.value}


def _devices(pre: Snapshot | None, post: Snapshot) -> list[dict[str, Any]]:
    pre_recs = pre.records() if pre is not None else {}
    post_recs = post.records()
    rows = []
    for dev in sorted(set(pre_recs) | set(post_recs)):
        row: dict[str, Any] = {"device": dev}
        for side, recs in (("pre", pre_recs), ("post", post_recs)):
            rec = recs.get(dev)
            if rec is None:
                row[f"{side}_status"] = "-" if side == "pre" and pre is None else "NOT COLLECTED"
                continue
            items = rec._items()
            row["os"] = row.get("os") or rec.os
            row[f"{side}_status"] = rec.status.value
            row[f"{side}_items"] = f"{sum(1 for i in items if i.ok)}/{len(items)}"
            if rec.error:
                row[f"{side}_error"] = rec.error
        rows.append(row)
    return rows


def _changes(comp: ComparisonReport) -> list[dict[str, Any]]:
    rows = []
    groups: list[tuple[str, str, str, Iterable[Any]]] = []
    for dev, feats in sorted(comp.diffs.items()):
        groups += [(dev, "feature", f, d) for f, d in sorted(feats.items())]
    for dev, cmds in sorted(comp.command_diffs.items()):
        groups += [(dev, "command", c, d) for c, d in sorted(cmds.items())]
    groups += [(dev, "config", "running-config", d)
               for dev, d in sorted(comp.config_diffs.items())]
    for dev, scope, name, diff in groups:
        for ch in diff:
            rows.append({"device": dev, "scope": scope, "name": name, "kind": ch.kind,
                         "path": ".".join(map(str, ch.path)), "before": _text(ch.before),
                         "after": _text(ch.after)})
    return rows


def build_report(post: Snapshot, *, pre: Snapshot | None = None,
                 comparison: ComparisonReport | None = None,
                 validation: Mapping[str, Any] | None = None,
                 post_path: Path | None = None, pre_path: Path | None = None,
                 title: str | None = None,
                 redaction: RedactionMode = "redacted",
                 include_legacy_views: bool = True) -> dict[str, Any]:
    """The report model: plain JSON-compatible data, secrets masked.

    Every output format (console, JSON, HTML, Excel, JUnit) is rendered from
    this one model, so their statuses always agree. ``redaction="sanitized"``
    also replaces hostnames, addresses and serial numbers with placeholders;
    the snapshots themselves are never modified.

    The overall status never hides a collection problem: a POST capture that is
    incomplete makes the report at least PARTIAL, an unreachable device ERROR.
    """
    from .. import __version__

    if comparison is None and pre is not None:
        from ..snapshot import compare
        comparison = compare(pre, post, verify=False)
    statuses = [_CAPTURE_STATUS.get(post.exit_code(), R.ERROR)]
    if pre is not None:
        statuses.append(_CAPTURE_STATUS.get(pre.exit_code(), R.ERROR))
    if validation is not None:
        statuses.append(R(validation["status"]))
    elif comparison is not None:
        statuses.append(comparison.status)
    semantic = getattr(comparison, "semantic", None) if comparison is not None else None
    sem_status = semantic.status.value if semantic is not None else None
    # the semantic (assurance) result can only make the report stricter, like the exit
    # code of ``netfish compare``: it applies when nothing else flagged the activity.
    # A validation run (expected changes, rules) is the user's own judgment and keeps
    # driving the status; the assurance section still shows every finding.
    if validation is None and sem_status in ("FAIL", "UNVERIFIED", "WARNING") and \
            R.worst(statuses) in (R.PASS, R.SKIP, R.WARNING):
        statuses.append({"FAIL": R.FAIL, "UNVERIFIED": R.PARTIAL,
                         "WARNING": R.WARNING}[sem_status])
    command_status = getattr(comparison, "command_status", None)
    if validation is None and command_status in ("FAIL", "UNVERIFIED", "WARNING", "CHANGE"):
        statuses.append({"FAIL": R.FAIL, "UNVERIFIED": R.PARTIAL,
                         "WARNING": R.WARNING, "CHANGE": R.CHANGE}[command_status])
    status = R.worst(statuses)
    exit_code = worst_exit(*(_EXIT[s] for s in statuses))
    if validation is not None:
        exit_code = worst_exit(exit_code, ExitCode(int(validation.get("exit_code", 0))))
    change_id = post.change_id or (pre.change_id if pre is not None else None)
    report = {
        "title": title or (f"Change {change_id}" if change_id else "Netfish report"),
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "netfish_version": __version__,
        "change_id": change_id,
        "status": status.value,
        "exit_code": int(exit_code),
        "assurance_status": sem_status,
        "snapshots": {"pre": _snapshot_info(pre, pre_path),
                      "post": _snapshot_info(post, post_path)},
        "devices": _devices(pre, post),
        "comparison": None if comparison is None else {
            "status": comparison.status.value, "compared": comparison.compared,
            "changes": _changes(comparison),
            "issues": [i.to_dict() | {"text": str(i)} for i in comparison.issues],
            "warnings": list(comparison.warnings)},
        "validation": None if validation is None else {
            "status": validation["status"], "counts": dict(validation.get("counts", {})),
            "coverage": validation.get("coverage"),
            "results": list(validation.get("results", []))},
        "integrity": {"pre": _integrity(pre), "post": _integrity(post)},
        "compatibility": None if comparison is None else comparison.compatibility,
        "identities": {**(pre.identities if pre is not None else {}), **post.identities},
        "redaction": redaction,
    }
    report["tree"] = _tree(pre, post, comparison, report, include_legacy_views=include_legacy_views)
    report["health"] = _health(post)
    report["assurance"] = _assurance(semantic)
    report["parser_coverage"] = _coverage(post)
    report["command_comparison"] = _command_comparison(pre, post, comparison)
    report["collection"] = _collection(pre, post)
    report["summary"] = _summary(report)
    sanitizer = sanitizer_for(pre, post) if redaction == "sanitized" else None
    return _scrub(report, redaction, sanitizer)  # type: ignore[no-any-return]


# --------------------------------------------------------------------------- #
# Tree model (HTML tree view, JSON): device -> feature -> object, raw commands
# --------------------------------------------------------------------------- #
#: neutral label for an item collected without a PRE to compare against
COLLECTED = "COLLECTED"
_CAP_TO_RESULT = {"SUCCESS": R.PASS, "PARTIAL": R.PARTIAL, "MISSING_DATA": R.PARTIAL,
                  "EMPTY_OUTPUT": R.PARTIAL, "INCOMPLETE_OUTPUT": R.PARTIAL,
                  "UNSUPPORTED": R.UNSUPPORTED, "COMMAND_NOT_SUPPORTED": R.UNSUPPORTED}
MAX_RAW_LINES = 5000


def _cap_result(status: str) -> R:
    return _CAP_TO_RESULT.get(status, R.ERROR)


def _worst(statuses: Iterable[str]) -> str:
    vals = [s for s in statuses if s and s != COLLECTED]
    if not vals:
        return COLLECTED
    return R.worst(R(v) for v in vals).value


def _side_by_side(before: str, after: str) -> list[list[str]]:
    """[[tag, pre_line, post_line], ...] from difflib; never invents lines."""
    import difflib

    a, b = before.splitlines()[:MAX_RAW_LINES], after.splitlines()[:MAX_RAW_LINES]
    rows: list[list[str]] = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            rows += [["equal", a[i], b[j]] for i, j in zip(range(i1, i2), range(j1, j2),
                                                          strict=True)]
        elif tag == "replace":
            n = max(i2 - i1, j2 - j1)
            for k in range(n):
                left = a[i1 + k] if i1 + k < i2 else None
                right = b[j1 + k] if j1 + k < j2 else None
                kind = "replace" if left is not None and right is not None else (
                    "delete" if right is None else "insert")
                rows.append([kind, left or "", right or ""])
        elif tag == "delete":
            rows += [["delete", a[i], ""] for i in range(i1, i2)]
        else:
            rows += [["insert", "", b[j]] for j in range(j1, j2)]
    return rows


def _unified(before: str, after: str, name: str) -> str:
    import difflib

    return "\n".join(difflib.unified_diff(
        before.splitlines()[:MAX_RAW_LINES], after.splitlines()[:MAX_RAW_LINES],
        f"PRE/{name}", f"POST/{name}", lineterm=""))


def _tree(pre: Snapshot | None, post: Snapshot, comp: ComparisonReport | None,
          report: Mapping[str, Any], *, include_legacy_views: bool = True) -> list[dict[str, Any]]:
    results = list((report.get("validation") or {}).get("results") or [])
    changes = list((report.get("comparison") or {}).get("changes") or [])
    issues = list((report.get("comparison") or {}).get("issues") or [])
    expected = {(r.get("device"), r.get("feature"), r.get("path")) for r in results
                if r.get("status") == "EXPECTED" and r.get("source") == "expected"}
    pre_recs = pre.records() if pre is not None else {}
    post_recs = post.records()
    tree = []
    for dev in sorted(set(pre_recs) | set(post_recs)):
        prec, qrec = pre_recs.get(dev), post_recs.get(dev)
        dev_results = [r for r in results if r.get("device") == dev]
        dev_changes = [c | {"expected": (dev, c["name"] if c["scope"] != "config" else
                                         "config", c["path"]) in expected}
                       for c in changes if c.get("device") == dev]
        dev_issues = [i for i in issues if i.get("device") == dev]

        def node_status(kind: str, name: str, cap_pre: Any, cap_post: Any,
                        dev_results: list[dict[str, Any]] = dev_results,
                        dev_changes: list[dict[str, Any]] = dev_changes,
                        dev_issues: list[dict[str, Any]] = dev_issues) -> str:
            feat = "config" if kind == "config" else name
            own = [r["status"] for r in dev_results if r.get("feature") == feat]
            if own:
                return _worst(own)
            caps = [c.status.value for c in (cap_pre, cap_post) if c is not None]
            bad = [_cap_result(c).value for c in caps if _cap_result(c) is not R.PASS]
            if comp is None:
                return _worst(bad) if bad else COLLECTED
            iss = [_cap_result(i["status"]).value for i in dev_issues if i.get("name") == name]
            if iss or bad:
                return _worst([*iss, *bad])
            mine = [c for c in dev_changes if c["name"] == name and c["scope"] == kind]
            if mine:
                return R.EXPECTED.value if all(c["expected"] for c in mine) else R.CHANGE.value
            return R.PASS.value

        features = []
        names = sorted({*(prec.features if prec else {}), *(qrec.features if qrec else {}),
                        *(r.get("feature") for r in dev_results
                          if r.get("feature") not in (None, "config", "connect"))})
        for name in names:
            fchanges = [c for c in dev_changes if c["scope"] == "feature" and c["name"] == name]
            objects: dict[str, list[dict[str, Any]]] = {}
            for c in fchanges:
                objects.setdefault(c["path"].split(".")[0] if c["path"] else "-", []).append(c)
            fresults = [r for r in dev_results if r.get("feature") == name]
            obj_nodes = []
            for obj, chs in sorted(objects.items()):
                ores = [r["status"] for r in fresults
                        if str(r.get("path", "")).split(".")[0] == obj]
                st = _worst(ores) if ores else (
                    R.EXPECTED.value if all(c["expected"] for c in chs) else R.CHANGE.value)
                obj_nodes.append({"name": obj, "status": st, "changes": chs})
            features.append({
                "name": name,
                "status": node_status("feature", name,
                                      prec.features.get(name) if prec else None,
                                      qrec.features.get(name) if qrec else None),
                "capture": {"pre": prec.features[name].status.value
                            if prec and name in prec.features else None,
                            "post": qrec.features[name].status.value
                            if qrec and name in qrec.features else None},
                "objects": obj_nodes, "results": fresults, "changes": fchanges})
        commands = []
        pre_cmds = pre.commands.get(dev, {}) if pre is not None else {}
        post_cmds = post.commands.get(dev, {})
        for name in sorted({*(prec.commands if prec else {}), *(qrec.commands if qrec else {}),
                            *pre_cmds, *post_cmds}):
            before, after = pre_cmds.get(name), post_cmds.get(name)
            if " ".join(name.lower().split()) in {
                "show running-config", "show configuration | display set",
            }:
                before, after = None, None
            node: dict[str, Any] = {
                "name": name,
                "status": node_status("command", name,
                                      prec.commands.get(name) if prec else None,
                                      qrec.commands.get(name) if qrec else None),
                "pre": before, "post": after,
                "evidence_only": name in (post.evidence_only or [])}
            if include_legacy_views and before is not None and after is not None:
                node["side_by_side"] = _side_by_side(before, after)
                node["unified"] = _unified(before, after, name)
                node["changed"] = before != after
            commands.append(node)
        config: dict[str, Any] | None = None
        cfg_pre = pre.backups.get(dev) if pre is not None else None
        cfg_post = post.backups.get(dev)
        if cfg_pre is not None or cfg_post is not None:
            config = {"status": node_status("config", "running-config",
                                            prec.backup if prec else None,
                                            qrec.backup if qrec else None),
                      "changes": [c for c in dev_changes if c["scope"] == "config"],
                      "unified": None}
        rec = qrec or prec
        assert rec is not None
        connect = [] if rec.connected else [_cap_result(rec.connect_status.value).value]
        conn_results = [r["status"] for r in dev_results if r.get("feature") == "connect"]
        status = _worst([*connect, *conn_results, *(str(f["status"]) for f in features),
                         *(c["status"] for c in commands),
                         *([config["status"]] if config else [])])
        ident = {**(pre.identities.get(dev, {}) if pre is not None else {}),
                 **post.identities.get(dev, {})}
        tree.append({
            "device": dev, "os": rec.os, "status": status,
            "address": ident.get("management_ip"),
            "model": ident.get("model") or ((post.features.get(dev) or {}).get("platform")
                                            or {}).get("model"),
            "identity": ident,
            "discovery": post.discovery.get(dev) or (pre.discovery.get(dev) if pre else None),
            "capabilities": sorted(k for k, v in (post.capabilities.get(dev) or {}).items()
                                   if isinstance(v, dict) and v.get("state") == "ENABLED"),
            "collection_error": rec.error, "skipped": list(rec.skipped),
            "features": features, "commands": commands, "config": config})
    return tree


#: report section of each semantic feature (enterprise HTML sections)
SECTIONS = (
    ("identity", "Device identity"), ("interfaces", "Interfaces"), ("stp", "STP"),
    ("etherchannel", "EtherChannel"), ("vlan", "VLAN"), ("routing", "Routing"),
    ("bgp", "BGP"), ("ospf", "OSPF"), ("cdp", "CDP"), ("lldp", "LLDP"),
    ("hardware", "Hardware"), ("environment", "Environment"), ("security", "Security"),
    ("counters", "Counter deltas"), ("system", "System"), ("other", "Other"))
_SECTION_OF = {
    "identity": "identity", "platform": "identity",
    "interface": "interfaces", "interface_detail": "interfaces",
    "interface_status": "interfaces", "switchport": "interfaces", "trunk": "interfaces",
    "transceiver": "hardware", "inventory": "hardware", "stack": "hardware",
    "stp": "stp", "etherchannel": "etherchannel", "vlan": "vlan", "mac_table": "vlan",
    "routing": "routing", "arp": "routing", "eigrp": "routing", "hsrp": "routing",
    "vrrp": "routing", "vrf": "routing", "bgp": "bgp", "ospf": "ospf", "cdp": "cdp",
    "lldp": "lldp", "environment": "environment", "poe": "environment",
    "port_security": "security", "auth_sessions": "security", "dhcp_snooping": "security",
    "dhcp_snooping_bindings": "security", "dai": "security", "device_tracking": "security",
    "interface_counters": "counters", "show interfaces counters errors": "counters",
    "ntp": "system", "logging": "system",
}
#: severity of each semantic status (report filter)
SEVERITY = {"FAIL": "critical", "UNVERIFIED": "major", "WARNING": "major", "CHANGE": "minor",
            "PASS": "info", "NOT_APPLICABLE": "info"}


def section_of(feature: str) -> str:
    return _SECTION_OF.get(feature, "other")


def _assurance(semantic: Any) -> dict[str, Any] | None:
    """Semantic comparison (identity, rules, counter deltas) for the report."""
    if semantic is None:
        return None
    data = semantic.to_dict()
    data.pop("policy", None)
    findings: list[dict[str, Any]] = []
    features: list[dict[str, Any]] = []
    for dev, d in sorted(data.get("devices", {}).items()):
        for name, fr in sorted((d.get("features") or {}).items()):
            sec = section_of(name)
            features.append({"device": dev, "feature": name, "section": sec,
                             "status": fr["status"], "method": fr.get("method"),
                             "note": fr.get("note"),
                             "findings": sum(1 for f in fr.get("findings") or []
                                             if f["status"] not in ("PASS", "NOT_APPLICABLE"))})
            for f in fr.get("findings") or []:
                if f["status"] in ("PASS", "NOT_APPLICABLE"):
                    continue
                findings.append({**f, "device": dev, "feature": name, "section": sec,
                                 "severity": SEVERITY.get(f["status"], "info"),
                                 "pre": _text(f.get("pre")), "post": _text(f.get("post"))})
    order = {"FAIL": 0, "UNVERIFIED": 1, "WARNING": 2, "CHANGE": 3}
    findings.sort(key=lambda f: (order.get(f["status"], 9), f["device"], f["feature"]))
    counters = [c | {"severity": SEVERITY.get(c.get("result") or "", "info")}
                for d in data.get("devices", {}).values() for c in d.get("counters") or []]
    return {"status": data.get("status"), "counts": data.get("counts"),
            "devices": [{"device": dev, "status": d.get("status"),
                         "identity": d.get("identity"), "reloaded": d.get("reloaded"),
                         "elapsed": d.get("elapsed"),
                         "counters_evaluated": d.get("counters_evaluated"),
                         "counters_total": d.get("counters_total")}
                        for dev, d in sorted(data.get("devices", {}).items())],
            "features": features, "findings": findings, "counters": counters,
            "unverified": [f for f in features if f["status"] == "UNVERIFIED"],
            "sections": [{"id": k, "title": t} for k, t in SECTIONS]}


MAX_REPORT_RAW_LINES = 2000


def _clip(text: str | None) -> str | None:
    if text is None:
        return None
    lines = text.splitlines()
    if len(lines) <= MAX_REPORT_RAW_LINES:
        return text
    return "\n".join(lines[:MAX_REPORT_RAW_LINES]) + \
        f"\n... ({len(lines) - MAX_REPORT_RAW_LINES} more lines in the snapshot)"


def _command_comparison(pre: Snapshot | None, post: Snapshot,
                        comparison: ComparisonReport | None) -> dict[str, Any] | None:
    """0.3.2 per device and command: execution, parser, comparison and validation,
    with PRE/POST RAW and parsed data (masked like every other report string)."""
    ca = getattr(comparison, "command_assurance", None) if comparison is not None else None
    if ca is None:
        return None
    from ..collection.registry import get_registry

    data: dict[str, Any] = dict(ca.to_dict())
    for r in data["results"]:
        dev, cmd = r["device"], r["command"]
        spec = get_registry().lookup(r.get("platform") or "", cmd)
        sensitive = bool(spec is not None and spec.sensitive) or " ".join(cmd.lower().split()) in {
            "show running-config", "show configuration | display set",
        }
        for side, snap in (("pre", pre), ("post", post)):
            if snap is None:
                continue
            raw = snap.commands.get(dev, {}).get(cmd)
            r[f"{side}_raw"] = None if sensitive else _clip(raw)
            if sensitive:
                r[f"{side}_raw_note"] = "sensitive output: not included in reports"
            parsed = snap.parsed.get(dev, {}).get(cmd)
            r[f"{side}_parsed"] = None if sensitive or parsed is None else _clip(json.dumps(
                parsed, indent=2, ensure_ascii=False, sort_keys=True, default=str))
        backends = {str(((r.get("parser") or {}).get(s) or {}).get("parser") or "")
                    .split(":", 1)[0] or "none" for s in ("pre", "post")}
        r["backends"] = sorted(backends)
    return data


def _coverage(post: Snapshot) -> dict[str, Any] | None:
    from ..parsing.coverage import snapshot_coverage

    try:
        return snapshot_coverage(post)
    except Exception as exc:  # informational
        return {"error": f"{type(exc).__name__}: {exc}"}


def _collection(pre: Snapshot | None, post: Snapshot) -> dict[str, Any]:
    """Plan counts, unsupported commands and command statuses (no RAW, no secrets)."""
    out: dict[str, Any] = {}
    for side, snap in (("pre", pre), ("post", post)):
        if snap is None:
            continue
        unsupported = []
        statuses: dict[str, int] = {}
        for dev, items in (snap.evidence or {}).items():
            for ev in items or []:
                st = str(ev.get("status"))
                statuses[st] = statuses.get(st, 0) + 1
                if st in ("UNSUPPORTED", "NOT_APPLICABLE"):
                    unsupported.append({"device": dev, "command": ev.get("requested"),
                                        "status": st})
        out[side] = {"plans": {dev: (p.get("counts") or {}) for dev, p in
                               (snap.plans or {}).items()},
                     "command_statuses": statuses, "unsupported": unsupported,
                     "attempts": list(snap.attempts or [])}
    return out


def _health(post: Snapshot) -> dict[str, Any] | None:
    from ..health import assess

    try:
        return assess(post).to_dict()
    except Exception as exc:  # health is informational in activity reports
        return {"error": f"{type(exc).__name__}: {exc}"}


def _summary(report: Mapping[str, Any]) -> dict[str, Any]:
    """Counts by kind; device, validation and change counts are never mixed."""
    def count(values: Iterable[str]) -> dict[str, int]:
        out: dict[str, int] = {}
        for v in values:
            out[v] = out.get(v, 0) + 1
        return out

    tree = report.get("tree") or []
    val = report.get("validation") or {}
    comp = report.get("comparison") or {}
    changes = comp.get("changes") or []
    return {
        "devices": {"total": len(tree), "by_status": count(d["status"] for d in tree)},
        "validations": {"total": len(val.get("results") or []),
                        "by_status": count(r["status"] for r in val.get("results") or [])},
        "changes": {"total": len(changes), "by_scope": count(c["scope"] for c in changes),
                    "expected": sum(1 for d in tree for f in d["features"]
                                    for c in f["changes"] if c.get("expected"))},
        "collection_errors": sum(1 for d in tree if d["collection_error"])
        + sum(1 for i in comp.get("issues") or [] if i.get("status") != "SUCCESS"),
    }


def write_reports(report: Mapping[str, Any], dest: Path, formats: Iterable[str],
                  stem: str = "report") -> list[Path]:
    """Write ``report`` in each format to ``dest``; returns the files written."""
    fmts = list(dict.fromkeys(formats))
    unknown = [f for f in fmts if f not in FORMATS]
    if unknown:
        raise NetfishError(f"unknown report format(s) {', '.join(unknown)}; "
                           f"available: {', '.join(FORMATS)}")
    if "xlsx" in fmts:
        from .excel import require_openpyxl
        require_openpyxl()  # fail before writing anything
    dest.mkdir(parents=True, exist_ok=True)
    out: list[Path] = []
    for fmt in fmts:
        if fmt == "json":
            path = dest / f"{stem}.json"
            path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        elif fmt == "html":
            from .html import render_html
            path = dest / f"{stem}.html"
            path.write_text(render_html(report), encoding="utf-8")
        elif fmt == "junit":
            from .junit import render_junit
            path = dest / f"{stem}.junit.xml"
            path.write_bytes(render_junit(report))
        else:
            from .excel import write_xlsx
            path = dest / f"{stem}.xlsx"
            write_xlsx(report, path)
        out.append(path)
    return out

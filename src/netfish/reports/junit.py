"""JUnit XML, for CI systems and test dashboards.

One test suite per device. With a validation, one test case per check;
otherwise one per compared item. FAIL/CHANGE are failures, ERROR/PARTIAL/
UNSUPPORTED are errors (not verified is never a pass), SKIP is skipped.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections import defaultdict
from collections.abc import Mapping
from typing import Any

_INVALID_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]")
_FAILURE = {"FAIL", "CHANGE"}
_ERROR = {"ERROR", "PARTIAL", "UNSUPPORTED"}


def _x(value: Any) -> str:
    return _INVALID_XML.sub("?", "" if value is None else str(value))


def _cases(report: Mapping[str, Any]) -> dict[str, list[dict[str, Any]]]:
    cases: dict[str, list[dict[str, Any]]] = defaultdict(list)
    val, comp = report.get("validation"), report.get("comparison")
    if val is not None:
        for r in val.get("results") or []:
            name = f"{r.get('feature')}: {r.get('check')}" + (
                f" [{r['path']}]" if r.get("path") else "")
            cases[str(r.get("device"))].append(
                {"name": name, "status": r.get("status"), "message": r.get("message", ""),
                 "classname": f"{r.get('device')}.{r.get('feature')}"})
    elif comp is not None:
        changed: dict[tuple[str, str], list[str]] = defaultdict(list)
        for c in comp.get("changes") or []:
            changed[(c["device"], c["name"])].append(
                f"{c['kind']} {c['path']}: {c['before']} -> {c['after']}")
        for (dev, name), lines in sorted(changed.items()):
            cases[dev].append({"name": f"{name}: no unexpected changes", "status": "CHANGE",
                               "message": "\n".join(lines), "classname": f"{dev}.{name}"})
        for i in comp.get("issues") or []:
            cases[str(i.get("device"))].append(
                {"name": f"{i.get('name')}: collected", "status": i.get("status"),
                 "message": i.get("text") or i.get("message", ""),
                 "classname": f"{i.get('device')}.collection", "error": True})
    assurance = report.get("assurance") or {}
    for f in assurance.get("features") or []:
        st = str(f.get("status"))
        if st == "NOT_APPLICABLE":
            continue
        msgs = [f"{x['status']} {x.get('object') or '-'}: {x.get('message')}"
                for x in assurance.get("findings") or []
                if x["device"] == f["device"] and x["feature"] == f["feature"]]
        cases[f"assurance.{f['device']}"].append({
            "name": f"{f['feature']}: semantic assurance",
            # CHANGE is informational in the assurance suite; FAIL and UNVERIFIED are not
            "status": {"PASS": "PASS", "CHANGE": "PASS", "WARNING": "WARNING",
                       "UNVERIFIED": "PARTIAL", "FAIL": "FAIL"}.get(st, st),
            "message": "\n".join(msgs) or (f.get("note") or st),
            "classname": f"{f['device']}.assurance.{f['feature']}"})
    for d in report.get("devices") or []:
        if d.get("post_status") not in ("SUCCESS", None) and d["device"] not in cases:
            cases[d["device"]].append({"name": "collection", "status": "ERROR",
                                       "message": d.get("post_error") or d.get("post_status"),
                                       "classname": f"{d['device']}.collection"})
    return cases


def render_junit(report: Mapping[str, Any]) -> bytes:
    root = ET.Element("testsuites", name=_x(report.get("title")))
    totals = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
    all_cases = _cases(report)
    # one summary case carries the overall status, so a JUnit consumer can never
    # see a green run when the report itself is PARTIAL, ERROR or FAIL
    cov = (report.get("validation") or {}).get("coverage") or {}
    summary = f"overall status {report.get('status')} (exit code {report.get('exit_code')})"
    if cov:
        summary += (f"; required rule coverage {cov.get('required_coverage')}% "
                    f"({cov.get('executed')}/{cov.get('total_rules')} rules executed)")
    all_cases.setdefault("netfish", []).insert(0, {
        "name": "overall activity status", "status": report.get("status"),
        "message": summary, "classname": "netfish.summary"})
    for dev, cases in sorted(all_cases.items()):
        suite = ET.SubElement(root, "testsuite", name=_x(dev))
        if dev == "netfish" and cov:
            props = ET.SubElement(suite, "properties")
            for key, value in cov.items():
                if not isinstance(value, (dict, list)):
                    ET.SubElement(props, "property", name=f"coverage.{key}", value=_x(value))
        counts = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
        for case in cases:
            counts["tests"] += 1
            tc = ET.SubElement(suite, "testcase", name=_x(case["name"]),
                               classname=_x(case["classname"]))
            status = str(case["status"])
            msg = _x(case["message"])
            if case.get("error") or status in _ERROR:
                counts["errors"] += 1
                ET.SubElement(tc, "error", message=_x(status), type=_x(status)).text = msg
            elif status in _FAILURE:
                counts["failures"] += 1
                ET.SubElement(tc, "failure", message=_x(status), type=_x(status)).text = msg
            elif status == "SKIP":
                counts["skipped"] += 1
                ET.SubElement(tc, "skipped", message=msg)
            elif msg:
                ET.SubElement(tc, "system-out").text = f"{status}: {msg}"
        for k, v in counts.items():
            suite.set(k, str(v))
            totals[k] += v
    for k, v in totals.items():
        root.set(k, str(v))
    ET.indent(root)
    return bytes(ET.tostring(root, encoding="utf-8", xml_declaration=True))

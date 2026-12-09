"""Reportes: consola, JSON, JUnit XML (Jenkins/GitLab/Azure DevOps) y HTML autocontenido."""

from __future__ import annotations

import html
import json
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from typing import TextIO

from .results import Result, SectionResult

_COLORS = {
    Result.PASSED: "\033[32m", Result.FAILED: "\033[31m", Result.ERRORED: "\033[35m",
    Result.SKIPPED: "\033[33m", Result.BLOCKED: "\033[36m",
}


def _enable_windows_ansi() -> bool:
    """Activa secuencias ANSI en la consola de Windows 10/11 (sin colorama)."""
    import os
    import sys

    if os.name != "nt":
        return sys.stdout.isatty()
    try:  # pragma: no cover - sólo Windows
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined,unused-ignore]
        handle = kernel32.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            kernel32.SetConsoleMode(handle, mode.value | 0x0004)
            return True
    except Exception:
        pass
    return False


def render_text(root: SectionResult, *, color: bool = False) -> str:
    lines: list[str] = []

    def tag(r: Result) -> str:
        txt = f"{str(r):<8}"
        return f"{_COLORS[r]}{txt}\033[0m" if color else txt

    def rec(sec: SectionResult, depth: int) -> None:
        reason = f"  ({sec.reason})" if sec.reason and not sec.result.ok else ""
        lines.append(f"{tag(sec.result)} {'  ' * depth}{sec.name} [{sec.duration:.2f}s]{reason}")
        for c in sec.children:
            rec(c, depth + 1)

    rec(root, 0)
    s = root.summary()
    lines.append("")
    lines.append(
        "Resumen: " + ", ".join(f"{k}={s[k]}" for k in
                                ("total", "passed", "failed", "errored", "blocked", "skipped"))
        + f"  ->  {root.result}"
    )
    return "\n".join(lines)


def print_report(root: SectionResult, stream: TextIO | None = None) -> None:
    import sys

    out = stream or sys.stdout
    color = stream is None and _enable_windows_ansi()
    print(render_text(root, color=color), file=out)


def write_json(root: SectionResult, path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    data = {"generated_at": datetime.now().isoformat(timespec="seconds"),
            "summary": root.summary(), "result": root.result.value, "tree": root.to_dict()}
    p.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return p


def write_junit(root: SectionResult, path: str | Path) -> Path:
    """Cada sección (setup/test/cleanup) es un <testcase>; cada contenedor, su classname."""
    suite = ET.Element("testsuite", name=root.name)
    counts = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
    containers: list[SectionResult] = []
    for child in root.children:
        containers.extend(child.children if child.kind == "script" and root.kind == "job"
                          else [child])
    for container in containers:
        sections = container.children or [container]
        for sec in sections:
            counts["tests"] += 1
            tc = ET.SubElement(suite, "testcase", classname=f"{root.name}.{container.name}",
                               name=sec.name, time=f"{sec.duration:.3f}")
            if sec.result is Result.FAILED:
                counts["failures"] += 1
                ET.SubElement(tc, "failure", message=sec.reason).text = sec.reason
            elif sec.result in (Result.ERRORED, Result.BLOCKED):
                counts["errors"] += 1
                ET.SubElement(tc, "error", message=f"{sec.result}: {sec.reason}").text = sec.reason
            elif sec.result is Result.SKIPPED:
                counts["skipped"] += 1
                ET.SubElement(tc, "skipped", message=sec.reason)
            if sec.logs:
                ET.SubElement(tc, "system-out").text = "\n".join(sec.logs)
    for k, v in counts.items():
        suite.set(k, str(v))
    suite.set("time", f"{root.duration:.3f}")
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tree = ET.ElementTree(suite)
    ET.indent(tree)
    tree.write(p, encoding="utf-8", xml_declaration=True)
    return p


_CSS = """
body{font-family:Segoe UI,system-ui,sans-serif;margin:2rem;color:#1f2328;background:#fff}
h1{font-size:1.4rem;margin:0 0 .25rem}.meta{color:#59636e;margin-bottom:1rem}
.cards{display:flex;gap:.75rem;margin:1rem 0}.card{border:1px solid #d1d9e0;border-radius:8px;
padding:.5rem 1rem;min-width:6rem}.card b{display:block;font-size:1.4rem}
details{margin:.15rem 0 .15rem 1.2rem}summary{cursor:pointer;padding:.15rem 0}
.r{display:inline-block;min-width:5.5rem;font-weight:600;font-size:.8rem}
.passed{color:#1a7f37}.failed{color:#cf222e}.errored{color:#8250df}.skipped{color:#9a6700}
.blocked{color:#0969da}.reason{color:#59636e;margin-left:.5rem}.dur{color:#8c959f;font-size:.8rem}
pre{background:#f6f8fa;padding:.5rem;border-radius:6px;overflow:auto;font-size:.8rem}
"""


def write_html(root: SectionResult, path: str | Path, *, title: str | None = None) -> Path:
    def node(sec: SectionResult) -> str:
        r = sec.result.value
        reason = f'<span class="reason">{html.escape(sec.reason)}</span>' if sec.reason else ""
        head = (f'<span class="r {r}">{r.upper()}</span>{html.escape(sec.name)} '
                f'<span class="dur">{sec.duration:.2f}s</span>{reason}')
        inner = "".join(node(c) for c in sec.children)
        if sec.logs:
            inner += f"<pre>{html.escape(chr(10).join(sec.logs))}</pre>"
        is_open = " open" if (not sec.result.ok or sec.kind == "script") else ""
        if not inner:
            return f'<div style="margin-left:1.2rem">{head}</div>'
        return f"<details{is_open}><summary>{head}</summary>{inner}</details>"

    s = root.summary()
    cards = "".join(
        f'<div class="card"><span class="{k}">{k}</span><b>{s[k]}</b></div>'
        for k in ("total", "passed", "failed", "errored", "blocked", "skipped")
    )
    doc = (
        "<!DOCTYPE html><html lang='es'><head><meta charset='utf-8'>"
        f"<title>{html.escape(title or root.name)}</title><style>{_CSS}</style></head><body>"
        f"<h1>{html.escape(title or root.name)}</h1>"
        f"<div class='meta'>Resultado: <span class='{root.result.value}'><b>"
        f"{root.result.value.upper()}</b></span> · {root.duration:.2f}s · "
        f"{datetime.now():%Y-%m-%d %H:%M}</div><div class='cards'>{cards}</div>"
        f"{node(root)}</body></html>"
    )
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(doc, encoding="utf-8")
    return p

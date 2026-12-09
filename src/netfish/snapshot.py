"""Snapshots antes/después de un testbed o dispositivo.

Estructura en disco (portable Windows/Linux)::

    snap_before/
        manifest.json
        R1/interface.json
        R1/platform.json
        R1/commands/show_clock.txt      (comandos crudos opcionales)

::

    before = take_snapshot(tb, features=["interface", "platform"])
    before.save("snap_before")
    ... cambio ...
    after = take_snapshot(tb, features=["interface", "platform"])
    report = compare(before, after)
    print(report)
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .connectors.mock import command_to_filename
from .diff import Change, DiffResult, diff

if TYPE_CHECKING:
    from .device import Device
    from .testbed import Testbed


@dataclass
class Snapshot:
    #: device -> feature -> info
    features: dict[str, dict[str, dict[str, Any]]] = field(default_factory=dict)
    #: device -> comando -> salida cruda
    commands: dict[str, dict[str, str]] = field(default_factory=dict)
    #: device -> feature/comando -> error
    errors: dict[str, dict[str, str]] = field(default_factory=dict)
    #: feature -> exclusiones por defecto al comparar
    excludes: dict[str, list[str]] = field(default_factory=dict)
    taken_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds")
    )

    def save(self, directory: str | Path) -> Path:
        root = Path(directory)
        root.mkdir(parents=True, exist_ok=True)
        devices = sorted(set(self.features) | set(self.commands) | set(self.errors))
        manifest = {
            "taken_at": self.taken_at,
            "devices": devices,
            "excludes": self.excludes,
            "errors": self.errors,
            "commands": {d: sorted(c) for d, c in self.commands.items()},
        }
        (root / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        for dev, feats in self.features.items():
            for feat, info in feats.items():
                p = root / dev / f"{feat}.json"
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(json.dumps(info, indent=2, ensure_ascii=False), encoding="utf-8")
        for dev, cmds in self.commands.items():
            for cmd, out in cmds.items():
                p = root / dev / "commands" / command_to_filename(cmd)
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(out, encoding="utf-8")
        return root

    @classmethod
    def load(cls, directory: str | Path) -> Snapshot:
        root = Path(directory)
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        snap = cls(
            errors=manifest.get("errors", {}),
            excludes=manifest.get("excludes", {}),
            taken_at=manifest.get("taken_at", ""),
        )
        for dev in manifest.get("devices", []):
            ddir = root / dev
            for f in sorted(ddir.glob("*.json")) if ddir.is_dir() else []:
                snap.features.setdefault(dev, {})[f.stem] = json.loads(
                    f.read_text(encoding="utf-8")
                )
            for cmd in manifest.get("commands", {}).get(dev, []):
                p = ddir / "commands" / command_to_filename(cmd)
                if p.exists():
                    snap.commands.setdefault(dev, {})[cmd] = p.read_text(encoding="utf-8")
        return snap


def take_snapshot(
    target: Testbed | Device | Sequence[Device],
    *,
    features: Iterable[str] = (),
    commands: Iterable[str] = (),
    connect: bool = True,
) -> Snapshot:
    """Aprende ``features`` y captura ``commands`` en uno o varios dispositivos (en paralelo)."""
    from concurrent.futures import ThreadPoolExecutor

    from .device import Device
    from .ops import get_feature

    devices = [target] if isinstance(target, Device) else list(target)
    feats, cmds = list(features), list(commands)
    snap = Snapshot()
    for f in feats:
        snap.excludes[f] = list(get_feature(f).diff_exclude)

    def work(dev: Device) -> None:
        try:
            if connect and not dev.connected:
                dev.connect()
        except Exception as exc:
            snap.errors.setdefault(dev.name, {})["connect"] = f"{type(exc).__name__}: {exc}"
            return
        for f in feats:
            try:
                obj = dev.learn(f)
                snap.features.setdefault(dev.name, {})[f] = obj.info
                for cmd, err in obj.errors.items():
                    snap.errors.setdefault(dev.name, {})[f"{f}:{cmd}"] = err
            except Exception as exc:
                snap.errors.setdefault(dev.name, {})[f] = f"{type(exc).__name__}: {exc}"
        for c in cmds:
            try:
                snap.commands.setdefault(dev.name, {})[c] = dev.execute(c)
            except Exception as exc:
                snap.errors.setdefault(dev.name, {})[c] = f"{type(exc).__name__}: {exc}"

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(work, devices))
    return snap


@dataclass
class ComparisonReport:
    #: device -> feature -> DiffResult
    diffs: dict[str, dict[str, DiffResult]] = field(default_factory=dict)
    #: device -> comando -> DiffResult (línea a línea)
    command_diffs: dict[str, dict[str, DiffResult]] = field(default_factory=dict)

    def __bool__(self) -> bool:
        return any(bool(d) for f in self.diffs.values() for d in f.values()) or any(
            bool(d) for f in self.command_diffs.values() for d in f.values()
        )

    def __str__(self) -> str:
        lines: list[str] = []
        for dev in sorted(set(self.diffs) | set(self.command_diffs)):
            for name, d in {**self.diffs.get(dev, {}), **self.command_diffs.get(dev, {})}.items():
                status = f"{len(d)} cambio(s)" if d else "sin cambios"
                lines.append(f"=== {dev} / {name}: {status}")
                if d:
                    lines.extend("  " + str(c) for c in d)
        return "\n".join(lines) or "(nada que comparar)"

    def to_dict(self) -> dict[str, Any]:
        return {
            "changed": bool(self),
            "features": {
                dev: {f: d.to_dict() for f, d in feats.items()} for dev, feats in self.diffs.items()
            },
            "commands": {
                dev: {c: d.to_dict() for c, d in cmds.items()}
                for dev, cmds in self.command_diffs.items()
            },
        }


def text_diff(before: str, after: str, *, ignore: Iterable[str] = ()) -> DiffResult:
    """Diff línea a línea (difflib) de salidas crudas.

    ``ignore``: patrones fnmatch de líneas a ignorar (p.ej. ``"*uptime*"``).
    """
    import difflib
    from fnmatch import fnmatchcase

    pats = tuple(ignore)

    def keep(lines: list[str]) -> list[str]:
        return [ln for ln in lines if not any(fnmatchcase(ln, p) for p in pats)]

    a = keep([ln.rstrip() for ln in before.splitlines()])
    b = keep([ln.rstrip() for ln in after.splitlines()])
    result = DiffResult()
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag in ("delete", "replace"):
            for i in range(i1, i2):
                result.changes.append(Change("removed", (f"line {i + 1}",), before=a[i]))
        if tag in ("insert", "replace"):
            for j in range(j1, j2):
                result.changes.append(Change("added", (f"line {j + 1}",), after=b[j]))
    return result


def compare(
    before: Snapshot | str | Path,
    after: Snapshot | str | Path,
    *,
    exclude: Iterable[str] = (),
    ignore_lines: Iterable[str] = (),
) -> ComparisonReport:
    """Compara dos snapshots (objetos o directorios).

    ``exclude`` aplica a features; ``ignore_lines`` a comandos crudos.
    """
    b = before if isinstance(before, Snapshot) else Snapshot.load(before)
    a = after if isinstance(after, Snapshot) else Snapshot.load(after)
    extra = list(exclude)
    report = ComparisonReport()
    for dev in sorted(set(b.features) | set(a.features)):
        bf, af = b.features.get(dev, {}), a.features.get(dev, {})
        for feat in sorted(set(bf) | set(af)):
            ex = [*b.excludes.get(feat, []), *extra]
            report.diffs.setdefault(dev, {})[feat] = diff(bf.get(feat, {}), af.get(feat, {}),
                                                          exclude=ex)
    for dev in sorted(set(b.commands) | set(a.commands)):
        bc, ac = b.commands.get(dev, {}), a.commands.get(dev, {})
        for cmd in sorted(set(bc) | set(ac)):
            report.command_diffs.setdefault(dev, {})[cmd] = text_diff(
                bc.get(cmd, ""), ac.get(cmd, ""), ignore=ignore_lines
            )
    return report

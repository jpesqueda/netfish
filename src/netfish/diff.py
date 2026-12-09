"""Comparación de estructuras (antes/después) con exclusiones.

::

    from netfish.diff import diff
    d = diff(before, after, exclude=["uptime", "*.counters"])
    if d:
        print(d)          # + añadido, - eliminado, ~ modificado
    d.to_dict()           # para reportes JSON

Reglas de ``exclude`` (estilo fnmatch):

* Sin punto (``"uptime"``) -> ignora esa clave a cualquier profundidad.
* Con punto (``"*.serverside"``, ``"Gi1.ipv4"``) -> se compara con la ruta
  completa unida por puntos. Al coincidir se ignora todo el subárbol.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from typing import Any, Literal

Kind = Literal["added", "removed", "modified"]
_MISSING = object()


@dataclass(frozen=True)
class Change:
    kind: Kind
    path: tuple[str, ...]
    before: Any = None
    after: Any = None

    @property
    def path_str(self) -> str:
        return ".".join(self.path)

    def __str__(self) -> str:
        if self.kind == "added":
            return f"+ {self.path_str}: {self.after!r}"
        if self.kind == "removed":
            return f"- {self.path_str}: {self.before!r}"
        return f"~ {self.path_str}: {self.before!r} -> {self.after!r}"


@dataclass
class DiffResult:
    changes: list[Change] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.changes)

    def __len__(self) -> int:
        return len(self.changes)

    def __iter__(self) -> Any:
        return iter(self.changes)

    def __str__(self) -> str:
        return "\n".join(str(c) for c in self.changes) if self.changes else "(sin cambios)"

    def by_kind(self, kind: Kind) -> list[Change]:
        return [c for c in self.changes if c.kind == kind]

    @property
    def added(self) -> list[Change]:
        return self.by_kind("added")

    @property
    def removed(self) -> list[Change]:
        return self.by_kind("removed")

    @property
    def modified(self) -> list[Change]:
        return self.by_kind("modified")

    def to_dict(self) -> dict[str, Any]:
        return {
            "summary": {k: len(self.by_kind(k)) for k in ("added", "removed", "modified")},
            "changes": [
                {"kind": c.kind, "path": list(c.path), "before": c.before, "after": c.after}
                for c in self.changes
            ],
        }


def _excluded(path: tuple[str, ...], patterns: Iterable[str]) -> bool:
    joined = ".".join(path)
    for pat in patterns:
        if "." in pat:
            if fnmatchcase(joined, pat):
                return True
        elif path and fnmatchcase(path[-1], pat):
            return True
    return False


def diff(
    before: Any,
    after: Any,
    *,
    exclude: Iterable[str] = (),
) -> DiffResult:
    """Compara recursivamente ``before`` y ``after`` (dicts/listas/escalares)."""
    patterns = tuple(exclude)
    result = DiffResult()
    _walk(before, after, (), patterns, result.changes)
    return result


def _walk(a: Any, b: Any, path: tuple[str, ...], ex: tuple[str, ...], out: list[Change]) -> None:
    if path and _excluded(path, ex):
        return
    if isinstance(a, Mapping) and isinstance(b, Mapping):
        for key in [*a, *(k for k in b if k not in a)]:
            sub = (*path, str(key))
            if _excluded(sub, ex):
                continue
            va, vb = a.get(key, _MISSING), b.get(key, _MISSING)
            if va is _MISSING:
                out.append(Change("added", sub, after=vb))
            elif vb is _MISSING:
                out.append(Change("removed", sub, before=va))
            else:
                _walk(va, vb, sub, ex, out)
        return
    if a != b:
        out.append(Change("modified", path, before=a, after=b))

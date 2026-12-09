"""Módulos sustitutos para importar ``genie.libs.parser`` sin pyATS.

``genie.libs.parser`` es Python puro, pero importa ``genie.metaparser`` (del
paquete ``genie``) y utilidades de ``pyats``, que no publican wheels para
Windows. Este módulo registra un *finder* al final de ``sys.meta_path`` que
sólo actúa cuando el módulo real NO existe: si pyATS/Genie están instalados
(Linux/macOS), se usan los reales.

Sólo se implementa lo necesario para *parsear texto*; las funciones de
conexión, Tcl, easypy, etc. quedan como stubs que fallan al usarse.
"""

from __future__ import annotations

import importlib.abc
import importlib.machinery
import logging
import sys
from contextlib import nullcontext
from types import ModuleType
from typing import Any

from . import schema as _schema

log = logging.getLogger(__name__)

_PREFIXES = ("genie", "pyats", "unicon")


class _Stub:
    """Objeto permisivo: se puede llamar, heredar y acceder a atributos."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self._args = args

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        if len(args) == 1 and callable(args[0]) and not kwargs:
            return args[0]  # usado como decorador
        return _Stub()

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__"):
            raise AttributeError(name)
        return _Stub()

    def __enter__(self) -> _Stub:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def __iter__(self) -> Any:
        return iter(())

    def __bool__(self) -> bool:
        return False


# --------------------------------------------------------------------------- #
# Implementaciones mínimas
# --------------------------------------------------------------------------- #
class MetaParser:
    """Base compatible: ``schema`` + ``cli()`` -> ``parse()`` valida el resultado."""

    schema: Any = None
    cli_command: Any = None

    def __init__(self, device: Any = None, context: str = "cli", **kwargs: Any) -> None:
        self.device = device
        self.context = context
        self.kwargs = kwargs

    def parse(self, **kwargs: Any) -> Any:
        handler = getattr(self, self.context, None)
        if handler is None:
            raise NotImplementedError(f"{type(self).__name__} no implementa {self.context!r}")
        result = handler(**kwargs)
        if not result:
            raise _schema.SchemaEmptyParserError(f"{type(self).__name__}: salida vacía")
        if self.schema is not None and getattr(self, "_nf_validate", True):
            result = _schema.validate(self.schema, result)
        return result


def merge_dict(a: dict[Any, Any], b: dict[Any, Any], update: bool = False) -> dict[Any, Any]:
    for k, v in b.items():
        if k in a and isinstance(a[k], dict) and isinstance(v, dict):
            merge_dict(a[k], v, update)
        else:
            a[k] = v
    return a


def keynames_convert(data: Any, mapping: Any) -> Any:
    pairs = dict(mapping) if not isinstance(mapping, dict) else mapping
    if isinstance(data, dict):
        return {pairs.get(k, k): keynames_convert(v, pairs) for k, v in data.items()}
    return data


def banner(text: str, *args: Any, **kwargs: Any) -> str:
    return f"+{'-' * (len(str(text)) + 2)}+\n| {text} |\n+{'-' * (len(str(text)) + 2)}+"


def str_shortener(text: str, *args: Any, **kwargs: Any) -> str:
    return str(text)


class _Config(dict[str, Any]):
    def get(self, key: str, default: Any = None, *args: Any, **kwargs: Any) -> Any:
        return super().get(key, default)


class AttrDict(dict[str, Any]):
    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc

    def __setattr__(self, name: str, value: Any) -> None:
        self[name] = value


def _declare_package(*args: Any, **kwargs: Any) -> None:
    return None


def _with_deprecation_context(*args: Any, **kwargs: Any) -> Any:
    if len(args) == 1 and callable(args[0]) and not kwargs:
        return args[0]
    return nullcontext()


class _TabularResult:
    def __init__(self, entries: dict[Any, dict[str, str]]) -> None:
        self.entries = entries
        self.entry_count = len(entries)

    def __repr__(self) -> str:
        return f"<TabularResult entries={self.entry_count}>"


def oper_fill_tabular(
    device_output: str = "",
    header_fields: list[str] | None = None,
    label_fields: list[str] | None = None,
    index: list[int] | None = None,
    table_terminal_pattern: str | None = None,
    **kwargs: Any,
) -> _TabularResult:
    """Parser tabular genérico por posición de columnas (implementación propia).

    Busca la línea de cabecera donde casan todos los ``header_fields`` (regex)
    en orden, deduce el inicio de cada columna y corta las filas siguientes.
    """
    import re

    headers = header_fields or []
    labels = label_fields or headers
    idx = index or [0]
    lines = (device_output or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    entries: dict[Any, dict[str, str]] = {}
    starts: list[int] | None = None
    term = re.compile(table_terminal_pattern) if table_terminal_pattern else None
    for line in lines:
        if starts is None:
            pos, found = 0, []
            for h in headers:
                m = re.compile(h).search(line, pos)
                if not m:
                    break
                found.append(m.start())
                pos = m.end()
            if len(found) == len(headers) and headers:
                starts = found
            continue
        if term and term.search(line + "\n") and not line.strip():
            break
        if not line.strip() or set(line.strip()) <= set("-= "):
            continue
        bounds = []
        for b in starts[1:]:
            # si el límite cae dentro de una palabra, se mueve al final de ésta
            while 0 < b < len(line) and not line[b - 1].isspace() and not line[b].isspace():
                b += 1
            bounds.append(b)
        cols, prev = [], 0
        for b in [*bounds, len(line) + 1]:
            cols.append(line[prev:b].strip())
            prev = b
        cols = cols[: len(labels)] + [""] * (len(labels) - len(cols))
        if len(labels) > 1 and sum(1 for c in cols if c) < 2:
            continue  # prompt final ("Router#") u otra línea suelta
        row = dict(zip(labels, cols, strict=False))
        key: Any = cols[idx[0]] if len(idx) == 1 else tuple(cols[i] for i in idx)
        if key:
            entries[key] = row
    return _TabularResult(entries)


class _NotAvailable:
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        raise NotImplementedError(
            "Esta parte de pyATS/Genie no está disponible en el modo compatible de Windows"
        )


_IMPLEMENTED: dict[str, dict[str, Any]] = {
    "genie.metaparser": {"MetaParser": MetaParser},
    "genie.metaparser.util": {"merge_dict": merge_dict, "keynames_convert": keynames_convert},
    "genie.metaparser.util.schemaengine": {
        n: getattr(_schema, n)
        for n in ("Any", "Optional", "Or", "And", "Use", "Default", "ListOf", "Schema",
                  "SchemaTypeError", "SchemaMissingKeyError", "SchemaError",
                  "SchemaUnsupportedKeyError")
    },
    "genie.metaparser.util.exceptions": {
        n: getattr(_schema, n)
        for n in ("SchemaEmptyParserError", "SchemaMissingKeyError", "SchemaTypeError",
                  "SchemaUnsupportedKeyError", "SchemaError")
    } | {"InvalidCommandError": type("InvalidCommandError", (Exception,), {})},
    "pyats.utils.exceptions": {
        n: getattr(_schema, n)
        for n in ("SchemaError", "SchemaTypeError", "SchemaMissingKeyError",
                  "SchemaUnsupportedKeyError")
    },
    "genie.abstract": {
        "declare_package": _declare_package,
        "declare_token": _declare_package,
        "Lookup": _Stub,
    },
    "genie.abstract.decorator": {"with_deprecation_context": _with_deprecation_context},
    "genie.abstract.package": {"AbstractTree": _Stub, "DEFAULT_ABSTRACT_ORDER": []},
    "pyats.log.utils": {"banner": banner, "str_shortener": str_shortener},
    "pyats.configuration": {"configuration": _Config(), "cfg": _Config()},
    "pyats.utils.import_utils": {"get_entry_points": lambda *a, **k: []},
    "pyats.datastructures": {"AttrDict": AttrDict, "TreeNode": _Stub},
    "pyats.topology": {"Device": _Stub},
    "genie.json.make_json": {"MakeParsers": _Stub},
    "pyats.tcl": {"TclCommand": _NotAvailable, "tclstr": str},
    "genie.parsergen": {"oper_fill_tabular": oper_fill_tabular},
}


class _ShimLoader(importlib.abc.Loader):
    def create_module(self, spec: importlib.machinery.ModuleSpec) -> ModuleType | None:
        return None

    def exec_module(self, module: ModuleType) -> None:
        name = module.__name__
        module.__path__ = []  # permite submódulos
        module.__dict__["__nf_shim__"] = True
        for k, v in _IMPLEMENTED.get(name, {}).items():
            setattr(module, k, v)

        def __getattr__(attr: str) -> Any:  # noqa: N807
            if attr.startswith("__"):
                raise AttributeError(attr)
            # Stub permisivo: clase si parece una clase (puede heredarse), si no instancia.
            return _Stub if attr[:1].isupper() else _Stub()

        setattr(module, "__getattr__", __getattr__)  # noqa: B010


class _ShimFinder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname: str, path: Any, target: Any = None) -> Any:
        root = fullname.split(".", 1)[0]
        if root not in _PREFIXES or fullname.startswith("genie.libs"):
            return None
        return importlib.machinery.ModuleSpec(fullname, _ShimLoader(), is_package=True)


_FINDER = _ShimFinder()


def install() -> None:
    """Registra el finder (idempotente). Los módulos reales siempre tienen prioridad."""
    if _FINDER not in sys.meta_path:
        sys.meta_path.append(_FINDER)
        log.debug("genie_compat: shims instalados")


def uninstall() -> None:
    if _FINDER in sys.meta_path:
        sys.meta_path.remove(_FINDER)
    for name in [n for n, m in sys.modules.items() if getattr(m, "__nf_shim__", False)]:
        del sys.modules[name]


def using_shims() -> bool:
    mod = sys.modules.get("genie.metaparser")
    return bool(mod is not None and getattr(mod, "__nf_shim__", False))

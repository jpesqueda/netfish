"""ParserEngine: registro dinámico y auto-descubrimiento de parsers.

Descubre parsers de tres fuentes:

1. Paquetes internos (por defecto ``netfish.parsers``) recorridos con
   ``pkgutil.walk_packages`` + ``importlib.import_module`` (sin rutas POSIX).
2. Entry points ``netfish.parsers`` de paquetes de terceros.
3. Registro manual con ``engine.register(MiParser)``.
"""

from __future__ import annotations

import importlib
import inspect
import logging
import pkgutil
import re
import threading
from collections.abc import Iterable
from dataclasses import dataclass, field
from importlib.metadata import entry_points
from types import ModuleType
from typing import Any

from .base import BaseParser
from .exceptions import ParserNotFoundError

log = logging.getLogger(__name__)

ENTRY_POINT_GROUP = "netfish.parsers"
_PLACEHOLDER = re.compile(r"\{(\w+)\}")


def normalize_command(command: str) -> str:
    """Minúsculas y espacios colapsados: '  Show  IP int ' -> 'show ip int'."""
    return " ".join(command.strip().split()).lower()


def normalize_os(os_name: str) -> str:
    return os_name.strip().lower().replace("-", "").replace("_", "")


@dataclass(frozen=True)
class _Route:
    pattern: str
    regex: re.Pattern[str]
    parser: type[BaseParser]
    n_placeholders: int


@dataclass
class ParserEngine:
    packages: tuple[str, ...] = ("netfish.parsers",)
    load_entry_points: bool = True
    _routes: dict[str, list[_Route]] = field(default_factory=dict, init=False, repr=False)
    _discovered: bool = field(default=False, init=False, repr=False)
    _lock: threading.RLock = field(default_factory=threading.RLock, init=False, repr=False)

    # ------------------------------------------------------------------ #
    # Descubrimiento
    # ------------------------------------------------------------------ #
    def discover(self, force: bool = False) -> ParserEngine:
        with self._lock:
            if self._discovered and not force:
                return self
            if force:
                self._routes.clear()
            for pkg_name in self.packages:
                self._scan_package(pkg_name)
            if self.load_entry_points:
                for ep in entry_points(group=ENTRY_POINT_GROUP):
                    try:
                        self._scan_package(ep.value)
                    except Exception:  # un plugin roto no debe tumbar el motor
                        log.exception("No se pudo cargar el plugin %s", ep.name)
            self._discovered = True
        return self

    def _scan_package(self, pkg_name: str) -> None:
        pkg = importlib.import_module(pkg_name)
        self._register_module(pkg)
        if not hasattr(pkg, "__path__"):  # es un módulo, no un paquete
            return
        for info in pkgutil.walk_packages(pkg.__path__, prefix=pkg.__name__ + "."):
            if info.name.rsplit(".", 1)[-1].startswith("_"):
                continue
            try:
                module = importlib.import_module(info.name)
            except Exception:
                log.exception("Error importando %s", info.name)
                continue
            self._register_module(module)

    def _register_module(self, module: ModuleType) -> None:
        for _, obj in inspect.getmembers(module, inspect.isclass):
            if (
                issubclass(obj, BaseParser)
                and obj.__module__ == module.__name__
                and not inspect.isabstract(obj)
                and obj.is_concrete()
            ):
                self.register(obj)

    # ------------------------------------------------------------------ #
    # Registro / búsqueda
    # ------------------------------------------------------------------ #
    def register(self, parser_cls: type[BaseParser]) -> type[BaseParser]:
        """Registra un parser. Usable también como decorador."""
        with self._lock:
            for os_name in parser_cls.os:
                routes = self._routes.setdefault(normalize_os(os_name), [])
                for cmd in parser_cls.commands:
                    pattern = normalize_command(cmd)
                    if any(r.pattern == pattern for r in routes):
                        log.debug("Ruta %s/%s ya registrada; se sobreescribe", os_name, pattern)
                        routes[:] = [r for r in routes if r.pattern != pattern]
                    routes.append(self._compile(pattern, parser_cls))
                # Rutas sin placeholders primero; luego las más específicas.
                routes.sort(key=lambda r: (r.n_placeholders, -len(r.pattern)))
        return parser_cls

    @staticmethod
    def _compile(pattern: str, parser_cls: type[BaseParser]) -> _Route:
        parts: list[str] = []
        last = 0
        for m in _PLACEHOLDER.finditer(pattern):
            parts.append(re.escape(pattern[last : m.start()]))
            parts.append(f"(?P<{m.group(1)}>.+?)")
            last = m.end()
        parts.append(re.escape(pattern[last:]))
        regex = re.compile("^" + "".join(parts) + "$", re.IGNORECASE)
        return _Route(pattern, regex, parser_cls, len(_PLACEHOLDER.findall(pattern)))

    def lookup(self, os: str, command: str) -> tuple[type[BaseParser], dict[str, str]]:
        self.discover()
        os_key = normalize_os(os)
        # Regex case-insensitive sobre el comando original con espacios
        # colapsados: así los argumentos conservan su capitalización.
        collapsed = " ".join(command.split())
        for route in self._routes.get(os_key, []):
            match = route.regex.match(collapsed)
            if match:
                return route.parser, match.groupdict()
        raise ParserNotFoundError(os, command, self.list_commands(os))

    def parse(
        self,
        os: str,
        command: str,
        raw_output: str,
        *,
        context: str = "cli",
        device: Any = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        parser_cls, cmd_kwargs = self.lookup(os, command)
        parser = parser_cls(device=device)
        return parser.parse(raw_output, context=context, **{**cmd_kwargs, **kwargs})

    # ------------------------------------------------------------------ #
    # Introspección
    # ------------------------------------------------------------------ #
    def list_commands(self, os: str) -> list[str]:
        self.discover()
        return sorted(r.pattern for r in self._routes.get(normalize_os(os), []))

    def list_parsers(self) -> dict[str, list[str]]:
        self.discover()
        return {os_key: self.list_commands(os_key) for os_key in sorted(self._routes)}

    def supported_os(self) -> Iterable[str]:
        self.discover()
        return sorted(self._routes)


_default_engine: ParserEngine | None = None
_default_lock = threading.Lock()


def get_engine() -> ParserEngine:
    """Devuelve el motor por defecto (singleton perezoso, thread-safe)."""
    global _default_engine
    if _default_engine is None:
        with _default_lock:
            if _default_engine is None:
                _default_engine = ParserEngine().discover()
    return _default_engine


def parse(os: str, command: str, raw_output: str, **kwargs: Any) -> dict[str, Any]:
    """Atajo: ``parse(os="iosxe", command="show ip interface brief", raw_output=txt)``."""
    return get_engine().parse(os, command, raw_output, **kwargs)

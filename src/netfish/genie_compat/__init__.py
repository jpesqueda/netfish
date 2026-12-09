"""Adaptador opcional para usar los ~3000 parsers de ``genie.libs.parser`` en Windows.

Situación (verificado con genie.libs.parser 26.10, dic-2026):

* ``genie.libs.parser`` es Python puro (wheel ``py3-none-any``) y se instala
  en Windows con ``pip install genie.libs.parser``.
* Pero NO se puede importar solo: cada parser hereda de
  ``genie.metaparser.MetaParser`` (paquete ``genie``) y ``utils.common``
  importa ``pyats.*``. ``genie``/``pyats`` sólo publican wheels para Linux y
  macOS, así que en Windows ``import genie.libs.parser`` falla con
  ``ModuleNotFoundError: genie.metaparser``.

Este adaptador instala sustitutos mínimos y propios de esas dependencias
(ver :mod:`.shims`) para poder ejecutar los parsers sobre texto. Si pyATS/Genie
reales están instalados, se usan ellos.

::

    pip install "netfish[genie]"
    from netfish.genie_compat import genie_parse
    genie_parse("iosxe", "show interfaces", texto)

``Device.parse()`` lo usa automáticamente cuando no hay parser nativo.
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import re
from functools import lru_cache
from typing import Any

from ..base import normalize_newlines
from ..exceptions import NetfishError, ParserNotFoundError, SchemaValidationError
from . import schema as _schema
from . import shims


def genie_available() -> bool:
    try:
        return importlib.util.find_spec("genie.libs.parser") is not None
    except (ImportError, ValueError):
        return False


@lru_cache(maxsize=1)
def _index() -> dict[str, Any]:
    spec = importlib.util.find_spec("genie.libs.parser") if genie_available() else None
    if spec is None or not spec.submodule_search_locations:
        raise NetfishError(
            'genie.libs.parser no está instalado: pip install "netfish[genie]"'
        )
    from pathlib import Path

    path = Path(next(iter(spec.submodule_search_locations))) / "parsers.json"
    return dict(json.loads(path.read_text(encoding="utf-8")))


@lru_cache(maxsize=1)
def _patterns() -> list[tuple[re.Pattern[str], str, int]]:
    out = []
    for key in _index():
        n = key.count("{")
        regex = "^" + re.sub(r"\\\{(\w+)\\\}", r"(?P<\1>\\S+)", re.escape(key)) + "$"
        out.append((re.compile(regex, re.IGNORECASE), key, n))
    out.sort(key=lambda t: (t[2], -len(t[1])))
    return out


def find_genie_parser(os: str, command: str, platform: str | None = None,
                      model: str | None = None) -> tuple[type[Any], dict[str, str]]:
    """Devuelve (clase de parser Genie, kwargs extraídos del comando)."""
    cmd = " ".join(command.split())
    for regex, key, _ in _patterns():
        m = regex.match(cmd)
        if not m:
            continue
        node = _index()[key]
        chosen = None
        for token in (os, platform, model):
            folders = node.get("folders") or {}
            if token and token in folders:
                node = folders[token]
                if "module_name" in node:
                    chosen = node
            else:
                break
        if chosen is None:
            continue
        shims.install()
        module = importlib.import_module(f"{chosen.get('package', 'genie.libs.parser')}."
                                         f"{chosen['module_name']}")
        return getattr(module, chosen["class"]), m.groupdict()
    raise ParserNotFoundError(os, command)


class _OfflineDevice:
    """Device mínimo que entregan los parsers Genie: devuelve la salida dada."""

    def __init__(self, os: str, output: str, platform: str | None = None) -> None:
        self.os = os
        self.platform = platform
        self.name = "offline"
        self.custom: dict[str, Any] = {}
        self._output = output

    def execute(self, *args: Any, **kwargs: Any) -> str:
        return self._output


def genie_parse(os: str, command: str, output: str, *, platform: str | None = None,
                validate: bool = True, **kwargs: Any) -> dict[str, Any]:
    """Parsea ``output`` con el parser de Genie para ``os``/``command``."""
    cls, cmd_kwargs = find_genie_parser(os, command, platform)
    output = normalize_newlines(output)
    parser = cls(device=_OfflineDevice(os, output, platform))
    parser._nf_validate = validate
    try:
        return dict(parser.parse(output=output, **{**cmd_kwargs, **kwargs}))
    except _schema.SchemaEmptyParserError as exc:
        from ..exceptions import EmptyOutputError

        raise EmptyOutputError(str(exc)) from exc
    except _schema.SchemaError as exc:
        raise SchemaValidationError(f"Genie {cls.__name__}: {exc}") from exc


__all__ = ["find_genie_parser", "genie_available", "genie_parse", "shims"]

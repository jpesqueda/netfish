"""Base de los features aprendibles (``device.learn("interface")``).

Un ``Feature`` declara qué comandos ejecutar por OS y cómo combinar sus
salidas parseadas en un único modelo normalizado e independiente del
fabricante (``self.info``). El resultado se puede guardar como snapshot JSON
y comparar con :func:`netfish.diff.diff`.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from ..exceptions import (
    CommandError,
    FeatureNotSupportedError,
    MissingOutputError,
    NetfishError,
)
from ..status import looks_like_cli_error

if TYPE_CHECKING:
    from ..device import Device
    from ..diff import DiffResult

log = logging.getLogger(__name__)


class Feature:
    """Clase base. Las subclases definen ``name``, ``commands`` y ``build``."""

    name: ClassVar[str] = ""
    #: os -> lista de comandos a ejecutar. Clave ``"*"`` = cualquier OS.
    commands: ClassVar[dict[str, tuple[str, ...]]] = {}
    #: rutas que se ignoran por defecto al comparar (contadores, uptime, ...)
    diff_exclude: ClassVar[tuple[str, ...]] = ()

    def __init__(self, device: Device | None = None, *, os: str | None = None) -> None:
        self.device = device
        self.os = (os or (device.os if device else "")).lower()
        self.info: dict[str, Any] = {}
        self.raw: dict[str, Any] = {}       # comando -> salida parseada
        self.errors: dict[str, str] = {}    # comando -> error
        #: command -> raw CLI output, kept even when parsing fails (0.2.0)
        self.outputs: dict[str, str] = {}
        #: command -> exception, so callers can classify the failure (0.2.0)
        self.failures: dict[str, BaseException] = {}
        self.learned_at: str | None = None

    def __repr__(self) -> str:
        dev = self.device.name if self.device else "-"
        return f"<{type(self).__name__} device={dev} keys={list(self.info)[:5]}>"

    # ------------------------------------------------------------------ #
    @classmethod
    def commands_for(cls, os: str) -> tuple[str, ...]:
        cmds = cls.commands.get(os.lower()) or cls.commands.get("*")
        if not cmds:
            raise FeatureNotSupportedError(
                f"El feature {cls.name!r} no está soportado para os={os!r} "
                f"(soportados: {', '.join(sorted(cls.commands))})"
            )
        return cmds

    def learn(self, outputs: dict[str, str] | None = None) -> Feature:
        """Ejecuta y parsea los comandos del feature y construye ``info``.

        ``outputs`` permite aprender offline a partir de salidas ya capturadas.
        """
        if self.device is None and outputs is None:
            raise NetfishError("learn() necesita un device o un dict de outputs")
        for cmd in self.commands_for(self.os):
            try:
                if outputs is not None:
                    if cmd not in outputs:
                        raise MissingOutputError(f"no se proporcionó salida para {cmd!r}")
                    self.outputs[cmd] = outputs[cmd]
                    self.raw[cmd] = _parse_offline(self.os, cmd, outputs[cmd])
                else:
                    assert self.device is not None
                    # Execute first and keep the raw text, so it is preserved even when
                    # the parser fails (evidence + offline reparse).
                    text = str(self.device.execute(cmd))
                    self.outputs[cmd] = text
                    if looks_like_cli_error(text):
                        raise CommandError(cmd, text)
                    self.raw[cmd] = self.device.parse(cmd, output=text)
            except Exception as exc:  # un comando fallido no aborta todo el learn
                log.info("learn %s: %r failed: %s", self.name, cmd, exc)
                self.errors[cmd] = f"{type(exc).__name__}: {exc}"
                self.failures[cmd] = exc
        if not self.raw:
            detail = json.dumps(self.errors, ensure_ascii=False)
            raise NetfishError(f"learn({self.name!r}) no obtuvo datos: {detail}")
        self.info = self.build(self.raw)
        self.learned_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        return self

    def build(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        """Convierte ``{comando: salida_parseada}`` en el modelo normalizado.

        Por defecto busca ``build_<os>`` y si no existe fusiona las salidas.
        """
        method = getattr(self, f"build_{self.os}", None)
        if method is not None:
            return dict(method(parsed))
        merged: dict[str, Any] = {}
        for data in parsed.values():
            merged.update(data)
        return merged

    # ------------------------------------------------------------------ #
    # Serialización y comparación
    # ------------------------------------------------------------------ #
    def to_dict(self) -> dict[str, Any]:
        return {
            "feature": self.name,
            "device": self.device.name if self.device else None,
            "os": self.os,
            "learned_at": self.learned_at,
            "info": self.info,
            "errors": self.errors,
        }

    def save(self, path: str | Path) -> Path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(self.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
        return p

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Feature:
        obj = cls(None, os=data.get("os") or "")
        obj.info = data.get("info", {})
        obj.errors = data.get("errors", {})
        obj.learned_at = data.get("learned_at")
        return obj

    def diff(self, other: Feature | dict[str, Any], exclude: list[str] | None = None) -> DiffResult:
        from ..diff import diff

        after = other.info if isinstance(other, Feature) else other
        return diff(self.info, after, exclude=[*self.diff_exclude, *(exclude or [])])


def _parse_offline(os: str, command: str, output: str) -> dict[str, Any]:
    """Parser nativo y, si no hay, el de Genie (igual que ``Device.parse``)."""
    from ..engine import get_engine
    from ..exceptions import ParserNotFoundError

    try:
        return get_engine().parse(os, command, output)
    except ParserNotFoundError:
        from ..genie_compat import genie_available, genie_parse

        if not genie_available():
            raise
        return genie_parse(os, command, output)


_FEATURES: dict[str, type[Feature]] = {}


def register_feature(cls: type[Feature]) -> type[Feature]:
    """Decorador para registrar un feature (también vía entry point ``netfish.features``)."""
    if not cls.name:
        raise ValueError(f"{cls.__name__} necesita un atributo 'name'")
    _FEATURES[cls.name] = cls
    return cls

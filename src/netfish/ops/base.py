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
    # ---- 0.3.1 model metadata ------------------------------------------------------
    #: version of the structure of ``info`` (bumped on incompatible changes)
    schema_version: ClassVar[int] = 1
    #: fields an object of the model can have (reported as supported / missing)
    fields: ClassVar[tuple[str, ...]] = ()
    #: report grouping: interfaces, layer2, layer3, neighbors, hardware, system,
    #: security, poe, platform, general
    category: ClassVar[str] = "general"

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
        #: command -> parser selection outcome (0.3.1, when parsed in a collection cycle)
        self.parse_notes: dict[str, Any] = {}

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

    def learn(self, outputs: dict[str, str] | None = None, *, context: Any = None) -> Feature:
        """Ejecuta y parsea los comandos del feature y construye ``info``.

        ``outputs`` permite aprender offline a partir de salidas ya capturadas.
        ``context`` (0.3.1) is a collection cycle context whose parse cache is used.
        """
        if self.device is None and outputs is None:
            raise NetfishError("learn() necesita un device o un dict de outputs")
        for cmd in self.commands_for(self.os):
            try:
                if outputs is not None:
                    if cmd not in outputs:
                        raise MissingOutputError(f"no se proporcionó salida para {cmd!r}")
                    self.outputs[cmd] = outputs[cmd]
                    if context is not None:
                        self.raw[cmd] = _parse_in_cycle(context, cmd, outputs[cmd],
                                                        self.parse_notes)
                    else:
                        self.raw[cmd] = _parse_offline(self.os, cmd, outputs[cmd])
                else:
                    assert self.device is not None
                    # Execute first and keep the raw text, so it is preserved even when
                    # the parser fails (evidence + offline reparse).
                    text = str(self.device.execute(cmd))
                    self.outputs[cmd] = text
                    if looks_like_cli_error(text):
                        raise CommandError(cmd, text)
                    ctx = getattr(self.device, "collection", None)
                    if ctx is not None:
                        self.raw[cmd] = _parse_in_cycle(ctx, cmd, text, self.parse_notes)
                    else:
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
    # Model metadata (0.3.1)
    # ------------------------------------------------------------------ #
    def completeness(self) -> str:
        """COMPLETE, PARTIAL (some commands failed), EMPTY (no objects) or FAILED."""
        if not self.raw:
            return "FAILED"
        if self.errors:
            return "PARTIAL"
        if _is_empty(self.info):
            return "EMPTY"
        return "COMPLETE"

    def model_meta(self, evidence: dict[str, dict[str, Any]] | None = None, *,
                   auto: bool = False) -> dict[str, Any]:
        """Versioned schema, completeness, supported/missing fields and evidence refs.

        Missing fields are fields the model supports that no object has: the
        device did not print them (or the platform does not have them). They are
        never filled with invented values.
        """
        keys: set[str] = set()
        _keys(self.info, keys, 0)
        ev = evidence or {}
        refs = []
        try:
            cmds = self.commands_for(self.os) if self.os else ()
        except FeatureNotSupportedError:
            cmds = ()
        for cmd in cmds:
            rec = ev.get(cmd)
            ref: dict[str, Any] = {"command": cmd}
            if rec is not None:
                ref.update({k: rec.get(k) for k in ("executed", "checksum", "started_at",
                                                    "status", "run_id")})
            ref["parsed"] = cmd in self.raw
            if cmd in self.errors:
                ref["error"] = self.errors[cmd]
            note = self.parse_notes.get(cmd)
            if note is not None:
                ref["parser"] = note.parser
                ref["parse_status"] = note.status.value
            refs.append(ref)
        meta: dict[str, Any] = {
            "feature": self.name, "schema_version": self.schema_version,
            "category": self.category, "platform": self.os, "collected_at": self.learned_at,
            "completeness": self.completeness(), "objects": _count_objects(self.info),
            "supported_fields": list(self.fields),
            "missing_fields": [f for f in self.fields if f not in keys],
            "evidence": refs}
        if auto:
            meta["auto"] = True
        if self.parse_notes:
            meta["_notes"] = {c: n.to_dict() for c, n in self.parse_notes.items()}
        return meta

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


def _is_empty(value: Any) -> bool:
    if isinstance(value, dict):
        return all(_is_empty(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return all(_is_empty(v) for v in value)
    return value in (None, "", 0, False)


def _keys(value: Any, out: set[str], depth: int) -> None:
    if depth > 5:
        return
    if isinstance(value, dict):
        for k, v in value.items():
            out.add(str(k))
            _keys(v, out, depth + 1)
    elif isinstance(value, list):
        for v in value:
            _keys(v, out, depth + 1)


def _count_objects(info: Any) -> int:
    """Objects of a model: entries of its main mapping (heuristic for reports)."""
    if not isinstance(info, dict):
        return 0
    maps = [v for v in info.values() if isinstance(v, dict)]
    if maps and len(maps) == len(info):  # {name: {...}} - every value is an object
        return len(info)
    biggest = max((len(v) for v in maps), default=0)
    return biggest


def _parse_in_cycle(ctx: Any, command: str, output: str, notes: dict[str, Any]
                    ) -> dict[str, Any]:
    """Parse through the cycle's parse cache (schema-compatible parsers only)."""
    from ..parsing import FEATURE_CANDIDATES

    outcome = ctx.parse(command, output, candidates=FEATURE_CANDIDATES)
    notes[command] = outcome
    if outcome.data is not None and outcome.status.has_data:
        return dict(outcome.data)
    if outcome.exception is not None:
        raise outcome.exception
    from ..exceptions import EmptyOutputError, ParserNotFoundError

    if outcome.status.value == "NO_PARSER":
        raise ParserNotFoundError(ctx.platform, command, [])
    raise EmptyOutputError(f"{command}: {outcome.error or 'the output produced no data'}")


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

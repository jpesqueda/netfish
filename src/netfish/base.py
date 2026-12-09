"""Clases base para parsers (filosofía Genie: cli(), yang(), rest()...).

Un parser concreto declara:

* ``os``       -> tupla de sistemas operativos que soporta (``("iosxe", "ios")``).
* ``commands`` -> tupla de comandos; admite placeholders ``{nombre}`` que se
                  pasan como kwargs a ``cli()``.
* ``schema``   -> modelo Pydantic v2 opcional que valida y normaliza la salida.

No depende de ninguna conexión: siempre recibe ``output: str``.
"""

from __future__ import annotations

import importlib
import importlib.resources
from typing import Any, ClassVar

from pydantic import BaseModel, ValidationError

from .exceptions import EmptyOutputError, SchemaValidationError, TemplateEngineNotInstalledError


class BaseParser:
    """Clase base de todos los parsers.

    Sólo se registran subclases que declaren ``os`` y ``commands``.
    """

    os: ClassVar[tuple[str, ...]] = ()
    commands: ClassVar[tuple[str, ...]] = ()
    schema: ClassVar[type[BaseModel] | None] = None

    #: Si es True, un resultado vacío lanza EmptyOutputError (comportamiento Genie).
    raise_on_empty: ClassVar[bool] = True

    def __init__(self, device: Any = None) -> None:
        # `device` es opcional y meramente informativo (p.ej. una conexión
        # Netmiko); el parser nunca lo usa para conectarse.
        self.device = device

    # ------------------------------------------------------------------ #
    # Contextos (como en Genie). Cada subclase implementa los que soporte.
    # ------------------------------------------------------------------ #
    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        raise NotImplementedError(f"{type(self).__name__} no implementa el contexto 'cli'")

    def yang(self, output: str, **kwargs: Any) -> dict[str, Any]:
        raise NotImplementedError(f"{type(self).__name__} no implementa el contexto 'yang'")

    def rest(self, output: str, **kwargs: Any) -> dict[str, Any]:
        raise NotImplementedError(f"{type(self).__name__} no implementa el contexto 'rest'")

    # ------------------------------------------------------------------ #
    # API pública
    # ------------------------------------------------------------------ #
    def parse(self, output: str, *, context: str = "cli", **kwargs: Any) -> dict[str, Any]:
        """Ejecuta el contexto indicado, valida contra el esquema y devuelve un dict JSON-safe."""
        handler = getattr(self, context, None)
        if handler is None or context.startswith("_") or context == "parse":
            raise ValueError(f"Contexto desconocido: {context!r}")
        output = normalize_newlines(output)
        result = handler(output, **kwargs)
        if not result and self.raise_on_empty:
            raise EmptyOutputError(f"{type(self).__name__}: la salida no produjo datos")
        return self.validate(result)

    @classmethod
    def validate(cls, data: dict[str, Any]) -> dict[str, Any]:
        """Valida ``data`` con ``schema`` (si existe) y lo serializa a tipos JSON."""
        if cls.schema is None:
            return data
        try:
            model = cls.schema.model_validate(data)
        except ValidationError as exc:
            raise SchemaValidationError(f"{cls.__name__}: {exc}") from exc
        return model.model_dump(mode="json", exclude_none=True)

    @classmethod
    def is_concrete(cls) -> bool:
        return bool(cls.os) and bool(cls.commands)


class TemplateParser(BaseParser):
    """Parser declarativo basado en plantillas TTP o TextFSM.

    Subclases definen ``template_engine`` (``"ttp"`` | ``"textfsm"``) y
    ``template`` (nombre del archivo dentro del subpaquete ``templates`` junto
    al módulo del parser). Opcionalmente sobreescriben ``transform()`` para
    adaptar la salida cruda del motor al esquema.
    """

    template_engine: ClassVar[str] = "ttp"
    template: ClassVar[str] = ""
    template_package: ClassVar[str] = "templates"

    @classmethod
    def template_text(cls) -> str:
        # importlib.resources funciona igual en Windows, dentro de wheels y zips.
        pkg = cls.__module__.rpartition(".")[0]
        templates = importlib.resources.files(pkg).joinpath(cls.template_package)
        resource = templates.joinpath(cls.template)
        return resource.read_text(encoding="utf-8")

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        if self.template_engine == "ttp":
            raw: Any = self._run_ttp(output)
        elif self.template_engine == "textfsm":
            raw = self._run_textfsm(output)
        else:
            raise ValueError(f"Motor de plantillas no soportado: {self.template_engine}")
        return self.transform(raw, **kwargs)

    def transform(self, raw: Any, **kwargs: Any) -> dict[str, Any]:
        """Hook para convertir la salida del motor al formato del esquema."""
        if isinstance(raw, dict):
            return raw
        return {"items": raw}

    # -- motores ---------------------------------------------------------- #
    def _run_ttp(self, output: str) -> Any:
        ttp_mod = _optional_import("ttp", extra="ttp")
        parser = ttp_mod.ttp(data=output, template=self.template_text())
        parser.parse()
        # results(): [ [ {template results} ] ] para un único input
        results = parser.result(structure="list")
        return results[0][0] if results and results[0] else {}

    def _run_textfsm(self, output: str) -> list[dict[str, Any]]:
        import io

        textfsm_mod = _optional_import("textfsm", extra="textfsm")
        fsm = textfsm_mod.TextFSM(io.StringIO(self.template_text()))
        rows = fsm.ParseText(output)
        keys = [h.lower() for h in fsm.header]
        return [dict(zip(keys, row, strict=True)) for row in rows]


def _optional_import(name: str, extra: str) -> Any:
    try:
        return importlib.import_module(name)
    except ImportError as exc:  # pragma: no cover - depende del entorno
        raise TemplateEngineNotInstalledError(
            f"'{name}' no está instalado. Instala con: pip install \"netfish[{extra}]\""
        ) from exc


def normalize_newlines(text: str) -> str:
    """Convierte CRLF/CR (típico en Windows y en sesiones SSH) a LF."""
    return text.replace("\r\n", "\n").replace("\r", "\n")

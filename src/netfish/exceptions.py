"""Excepciones públicas de netfish."""

from __future__ import annotations


class NetfishError(Exception):
    """Base de todas las excepciones de la librería."""


class ParserNotFoundError(NetfishError, LookupError):
    """No existe un parser registrado para la combinación os + comando."""

    def __init__(self, os: str, command: str, available: list[str] | None = None) -> None:
        self.os = os
        self.command = command
        self.available = available or []
        hint = ""
        if self.available:
            hint = f" Comandos disponibles para '{os}': {', '.join(self.available)}"
        super().__init__(f"No hay parser para os='{os}' command='{command}'.{hint}")


class EmptyOutputError(NetfishError, ValueError):
    """El parser no extrajo ningún dato (equivalente a SchemaEmptyParserError de Genie)."""


class SchemaValidationError(NetfishError, ValueError):
    """La salida del parser no cumple su esquema Pydantic."""


class TemplateEngineNotInstalledError(NetfishError, ImportError):
    """Se pidió un parser basado en plantilla pero el motor (ttp/textfsm) no está instalado."""


class TestbedError(NetfishError, ValueError):
    """Testbed YAML inválido o dispositivo inexistente."""

    __test__ = False


class CredentialError(NetfishError):
    """No se pudo resolver una credencial (env, keyring, ...) o está en texto plano."""


class DeviceConnectionError(NetfishError):
    """Fallo al conectar o al ejecutar comandos en un dispositivo."""


class NotConnectedError(DeviceConnectionError):
    """Se intentó ejecutar un comando sin conexión abierta."""


class FeatureNotSupportedError(NetfishError, LookupError):
    """learn() de un feature no soportado para el OS del dispositivo."""

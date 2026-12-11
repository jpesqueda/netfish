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


class SessionTimeoutError(DeviceConnectionError, TimeoutError):
    """No llegó el prompt (o el diálogo esperado) antes del timeout.

    ``buffer`` contiene la última salida recibida, útil para depurar patrones.
    """

    def __init__(self, message: str, buffer: str = "") -> None:
        self.buffer = buffer
        tail = buffer[-300:].replace("\r", "")
        super().__init__(f"{message}\n--- últimos datos recibidos ---\n{tail}" if tail else message)


class ChannelClosedError(DeviceConnectionError):
    """El equipo cerró la sesión (p.ej. durante un reload)."""


class StateTransitionError(DeviceConnectionError):
    """No se pudo llevar la sesión al estado pedido (enable, config, ...)."""


# --------------------------------------------------------------------------- #
# 0.2.0: finer-grained collection errors (all keep DeviceConnectionError as
# base, so existing ``except DeviceConnectionError`` handlers still catch them).
# --------------------------------------------------------------------------- #
class AuthenticationError(DeviceConnectionError):
    """The device rejected the credentials. Never retried automatically."""


class ConnectionTimeoutError(DeviceConnectionError, TimeoutError):
    """The device did not answer within the connection timeout."""


class CommandError(DeviceConnectionError):
    """A command could not be executed, or the device answered with an error."""

    def __init__(self, command: str, output: str = "", pattern: str = "",
                 message: str | None = None) -> None:
        self.command = command
        self.output = output
        self.pattern = pattern
        text = message or f"Command {command!r} failed"
        if output.strip():
            text += f":\n{output.strip()}"
        super().__init__(text)


class CommandTimeoutError(CommandError, TimeoutError):
    """A command did not complete within the command timeout."""


class SnapshotError(NetfishError):
    """A snapshot could not be written or read."""


class SnapshotExistsError(SnapshotError, FileExistsError):
    """The target directory already holds a snapshot and overwrite was not allowed."""


class SnapshotIntegrityError(SnapshotError):
    """The snapshot manifest is missing, corrupt, or its checksums do not match."""


class MissingOutputError(NetfishError, LookupError):
    """No raw output is available for a command (offline learn/reparse)."""

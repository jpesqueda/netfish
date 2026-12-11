"""Interfaz común de backends de conexión.

Un backend sabe abrir/cerrar una sesión y enviar comandos. ``Device`` sólo
habla con esta interfaz, así se puede cambiar Netmiko por Scrapli (o por el
backend ``mock`` en tests) sin tocar los scripts.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable, Sequence
from typing import Any

from ..exceptions import (
    AuthenticationError,
    CommandError,
    CommandTimeoutError,
    ConnectionTimeoutError,
    DeviceConnectionError,
)

#: OS de netfish -> device_type de Netmiko
OS_TO_NETMIKO: dict[str, str] = {
    "ios": "cisco_ios",
    "iosxe": "cisco_xe",
    "nxos": "cisco_nxos",
    "iosxr": "cisco_xr",
    "asa": "cisco_asa",
    "eos": "arista_eos",
    "junos": "juniper_junos",
    "f5": "f5_tmsh",
    "fortios": "fortinet",
    "panos": "paloalto_panos",
    "linux": "linux",
}

#: OS de netfish -> platform de Scrapli
OS_TO_SCRAPLI: dict[str, str] = {
    "ios": "cisco_iosxe",
    "iosxe": "cisco_iosxe",
    "nxos": "cisco_nxos",
    "iosxr": "cisco_iosxr",
    "eos": "arista_eos",
    "junos": "juniper_junos",
}


class Backend(ABC):
    """Contrato mínimo que implementa cada backend."""

    name: str = "base"
    #: keyword of ``send_command`` that sets a per-command timeout (None: not supported)
    timeout_kwarg: str | None = None

    def __init__(self, *, os: str, host: str | None, port: int | None,
                 credentials: dict[str, Any], settings: dict[str, Any],
                 device_name: str | None = None, protocol: str | None = None) -> None:
        self.os = os
        self.host = host
        self.port = port
        self.credentials = credentials
        self.settings = dict(settings)
        #: nombre del equipo en el testbed y protocolo de la conexión (ssh, telnet, mock...)
        self.device_name = device_name or host or "device"
        self.protocol = protocol

    @abstractmethod
    def connect(self) -> None: ...

    @abstractmethod
    def disconnect(self) -> None: ...

    @property
    @abstractmethod
    def connected(self) -> bool: ...

    @abstractmethod
    def send_command(self, command: str, **kwargs: Any) -> str: ...

    @abstractmethod
    def send_config(self, lines: Sequence[str], **kwargs: Any) -> str: ...

    def cli_session(self) -> Any:
        """Sesión con estados (:class:`~netfish.session.CliSession` o ``HASession``).

        Los backends que no la soportan devuelven ``None``; entonces enable,
        reload, diálogos y switchover no están disponibles.
        """
        return None

    def __repr__(self) -> str:
        return f"<{type(self).__name__} {self.host}:{self.port} connected={self.connected}>"


_REGISTRY: dict[str, Callable[..., Backend]] = {}


def register_backend(name: str) -> Callable[[type[Backend]], type[Backend]]:
    """Decorador para registrar backends propios: ``@register_backend("mi_ssh")``."""

    def deco(cls: type[Backend]) -> type[Backend]:
        cls.name = name
        _REGISTRY[name] = cls
        return cls

    return deco


def get_backend(name: str) -> Callable[..., Backend]:
    # Import perezoso de los backends integrados (no importan netmiko/scrapli
    # hasta que se conecta).
    from . import mock, native_backend, netmiko_backend, scrapli_backend  # noqa: F401

    try:
        return _REGISTRY[name]
    except KeyError as exc:
        raise ValueError(
            f"Backend desconocido {name!r}. Disponibles: {', '.join(sorted(_REGISTRY))}"
        ) from exc


def connect_error(exc: BaseException, message: str) -> DeviceConnectionError:
    """Wrap a third-party connection exception in the matching netfish exception.

    Netmiko/Scrapli are optional, so their classes are matched by name:
    ``*Authentication*`` -> :class:`AuthenticationError`, ``*Timeout*`` ->
    :class:`ConnectionTimeoutError`, anything else -> :class:`DeviceConnectionError`.
    """
    name = type(exc).__name__.lower()
    if "authentication" in name:
        return AuthenticationError(message)
    if "timeout" in name or isinstance(exc, TimeoutError):
        return ConnectionTimeoutError(message)
    return DeviceConnectionError(message)


def command_error(exc: BaseException, command: str) -> CommandError:
    """Wrap a third-party exception raised while running ``command``."""
    name = type(exc).__name__.lower()
    if "timeout" in name or isinstance(exc, TimeoutError):
        return CommandTimeoutError(command, message=f"Command {command!r} timed out: {exc}")
    return CommandError(command, message=f"Command {command!r} failed: {exc}")

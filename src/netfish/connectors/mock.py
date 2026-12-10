"""Backend ``mock``: reproduce salidas grabadas, sin red.

Útil para tests, CI y desarrollo offline (equivalente a los "mock devices").

Configuración en el testbed::

    connections:
      cli:
        backend: mock
        settings:
          outputs_dir: mocks/R1        # un .txt por comando
          outputs:                     # o salidas en línea
            show clock: "10:00:00 UTC Mon Dec 7 2026"

Nombre de archivo: el comando en minúsculas, espacios -> ``_``, caracteres
no válidos en Windows (``|<>:"/\\?*``) -> ``_``. Ejemplo:
``show ip interface brief`` -> ``show_ip_interface_brief.txt``.

Failure simulation (0.2.0) in ``settings``: ``fail_connect``, ``fail_auth``,
``fail_timeout`` (connection stage) and ``timeout_commands: [cmd, ...]``.
A command with no recorded output raises :class:`~netfish.exceptions.CommandError`.

Se puede cambiar el estado entre llamadas con ``backend.load_dir(...)`` o
``backend.outputs[...] = ...`` (p.ej. para simular un antes/después).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ..exceptions import (
    AuthenticationError,
    CommandError,
    CommandTimeoutError,
    ConnectionTimeoutError,
    DeviceConnectionError,
    NotConnectedError,
)
from .base import Backend, register_backend

_BAD = re.compile(r'[|<>:"/\\?*\s]+')


def command_to_filename(command: str) -> str:
    return _BAD.sub("_", " ".join(command.lower().split())).strip("_") + ".txt"


@register_backend("mock")
class MockBackend(Backend):
    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.outputs: dict[str, str] = {}
        self.config_log: list[str] = []
        self.history: list[str] = []
        self._connected = False
        if self.settings.get("outputs_dir"):
            self.load_dir(self.settings["outputs_dir"])
        for cmd, out in (self.settings.get("outputs") or {}).items():
            self.outputs[" ".join(cmd.lower().split())] = out

    def load_dir(self, directory: str | Path) -> None:
        path = Path(directory)
        if not path.is_absolute() and self.settings.get("_base_dir"):
            path = Path(self.settings["_base_dir"]) / path
        if not path.is_dir():
            raise DeviceConnectionError(f"mock: no existe el directorio {path}")
        self._files = {f.name.lower(): f for f in path.glob("*.txt")}
        self._dir = path

    def connect(self) -> None:
        if self.settings.get("fail_connect"):
            raise DeviceConnectionError(f"mock: fallo de conexión simulado a {self.host}")
        if self.settings.get("fail_auth"):
            raise AuthenticationError(f"mock: simulated authentication failure on {self.host}")
        if self.settings.get("fail_timeout"):
            raise ConnectionTimeoutError(f"mock: simulated connection timeout to {self.host}")
        self._connected = True

    def disconnect(self) -> None:
        self._connected = False

    @property
    def connected(self) -> bool:
        return self._connected

    def send_command(self, command: str, **kwargs: Any) -> str:
        if not self._connected:
            raise NotConnectedError("mock: no conectado")
        self.history.append(command)
        if command in (self.settings.get("timeout_commands") or ()):
            raise CommandTimeoutError(command, message=f"mock: simulated timeout for {command!r}")
        key = " ".join(command.lower().split())
        if key in self.outputs:
            return str(self.outputs[key])
        f = getattr(self, "_files", {}).get(command_to_filename(command))
        if f is not None:
            return str(f.read_text(encoding="utf-8-sig"))
        raise CommandError(command, message=f"mock: no hay salida grabada para {command!r}")

    def send_config(self, lines: Sequence[str], **kwargs: Any) -> str:
        if not self._connected:
            raise NotConnectedError("mock: no conectado")
        self.config_log.extend(lines)
        return "\n".join(f"(config)# {line}" for line in lines)

"""Backend Netmiko (Paramiko, SSH puro en Python: nativo en Windows)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ..exceptions import DeviceConnectionError, NotConnectedError
from .base import OS_TO_NETMIKO, Backend, command_error, connect_error, register_backend


@register_backend("netmiko")
class NetmikoBackend(Backend):
    timeout_kwarg = "read_timeout"

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._conn: Any = None

    def _params(self) -> dict[str, Any]:
        settings = dict(self.settings)
        device_type = settings.pop("device_type", None) or OS_TO_NETMIKO.get(self.os)
        if not device_type:
            raise DeviceConnectionError(
                f"No hay device_type de Netmiko para os={self.os!r}; "
                "indícalo en connections.<via>.settings.device_type"
            )
        params: dict[str, Any] = {
            "device_type": device_type,
            "host": self.host,
            "username": self.credentials.get("username"),
            "password": self.credentials.get("password"),
            **settings,
        }
        if self.port:
            params["port"] = self.port
        if self.credentials.get("enable_password"):
            params["secret"] = self.credentials["enable_password"]
        return params

    def connect(self) -> None:
        try:
            from netmiko import ConnectHandler
        except ImportError as exc:
            raise DeviceConnectionError(
                'Netmiko no está instalado: pip install "netfish[netmiko]"'
            ) from exc
        try:
            self._conn = ConnectHandler(**self._params())
            if self.credentials.get("enable_password"):
                self._conn.enable()
        except Exception as exc:
            raise connect_error(exc, f"Netmiko no pudo conectar a {self.host}: {exc}") from exc

    def disconnect(self) -> None:
        if self._conn is not None:
            try:
                self._conn.disconnect()
            finally:
                self._conn = None

    @property
    def connected(self) -> bool:
        return self._conn is not None and bool(self._conn.is_alive())

    def _require(self) -> Any:
        if self._conn is None:
            raise NotConnectedError("No hay conexión abierta; llama a device.connect()")
        return self._conn

    def send_command(self, command: str, **kwargs: Any) -> str:
        conn = self._require()
        try:
            return str(conn.send_command(command, **kwargs))
        except Exception as exc:
            raise command_error(exc, command) from exc

    def send_config(self, lines: Sequence[str], **kwargs: Any) -> str:
        conn = self._require()
        out = str(conn.send_config_set(list(lines), **kwargs))
        return out

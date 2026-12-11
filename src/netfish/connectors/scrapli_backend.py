"""Backend Scrapli.

En Windows el transporte ``system`` de Scrapli no funciona (usa pty), así que
por defecto se usa ``paramiko`` (``pip install "netfish[scrapli]"``).
También sirve ``ssh2`` (``scrapli-ssh2``).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ..exceptions import CommandError, DeviceConnectionError, NotConnectedError
from .base import OS_TO_SCRAPLI, Backend, command_error, connect_error, register_backend


@register_backend("scrapli")
class ScrapliBackend(Backend):
    timeout_kwarg = "timeout_ops"

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._conn: Any = None

    def _params(self) -> dict[str, Any]:
        from .netmiko_backend import _NETFISH_KEYS

        settings = {k: v for k, v in self.settings.items() if k not in _NETFISH_KEYS}
        platform = settings.pop("platform", None) or OS_TO_SCRAPLI.get(self.os)
        if not platform:
            raise DeviceConnectionError(
                f"No hay platform de Scrapli para os={self.os!r}; "
                "indícalo en connections.<via>.settings.platform"
            )
        params: dict[str, Any] = {
            "platform": platform,
            "host": self.host,
            "auth_username": self.credentials.get("username"),
            "auth_password": self.credentials.get("password"),
            "auth_strict_key": False,
            "transport": "paramiko",
            **settings,
        }
        if self.port:
            params["port"] = self.port
        if self.credentials.get("enable_password"):
            params["auth_secondary"] = self.credentials["enable_password"]
        if params["transport"] == "system":
            raise DeviceConnectionError(
                "El transporte 'system' de Scrapli no funciona en Windows; usa 'paramiko' o 'ssh2'"
            )
        return params

    def connect(self) -> None:
        try:
            from scrapli import Scrapli
        except ImportError as exc:
            raise DeviceConnectionError(
                'Scrapli no está instalado: pip install "netfish[scrapli]"'
            ) from exc
        try:
            self._conn = Scrapli(**self._params())
            self._conn.open()
        except DeviceConnectionError:
            raise
        except Exception as exc:
            self._conn = None
            raise connect_error(exc, f"Scrapli no pudo conectar a {self.host}: {exc}") from exc

    def disconnect(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            finally:
                self._conn = None

    @property
    def connected(self) -> bool:
        return self._conn is not None and bool(self._conn.isalive())

    def _require(self) -> Any:
        if self._conn is None:
            raise NotConnectedError("No hay conexión abierta; llama a device.connect()")
        return self._conn

    def send_command(self, command: str, **kwargs: Any) -> str:
        conn = self._require()
        try:
            response = conn.send_command(command, **kwargs)
        except Exception as exc:
            raise command_error(exc, command) from exc
        if getattr(response, "failed", False) is True:
            # Scrapli flags outputs such as "% Invalid input" as failed.
            raise CommandError(command, str(response.result))
        return str(response.result)

    def send_config(self, lines: Sequence[str], **kwargs: Any) -> str:
        return str(self._require().send_configs(list(lines), **kwargs).result)

"""Backend Netmiko (Paramiko, SSH puro en Python: nativo en Windows)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from ..exceptions import DeviceConnectionError, NotConnectedError
from .base import OS_TO_NETMIKO, Backend, command_error, connect_error, register_backend

#: Claves de netfish que no entiende ConnectHandler (``timeout`` sí es de Netmiko).
_NETFISH_KEYS = {"console", "learn_hostname", "hostname", "login_timeout", "reload_timeout",
                 "poll_interval", "init_exec_commands", "init_config_commands",
                 "error_patterns", "save_config", "settle"}


@register_backend("netmiko")
class NetmikoBackend(Backend):
    timeout_kwarg = "read_timeout"

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._conn: Any = None
        self._session: Any = None

    def _params(self) -> dict[str, Any]:
        settings = {k: v for k, v in self.settings.items() if k not in _NETFISH_KEYS}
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
        self._session = None

    def cli_session(self) -> Any:
        """Sesión con estados encima del canal de Netmiko (diálogos, reload, enable).

        Tras un reload la sesión vuelve a llamar a ``ConnectHandler``.
        """
        if self._session is None and self._conn is not None:
            from ..session import CliSession, NetmikoChannel
            from .native_backend import session_kwargs

            def factory() -> NetmikoChannel:
                if self._conn is None or not self._conn.is_alive():
                    self.connect()
                return NetmikoChannel(self._conn)

            kwargs = {"init_exec_commands": [], **session_kwargs(self.settings)}
            kwargs.pop("timeout", None)  # en Netmiko es el timeout de conexión
            self._session = CliSession(factory, os=self.os, credentials=self.credentials,
                                       name=self.device_name, logged_in=True, **kwargs)
            self._session.connect()
        return self._session

    @property
    def connected(self) -> bool:
        return self._conn is not None and bool(self._conn.is_alive())

    def _require(self) -> Any:
        if self._conn is None:
            raise NotConnectedError("No hay conexión abierta; llama a device.connect()")
        return self._conn

    def _show_prompt(self, conn: Any) -> str | None:
        """Use the login-time IOS prompt instead of probing before every show.

        IOSv can return a transient ^@ while Netmiko probes for a prompt.
        Restrict the workaround to Cisco IOS/IOS-XE and validated hostnames.
        Netmiko's Cisco IOS driver truncates base_prompt to 16 characters
        for config mode; permit the remainder of a hostname in exec mode.
        """
        driver = self.settings.get("device_type") or OS_TO_NETMIKO.get(self.os)
        if self.os not in {"ios", "iosxe"} or driver not in {"cisco_ios", "cisco_xe"}:
            return None
        base = getattr(conn, "base_prompt", None)
        if not isinstance(base, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}", base):
            return None
        suffix = r"[A-Za-z0-9_.-]{0,47}" if len(base) == 16 else ""
        return rf"(?m)^{re.escape(base)}{suffix}[>#][ \t]*\r?$"

    def send_command(self, command: str, **kwargs: Any) -> str:
        conn = self._require()
        # Preserve caller-specified patterns, interactive commands and other vendors.
        words = command.split()
        if (words and words[0].lower() == "show"
                and "expect_string" not in kwargs and "auto_find_prompt" not in kwargs):
            pattern = self._show_prompt(conn)
            if pattern is not None:
                kwargs["expect_string"] = pattern
                kwargs["auto_find_prompt"] = False
        try:
            return str(conn.send_command(command, **kwargs))
        except Exception as exc:
            raise command_error(exc, command) from exc

    def send_config(self, lines: Sequence[str], **kwargs: Any) -> str:
        conn = self._require()
        out = str(conn.send_config_set(list(lines), **kwargs))
        return out

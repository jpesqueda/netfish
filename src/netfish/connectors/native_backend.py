"""Backend ``native``: sesión con estados propia de netfish sobre SSH o Telnet.

A diferencia de Netmiko/Scrapli, este backend controla el prompt con una
máquina de estados (:mod:`netfish.session`): login en banda, enable,
diálogos, reload con reconexión, consola vía terminal server y HA.

Testbed::

    R1:
      os: iosxe
      connections:
        console:
          protocol: telnet          # terminal server
          ip: ts1.lab
          port: 2003
          backend: native
          settings:
            console: true           # despierta la línea y espera el arranque en reloads
            login_timeout: 90
        cli:
          protocol: ssh
          ip: 10.0.0.1
          backend: native
          settings:
            learn_hostname: true
            init_exec_commands: [terminal length 0, terminal width 0]

HA (dos RPs)::

        console:
          backend: native
          a: {protocol: telnet, ip: ts1.lab, port: 2003}
          b: {protocol: telnet, ip: ts1.lab, port: 2004}
          settings: {console: true}
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ..exceptions import DeviceConnectionError, NotConnectedError
from .base import Backend, get_backend, register_backend

_TRANSPORT_KEYS = {"transport", "key_file", "strict_host_key", "width", "height", "encoding",
                   "conn_timeout"}


def session_kwargs(settings: dict[str, Any]) -> dict[str, Any]:
    from ..session import SESSION_KEYS

    return {k: v for k, v in settings.items() if k in SESSION_KEYS}


@register_backend("native")
class NativeBackend(Backend):
    timeout_kwarg = "timeout"

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.session: Any = None

    @property
    def transport(self) -> str:
        t = self.settings.get("transport") or self.protocol or "ssh"
        return "telnet" if t == "telnet" else "ssh"

    def _channel(self) -> Any:
        from ..session import SSHChannel, TelnetChannel

        if not self.host:
            raise DeviceConnectionError(f"{self.device_name}: la conexión no tiene ip/host")
        conn_timeout = float(self.settings.get("conn_timeout", 30))
        if self.transport == "telnet":
            return TelnetChannel(self.host, self.port, timeout=conn_timeout,
                                 encoding=self.settings.get("encoding", "utf-8"))
        return SSHChannel(
            self.host,
            self.port,
            username=self.credentials.get("username"),
            password=self.credentials.get("password"),
            key_file=self.settings.get("key_file"),
            timeout=conn_timeout,
            strict_host_key=bool(self.settings.get("strict_host_key", False)),
            width=int(self.settings.get("width", 511)),
            height=int(self.settings.get("height", 1000)),
            encoding=self.settings.get("encoding", "utf-8"),
        )

    def build_session(self) -> Any:
        from ..session import CliSession

        return CliSession(self._channel, os=self.os, credentials=self.credentials,
                          name=self.device_name, **session_kwargs(self.settings))

    def connect(self) -> None:
        self.session = self.build_session()
        self.session.connect()

    def disconnect(self) -> None:
        if self.session is not None:
            self.session.disconnect()

    @property
    def connected(self) -> bool:
        return self.session is not None and self.session.connected

    def cli_session(self) -> Any:
        return self.session

    def _require(self) -> Any:
        if not self.connected:
            raise NotConnectedError(f"{self.device_name}: no conectado; llama a connect()")
        return self.session

    def send_command(self, command: str, **kwargs: Any) -> str:
        return str(self._require().execute(command, **kwargs))

    def send_config(self, lines: Sequence[str], **kwargs: Any) -> str:
        return str(self._require().configure(list(lines), **kwargs))


class HABackend(Backend):
    """Agrupa un backend por RP (``a``/``b``) bajo una :class:`HASession`."""

    name = "ha"

    def __init__(self, *, peers: dict[str, dict[str, Any]], backend: str, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        factory = get_backend(backend)
        self.backend_name = backend
        self.children: dict[str, Backend] = {}
        for key, peer in peers.items():
            child = factory(
                os=self.os,
                host=peer.get("ip") or peer.get("host") or self.host,
                port=peer.get("port") or self.port,
                credentials=self.credentials,
                settings={**self.settings, **(peer.get("settings") or {}), "_ha_key": key},
                device_name=f"{self.device_name}[{key}]",
                protocol=peer.get("protocol") or self.protocol,
            )
            if not hasattr(child, "build_session"):
                raise DeviceConnectionError(
                    f"{self.device_name}: el backend {backend!r} no soporta HA; "
                    "usa 'native' o 'mock'"
                )
            self.children[key] = child
        self.session: Any = None

    def connect(self) -> None:
        from ..session import HASession

        if self.backend_name == "mock":
            from .mock import prepare_ha

            prepare_ha(self.children)
        sessions = {k: c.build_session() for k, c in self.children.items()}  # type: ignore[attr-defined]
        for k, c in self.children.items():
            c.session = sessions[k]  # type: ignore[attr-defined]
        self.session = HASession(sessions, name=self.device_name,
                                 require_both=bool(self.settings.get("ha_require_both", False)))
        self.session.connect()

    def disconnect(self) -> None:
        if self.session is not None:
            self.session.disconnect()

    @property
    def connected(self) -> bool:
        return self.session is not None and self.session.connected

    def cli_session(self) -> Any:
        return self.session

    def send_command(self, command: str, **kwargs: Any) -> str:
        if not self.connected:
            raise NotConnectedError(f"{self.device_name}: no conectado")
        return str(self.session.execute(command, **kwargs))

    def send_config(self, lines: Sequence[str], **kwargs: Any) -> str:
        if not self.connected:
            raise NotConnectedError(f"{self.device_name}: no conectado")
        return str(self.session.configure(list(lines), **kwargs))

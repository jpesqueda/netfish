"""Canales de bytes hacia el equipo: SSH (Paramiko), Telnet (socket puro) y Netmiko.

Un canal sólo sabe abrir, cerrar, escribir y leer *sin bloquear* lo que haya
llegado. Toda la lógica de prompts y diálogos vive en
:class:`~netfish.session.session.CliSession`, que hace *polling* sobre
``read()``. No se usa ``pty``, ``fcntl``, ``termios`` ni ``select`` sobre
descriptores: todo funciona igual en Windows que en Linux.
"""

from __future__ import annotations

import contextlib
import logging
import socket
from abc import ABC, abstractmethod
from typing import Any

from ..exceptions import ChannelClosedError, DeviceConnectionError

log = logging.getLogger(__name__)


class Channel(ABC):
    """Interfaz mínima de un canal interactivo."""

    #: Fin de línea que se envía con ``sendline``.
    eol: str = "\n"

    @abstractmethod
    def open(self) -> None: ...

    @abstractmethod
    def close(self) -> None: ...

    @property
    @abstractmethod
    def is_open(self) -> bool: ...

    @abstractmethod
    def write(self, data: str) -> None: ...

    @abstractmethod
    def read(self) -> str:
        """Devuelve lo recibido hasta ahora (``""`` si no hay nada).

        Lanza :class:`ChannelClosedError` si el otro extremo cerró la sesión.
        """

    def sendline(self, line: str = "") -> None:
        self.write(line + self.eol)

    def __repr__(self) -> str:
        return f"<{type(self).__name__} open={self.is_open}>"


# --------------------------------------------------------------------------- #
# SSH con Paramiko
# --------------------------------------------------------------------------- #
class SSHChannel(Channel):
    """Shell interactivo SSH sobre Paramiko (Python puro, nativo en Windows)."""

    eol = "\n"

    def __init__(
        self,
        host: str,
        port: int | None = None,
        *,
        username: str | None = None,
        password: str | None = None,
        key_file: str | None = None,
        timeout: float = 30,
        strict_host_key: bool = False,
        width: int = 511,
        height: int = 1000,
        encoding: str = "utf-8",
    ) -> None:
        self.host = host
        self.port = port or 22
        self.username = username
        self.password = password
        self.key_file = key_file
        self.timeout = timeout
        self.strict_host_key = strict_host_key
        self.width = width
        self.height = height
        self.encoding = encoding
        self._client: Any = None
        self._chan: Any = None

    def open(self) -> None:
        try:
            import paramiko
        except ImportError as exc:
            raise DeviceConnectionError(
                'Paramiko no está instalado: pip install "netfish[ssh]"'
            ) from exc
        client = paramiko.SSHClient()
        client.load_system_host_keys()
        policy = paramiko.RejectPolicy() if self.strict_host_key else paramiko.AutoAddPolicy()
        client.set_missing_host_key_policy(policy)
        try:
            client.connect(
                self.host,
                port=self.port,
                username=self.username,
                password=self.password,
                key_filename=self.key_file,
                look_for_keys=bool(self.key_file),
                allow_agent=False,
                timeout=self.timeout,
                auth_timeout=self.timeout,
                banner_timeout=self.timeout,
            )
            chan = client.invoke_shell(width=self.width, height=self.height)
            chan.settimeout(0.0)
        except Exception as exc:
            client.close()
            raise DeviceConnectionError(f"SSH a {self.host}:{self.port} falló: {exc}") from exc
        self._client, self._chan = client, chan

    def close(self) -> None:
        for obj in (self._chan, self._client):
            if obj is not None:
                with contextlib.suppress(Exception):
                    obj.close()
        self._chan = self._client = None

    @property
    def is_open(self) -> bool:
        return self._chan is not None and not self._chan.closed

    def write(self, data: str) -> None:
        if not self.is_open:
            raise ChannelClosedError(f"SSH a {self.host}: canal cerrado")
        self._chan.sendall(data.encode(self.encoding))

    def read(self) -> str:
        if self._chan is None:
            raise ChannelClosedError(f"SSH a {self.host}: canal cerrado")
        chunks: list[bytes] = []
        while self._chan.recv_ready():
            data = self._chan.recv(65535)
            if not data:
                break
            chunks.append(data)
        if not chunks and (self._chan.closed or self._chan.exit_status_ready()):
            raise ChannelClosedError(f"SSH a {self.host}: el equipo cerró la sesión")
        return b"".join(chunks).decode(self.encoding, errors="replace")


# --------------------------------------------------------------------------- #
# Telnet sin telnetlib (eliminado en Python 3.13)
# --------------------------------------------------------------------------- #
IAC, DONT, DO, WONT, WILL, SB, SE = 255, 254, 253, 252, 251, 250, 240
OPT_ECHO, OPT_SGA = 1, 3


class TelnetChannel(Channel):
    """Telnet mínimo sobre ``socket``: ideal para consolas vía terminal server.

    Negocia sólo lo imprescindible (el servidor hace ECHO y se suprime GA) y
    rechaza el resto de opciones. ``telnetlib`` ya no existe en Python 3.13,
    por eso se implementa aquí.
    """

    eol = "\r"

    def __init__(self, host: str, port: int | None = None, *, timeout: float = 30,
                 encoding: str = "utf-8") -> None:
        self.host = host
        self.port = port or 23
        self.timeout = timeout
        self.encoding = encoding
        self._sock: socket.socket | None = None
        self._pending = b""  # secuencia IAC incompleta entre lecturas
        self._answered: set[tuple[int, int]] = set()

    def open(self) -> None:
        try:
            sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        except OSError as exc:
            raise DeviceConnectionError(f"Telnet a {self.host}:{self.port} falló: {exc}") from exc
        sock.setblocking(False)
        self._sock = sock
        self._pending = b""
        self._answered.clear()

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            finally:
                self._sock = None

    @property
    def is_open(self) -> bool:
        return self._sock is not None

    def write(self, data: str) -> None:
        if self._sock is None:
            raise ChannelClosedError(f"Telnet a {self.host}: canal cerrado")
        raw = data.encode(self.encoding).replace(bytes([IAC]), bytes([IAC, IAC]))
        self._send_raw(raw)

    def _send_raw(self, raw: bytes) -> None:
        assert self._sock is not None
        self._sock.setblocking(True)
        try:
            self._sock.sendall(raw)
        except OSError as exc:
            self.close()
            raise ChannelClosedError(f"Telnet a {self.host}: {exc}") from exc
        finally:
            if self._sock is not None:
                self._sock.setblocking(False)

    def read(self) -> str:
        if self._sock is None:
            raise ChannelClosedError(f"Telnet a {self.host}: canal cerrado")
        chunks: list[bytes] = []
        while True:
            try:
                data = self._sock.recv(65535)
            except (BlockingIOError, InterruptedError):
                break
            except OSError as exc:
                self.close()
                raise ChannelClosedError(f"Telnet a {self.host}: {exc}") from exc
            if not data:
                if chunks:
                    break
                self.close()
                raise ChannelClosedError(f"Telnet a {self.host}: el equipo cerró la sesión")
            chunks.append(data)
        if not chunks:
            return ""
        return self._process(b"".join(chunks)).decode(self.encoding, errors="replace")

    def _negotiate(self, cmd: int, opt: int) -> None:
        if cmd == DO:
            reply = WILL if opt == OPT_SGA else WONT
        elif cmd == WILL:
            reply = DO if opt in (OPT_ECHO, OPT_SGA) else DONT
        else:  # DONT / WONT: sólo se confirma una vez
            reply = WONT if cmd == DONT else DONT
        if (reply, opt) in self._answered:
            return
        self._answered.add((reply, opt))
        self._send_raw(bytes([IAC, reply, opt]))

    def _process(self, data: bytes) -> bytes:
        """Quita y responde las secuencias IAC; devuelve sólo el texto."""
        data = self._pending + data
        self._pending = b""
        out = bytearray()
        i, n = 0, len(data)
        while i < n:
            b = data[i]
            if b != IAC:
                out.append(b)
                i += 1
                continue
            if i + 1 >= n:
                self._pending = data[i:]
                break
            cmd = data[i + 1]
            if cmd == IAC:
                out.append(IAC)
                i += 2
            elif cmd in (DO, DONT, WILL, WONT):
                if i + 2 >= n:
                    self._pending = data[i:]
                    break
                self._negotiate(cmd, data[i + 2])
                i += 3
            elif cmd == SB:
                end = data.find(bytes([IAC, SE]), i + 2)
                if end < 0:
                    self._pending = data[i:]
                    break
                i = end + 2
            else:  # NOP, GA, etc.
                i += 2
        return bytes(out)


# --------------------------------------------------------------------------- #
# Adaptador sobre una conexión Netmiko ya autenticada
# --------------------------------------------------------------------------- #
class NetmikoChannel(Channel):
    """Usa el canal de una conexión Netmiko abierta (``write_channel``/``read_channel``).

    Permite usar diálogos, reload y cambios de estado de netfish encima de la
    autenticación y los algoritmos SSH que ya resuelve Netmiko.
    """

    def __init__(self, connection: Any) -> None:
        self.conn = connection
        self.eol = getattr(connection, "RETURN", "\n") or "\n"

    def open(self) -> None:  # la conexión ya viene abierta
        if not self.is_open:
            raise ChannelClosedError("La conexión Netmiko no está activa")

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self.conn.disconnect()

    @property
    def is_open(self) -> bool:
        try:
            return bool(self.conn.is_alive())
        except Exception:
            return False

    def write(self, data: str) -> None:
        try:
            self.conn.write_channel(data)
        except Exception as exc:
            raise ChannelClosedError(f"Netmiko: {exc}") from exc

    def read(self) -> str:
        try:
            return str(self.conn.read_channel())
        except Exception as exc:
            raise ChannelClosedError(f"Netmiko: {exc}") from exc

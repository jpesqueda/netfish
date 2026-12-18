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

Con ``simulate: true`` (o un dict con opciones) el mock se comporta como un
equipo con prompt, enable, modo config, diálogos y reload, usando
:class:`netfish.session.SimulatedDevice`; así ``dev.enable()``,
``dev.reload()`` o ``dev.execute(..., reply=...)`` se prueban sin red::

    settings:
      outputs_dir: mocks/R1
      simulate:
        hostname: R1
        enable_password: cisco      # pide contraseña al hacer enable
        boot_time: 0.2              # segundos que "tarda" el reload
        console: false              # true: sesión de consola (sobrevive al reload)

Failure simulation (0.2.0) in ``settings``: ``fail_connect``, ``fail_auth``,
``fail_timeout`` (connection stage) and ``timeout_commands: [cmd, ...]``.
0.3.2: ``command_durations: {cmd: seconds}`` simulates how long a command takes
(no real wait): it times out when the effective timeout passed by netfish is
shorter. The timeout received per command is kept in ``timeouts``.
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
from .native_backend import session_kwargs

_BAD = re.compile(r'[|<>:"/\\?*\s]+')


def command_to_filename(command: str) -> str:
    return _BAD.sub("_", " ".join(command.lower().split())).strip("_") + ".txt"


@register_backend("mock")
class MockBackend(Backend):
    timeout_kwarg = "timeout"

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.outputs: dict[str, str] = {}
        self.config_log: list[str] = []
        self.history: list[str] = []
        #: command -> timeout passed by netfish (None: backend default)
        self.timeouts: dict[str, float | None] = {}
        self._connected = False
        self.session: Any = None
        self.sim: Any = None  # SimulatedDevice cuando simulate está activo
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

    # ------------------------------------------------------------------ #
    # Simulación con estados
    # ------------------------------------------------------------------ #
    @property
    def simulate(self) -> dict[str, Any] | None:
        sim = self.settings.get("simulate")
        if not sim:
            return None
        return dict(sim) if isinstance(sim, dict) else {}

    def recorded_output(self, command: str) -> str | None:
        key = " ".join(command.lower().split())
        if key in self.outputs:
            return str(self.outputs[key])
        f = getattr(self, "_files", {}).get(command_to_filename(command))
        if f is not None:
            return str(f.read_text(encoding="utf-8-sig"))
        return None

    def _make_sim(self) -> Any:
        from ..session import SimulatedDevice

        opts = self.simulate or {}
        return SimulatedDevice(
            opts.get("hostname") or self.device_name.split("[")[0],
            enable_password=opts.get("enable_password"),
            username=opts.get("username"),
            password=opts.get("password"),
            lookup=self.recorded_output,
            boot_time=float(opts.get("boot_time", 0.2)),
            start_state=opts.get("start_state", "disable"),
        )

    def build_session(self) -> Any:
        from ..session import CliSession

        opts = self.simulate or {}
        if self.sim is None:
            self.sim = self._make_sim()
        console = bool(opts.get("console", self.settings.get("console", False)))
        creds = {k: opts[k] for k in ("username", "password", "enable_password") if opts.get(k)}
        kwargs = {"poll_interval": 0.005, "login_timeout": 10, "timeout": 10,
                  **session_kwargs(self.settings), "console": console}
        sim = self.sim
        return CliSession(lambda: sim.channel(console=console), os=self.os,
                          credentials={**creds, **self.credentials},
                          name=self.device_name, **kwargs)

    def cli_session(self) -> Any:
        return self.session

    def connect(self) -> None:
        if self.settings.get("fail_connect"):
            raise DeviceConnectionError(f"mock: fallo de conexión simulado a {self.host}")
        if self.settings.get("fail_auth"):
            raise AuthenticationError(f"mock: simulated authentication failure on {self.host}")
        if self.settings.get("fail_timeout"):
            raise ConnectionTimeoutError(f"mock: simulated connection timeout to {self.host}")
        if self.simulate is not None:
            self.session = self.build_session()
            self.session.connect()
        self._connected = True

    def disconnect(self) -> None:
        if self.session is not None:
            self.session.disconnect()
        self._connected = False

    @property
    def connected(self) -> bool:
        if self.session is not None:
            return bool(self.session.connected)
        return self._connected

    def send_command(self, command: str, **kwargs: Any) -> str:
        if not self.connected:
            raise NotConnectedError("mock: no conectado")
        self.history.append(command)
        timeout = kwargs.pop("timeout", None)
        self.timeouts[command] = timeout
        took = (self.settings.get("command_durations") or {}).get(command)
        if took is not None and timeout is not None and float(took) > float(timeout):
            raise CommandTimeoutError(command, message=f"mock: {command!r} takes {took}s, "
                                      f"timeout {timeout}s")
        if command in (self.settings.get("timeout_commands") or ()):
            raise CommandTimeoutError(command, message=f"mock: simulated timeout for {command!r}")
        if self.session is not None:
            return str(self.session.execute(command, **kwargs))
        key = " ".join(command.lower().split())
        if key in self.outputs:
            return str(self.outputs[key])
        f = getattr(self, "_files", {}).get(command_to_filename(command))
        if f is not None:
            return str(f.read_text(encoding="utf-8-sig"))
        raise CommandError(command, message=f"mock: no hay salida grabada para {command!r}")

    def send_config(self, lines: Sequence[str], **kwargs: Any) -> str:
        if not self.connected:
            raise NotConnectedError("mock: no conectado")
        self.config_log.extend(lines)
        if self.session is not None:
            return str(self.session.configure(list(lines), **kwargs))
        return "\n".join(f"(config)# {line}" for line in lines)


def prepare_ha(children: dict[str, Backend]) -> None:
    """Hace que los backends mock de cada RP compartan un :class:`SimulatedChassis`."""
    from ..session import SimulatedChassis

    first = next(iter(children.values()))
    assert isinstance(first, MockBackend)
    opts = first.simulate or {}
    chassis = SimulatedChassis(
        opts.get("hostname") or first.device_name.split("[")[0],
        enable_password=opts.get("enable_password"),
        username=opts.get("username"),
        password=opts.get("password"),
        lookup=first.recorded_output,
        boot_time=float(opts.get("boot_time", 0.2)),
        start_state=opts.get("start_state", "disable"),
    )
    chassis.lock_standby = bool(opts.get("lock_standby", False))  # type: ignore[attr-defined]
    for child, rp in zip(children.values(), chassis.rps.values(), strict=False):
        assert isinstance(child, MockBackend)
        if child.simulate is None:
            child.settings["simulate"] = opts or True
        child.sim = rp
        child._connected = True
    first.chassis = chassis  # type: ignore[attr-defined]

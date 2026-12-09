"""Sesiones CLI con estados, diálogos, reload y HA (estilo Unicon, diseño propio).

Piezas:

* :class:`Channel` y sus implementaciones (:class:`SSHChannel`,
  :class:`TelnetChannel`, :class:`NetmikoChannel`): sólo mueven bytes.
* :class:`Dialog` / :class:`Statement`: respuestas automáticas a preguntas.
* :class:`PlatformSpec`: prompts y transiciones de estado por sistema operativo.
* :class:`CliSession`: login, cambio de estado, execute/configure, reload.
* :class:`HASession`: dos RPs (activo/standby) y switchover.
* :class:`SimulatedDevice` / :class:`SimulatedChassis`: equipos falsos para tests.

Todo es Python puro y funciona nativo en Windows (sin pty/fcntl/termios).
"""

from .channel import Channel, NetmikoChannel, SSHChannel, TelnetChannel
from .dialog import Dialog, Statement, as_dialog
from .ha import HASession
from .platforms import (
    COMMAND_DIALOG,
    LOGIN_DIALOG,
    RELOAD_DIALOG,
    SWITCHOVER_DIALOG,
    PlatformSpec,
    State,
    Transition,
    get_platform,
    platforms,
    register_platform,
)
from .session import CliSession, clean_output
from .simulator import SimulatedChannel, SimulatedChassis, SimulatedDevice

#: Claves de ``connections.<via>.settings`` que configuran la sesión
#: (no se pasan a Netmiko/Scrapli).
SESSION_KEYS = frozenset({
    "console", "learn_hostname", "hostname", "timeout", "login_timeout", "reload_timeout",
    "poll_interval", "init_exec_commands", "init_config_commands", "error_patterns",
    "save_config", "settle",
})

__all__ = [
    "COMMAND_DIALOG",
    "LOGIN_DIALOG",
    "RELOAD_DIALOG",
    "SESSION_KEYS",
    "SWITCHOVER_DIALOG",
    "Channel",
    "CliSession",
    "Dialog",
    "HASession",
    "NetmikoChannel",
    "PlatformSpec",
    "SSHChannel",
    "SimulatedChannel",
    "SimulatedChassis",
    "SimulatedDevice",
    "State",
    "Statement",
    "TelnetChannel",
    "Transition",
    "as_dialog",
    "clean_output",
    "get_platform",
    "platforms",
    "register_platform",
]

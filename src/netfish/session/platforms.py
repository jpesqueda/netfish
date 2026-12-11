"""Definición por plataforma: prompts, transiciones de estado y diálogos.

Cada plataforma describe su CLI como una pequeña máquina de estados::

    disable (R1>) --enable--> enable (R1#) --configure terminal--> config (R1(config)#)

Para añadir o ajustar una plataforma basta con registrar un
:class:`PlatformSpec`::

    from netfish.session import PlatformSpec, State, Transition, register_platform

    register_platform(PlatformSpec(
        name="miOS",
        states=[State("enable", r"{host}\\$\\s*$")],
        default_state="enable",
    ))

``{host}`` en un patrón se sustituye por una regex genérica de hostname, o por
el hostname real si la sesión usa ``learn_hostname``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from ..exceptions import DeviceConnectionError, StateTransitionError
from .dialog import Dialog, Statement

if TYPE_CHECKING:
    from .session import CliSession

HOST_ANY = r"[\w.\-/:@~]+"


@dataclass
class State:
    name: str
    pattern: str

    def compile(self, host: str) -> re.Pattern[str]:
        return re.compile(self.pattern.replace("{host}", host))


@dataclass
class Transition:
    """Cómo pasar de ``src`` a ``dst``: comando a enviar y diálogo opcional."""

    src: str
    dst: str
    command: str
    dialog: Dialog | None = None
    timeout: float | None = None


# Las acciones que devuelven un ``str`` lo envían como línea.
def _enable_password(session: CliSession, match: re.Match[str]) -> str:
    secret = session.context.get("enable_password") or session.context.get("password")
    if not secret:
        raise StateTransitionError(
            f"{session.name}: el equipo pide contraseña de enable y no hay "
            "'enable_password' en las credenciales"
        )
    return str(secret)


ENABLE_DIALOG = Dialog([
    Statement(r"[Pp]assword:\s*$", action=_enable_password, max_hits=2, name="enable password"),
])


def _send_username(session: CliSession, match: re.Match[str]) -> str:
    user = session.context.get("username")
    if not user:
        raise DeviceConnectionError(f"{session.name}: el equipo pide usuario y no hay 'username'")
    return str(user)


def _send_password(session: CliSession, match: re.Match[str]) -> str:
    pwd = session.context.get("password")
    if session._login_password_sent >= 2 or not pwd:
        raise DeviceConnectionError(f"{session.name}: autenticación rechazada o sin contraseña")
    session._login_password_sent += 1
    return str(pwd)


def _press_return(session: CliSession, match: re.Match[str]) -> str:
    return ""


def _save_answer(session: CliSession, match: re.Match[str]) -> str:
    return "yes" if session.context.get("save_config") else "no"


#: Diálogo de login genérico (consola, telnet o SSH con login en banda).
LOGIN_DIALOG = Dialog([
    Statement(r"(?:[Uu]sername|[Ll]ogin|[Uu]ser [Nn]ame)\s*:\s*$", action=_send_username,
              max_hits=3, name="username"),
    Statement(r"[Pp]assword\s*:\s*$", action=_send_password, max_hits=3, name="password"),
    Statement(r"Press RETURN to get started", action=_press_return, max_hits=5),
    Statement(r"initial configuration dialog\?\s*\[yes/no\]", action="no"),
    Statement(r"terminate autoinstall\?\s*\[yes\]", action="yes"),
    Statement(r"% (?:Login invalid|Authentication failed|Access denied)", action=None,
              max_hits=3, name="login invalid"),
])

#: Respuestas comunes mientras se ejecuta cualquier comando.
COMMAND_DIALOG = Dialog([
    Statement(r"-+\s*[Mm]ore\s*-+|<--- More --->|--More--", action=" ", eol=False,
              max_hits=None, name="more", keep_match=False),
])

#: Preguntas típicas del reload en IOS/IOS-XE/NX-OS/EOS.
RELOAD_DIALOG = Dialog([
    Statement(r"System configuration has been modified\. Save\?\s*\[yes/no\]:?\s*$",
              action=_save_answer,
              name="save config"),
    Statement(r"Proceed with reload\?\s*\[confirm\]", action="", name="confirm reload"),
    Statement(r"This command will reboot the system\.\s*\(y/n\)\?", action="y",
              name="nxos reload"),
    Statement(r"Proceed\s*\[confirm\]|Proceed with reload\? \[y/n\]", action="y",
              name="proceed"),
    Statement(r"Reload node .*\[confirm\]", action="", name="iosxr reload"),
])

SWITCHOVER_DIALOG = Dialog([
    Statement(r"System configuration has been modified\. Save\?\s*\[yes/no\]:?\s*$",
              action=_save_answer,
              name="save config"),
    Statement(r"Proceed with switchover to standby RP\?\s*\[confirm\]", action="",
              name="confirm switchover"),
    Statement(r"Do you want to continue with system switchover\s*\(y/n\)\?", action="y"),
])

CISCO_ERRORS = [
    r"^% ?Invalid input",
    r"^% ?Incomplete command",
    r"^% ?Ambiguous command",
    r"^% ?Unknown command",
    r"^% ?Invalid command",
    r"^ERROR: % ",
]


@dataclass
class PlatformSpec:
    name: str
    states: list[State]
    transitions: list[Transition] = field(default_factory=list)
    #: Estado donde se ejecutan los comandos de operación.
    default_state: str = "enable"
    config_state: str | None = "config"
    init_exec_commands: list[str] = field(default_factory=list)
    init_config_commands: list[str] = field(default_factory=list)
    error_patterns: list[str] = field(default_factory=list)
    reload_command: str = "reload"
    reload_dialog: Dialog = field(default_factory=lambda: RELOAD_DIALOG)
    switchover_command: str | None = None
    switchover_dialog: Dialog = field(default_factory=lambda: SWITCHOVER_DIALOG)
    #: Si el prompt coincide con esto, el RP es el standby (p.ej. ``R1-stby#``).
    standby_prompt: str | None = None
    #: Texto que muestra la consola de un standby bloqueado.
    standby_locked: str | None = None
    #: Comando + regex (grupo ``role``) para preguntar el rol al equipo.
    role_command: str | None = None
    role_pattern: str | None = None
    #: La configuración requiere ``commit`` antes de salir (IOS-XR, Junos).
    commit_command: str | None = None

    def state(self, name: str) -> State:
        for st in self.states:
            if st.name == name:
                return st
        raise KeyError(f"La plataforma {self.name} no tiene el estado {name!r}")

    def path(self, src: str, dst: str) -> list[Transition]:
        """Camino más corto (BFS) de ``src`` a ``dst``."""
        if src == dst:
            return []
        frontier: list[tuple[str, list[Transition]]] = [(src, [])]
        seen = {src}
        while frontier:
            node, route = frontier.pop(0)
            for t in self.transitions:
                if t.src == node and t.dst not in seen:
                    if t.dst == dst:
                        return [*route, t]
                    seen.add(t.dst)
                    frontier.append((t.dst, [*route, t]))
        raise LookupError(f"{self.name}: no hay camino de {src!r} a {dst!r}")


def _ios_like(name: str, *, with_disable: bool = True, init: list[str] | None = None,
              **kw: Any) -> PlatformSpec:
    states = [
        State("rommon", r"(?:rommon\s*\d*\s*>|switch:)\s*$"),
        State("config", r"{host}\((?:config|cfg)[^)]*\)#\s*$"),
        State("enable", r"{host}#\s*$"),
    ]
    transitions = [
        Transition("enable", "config", "configure terminal"),
        Transition("config", "enable", "end"),
    ]
    if with_disable:
        states.append(State("disable", r"{host}>\s*$"))
        transitions += [
            Transition("disable", "enable", "enable", dialog=ENABLE_DIALOG),
            Transition("enable", "disable", "disable"),
        ]
    return PlatformSpec(
        name=name,
        states=states,
        transitions=transitions,
        init_exec_commands=init if init is not None else ["terminal length 0", "terminal width 0"],
        error_patterns=list(CISCO_ERRORS),
        **kw,
    )


_PLATFORMS: dict[str, PlatformSpec] = {}


def register_platform(spec: PlatformSpec, *aliases: str) -> PlatformSpec:
    for key in (spec.name, *aliases):
        _PLATFORMS[key.lower()] = spec
    return spec


def get_platform(os_name: str) -> PlatformSpec:
    """Plataforma para un ``os`` del testbed; ``generic`` si no hay una específica."""
    return _PLATFORMS.get((os_name or "").lower(), _PLATFORMS["generic"])


def platforms() -> list[str]:
    return sorted(_PLATFORMS)


register_platform(
    _ios_like(
        "iosxe",
        switchover_command="redundancy force-switchover",
        standby_prompt=r"-stby[#>]\s*$",
        standby_locked=r"Standby console disabled",
        role_command="show redundancy states",
        role_pattern=r"my state\s*=\s*\d+\s*-\s*(?P<role>ACTIVE|STANDBY)",
    ),
    "ios",
)
register_platform(
    _ios_like(
        "nxos",
        with_disable=False,
        init=["terminal length 0", "terminal width 511"],
        switchover_command="system switchover",
        standby_prompt=r"\(standby\)#\s*$",
        role_command="show system redundancy status",
        role_pattern=(r"This supervisor \(sup-\d\)\s*-+\s*"
                      r"Redundancy state:\s*(?P<role>Active|Standby)"),
    )
)
register_platform(_ios_like("eos", init=["terminal length 0", "terminal width 32767"]))
register_platform(
    _ios_like("asa", init=["terminal pager 0"], reload_command="reload noconfirm")
)
register_platform(
    PlatformSpec(
        name="iosxr",
        states=[
            State("config", r"{host}\(config[^)]*\)#\s*$"),
            State("enable", r"{host}#\s*$"),
        ],
        transitions=[
            Transition("enable", "config", "configure terminal"),
            Transition("config", "enable", "end", dialog=Dialog([
                Statement(r"Uncommitted changes found, commit them.*\[cancel\]:?\s*$",
                          action="no", name="discard uncommitted"),
            ])),
        ],
        init_exec_commands=["terminal length 0", "terminal width 0"],
        error_patterns=[*CISCO_ERRORS, r"^% Failed to commit"],
        commit_command="commit",
        switchover_command="redundancy switchover",
        standby_prompt=r"\(standby\)#\s*$",
    )
)
register_platform(
    PlatformSpec(
        name="junos",
        states=[
            State("config", r"(?:\[edit[^\]]*\]\s*)?{host}#\s*$"),
            State("enable", r"{host}>\s*$"),
            State("shell", r"%\s*$"),
        ],
        transitions=[
            Transition("enable", "config", "configure"),
            Transition("config", "enable", "exit configuration-mode", dialog=Dialog([
                Statement(r"Exit with uncommitted changes\? \[yes,no\]", action="yes"),
            ])),
            Transition("shell", "enable", "cli"),
        ],
        init_exec_commands=["set cli screen-length 0", "set cli screen-width 0"],
        error_patterns=[r"^\s*unknown command\.", r"^\s*syntax error", r"^error:"],
        reload_command="request system reboot",
        reload_dialog=Dialog([Statement(r"Reboot the system \? \[yes,no\]", action="yes")]),
        commit_command="commit",
    )
)
register_platform(
    PlatformSpec(
        name="linux",
        states=[State("shell", r"[$#]\s*$")],
        default_state="shell",
        config_state=None,
        reload_command="sudo reboot",
        reload_dialog=Dialog([Statement(r"\[sudo\] password for .*:\s*$", action="{password}")]),
    )
)
register_platform(
    PlatformSpec(
        name="generic",
        states=[
            State("config", r"{host}\(config[^)]*\)#\s*$"),
            State("enable", r"{host}#\s*$"),
            State("disable", r"{host}>\s*$"),
            State("shell", r"\$\s*$"),
        ],
        transitions=[
            Transition("disable", "enable", "enable", dialog=ENABLE_DIALOG),
            Transition("enable", "config", "configure terminal"),
            Transition("config", "enable", "end"),
        ],
    )
)

"""CliSession: máquina de estados sobre un canal interactivo.

Responsabilidades:

* Login en banda (usuario/contraseña, "Press RETURN", setup inicial).
* Detectar en qué estado está el equipo por su prompt (``disable``,
  ``enable``, ``config``, ``rommon``...) y moverse entre estados.
* Ejecutar comandos respondiendo diálogos, con timeout y detección de errores.
* Reload con espera del arranque y reconexión automática.

Todo se hace con *polling* sobre :meth:`Channel.read`, sin ``select``/``pty``,
para que funcione igual en Windows.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from ..exceptions import (
    ChannelClosedError,
    CommandError,
    DeviceConnectionError,
    SessionTimeoutError,
    StateTransitionError,
)
from .channel import Channel
from .dialog import Dialog, Statement, as_dialog
from .platforms import COMMAND_DIALOG, HOST_ANY, LOGIN_DIALOG, PlatformSpec, get_platform

log = logging.getLogger(__name__)

_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b[()][AB012]|\x1b[=>]")
_SECRET_CTX = ("password", "enable_password", "secret")


def clean_output(text: str) -> str:
    """Quita secuencias ANSI, backspaces y normaliza fines de línea."""
    text = _ANSI.sub("", text)
    while "\x08" in text:
        new = re.sub("[^\x08\n]\x08", "", text)
        if new == text:
            text = text.replace("\x08", "")
            break
        text = new
    return text.replace("\r\n", "\n").replace("\n\r", "\n").replace("\r", "")


@dataclass
class MatchResult:
    """Resultado de esperar: salida acumulada y qué terminó la espera."""

    output: str
    state: str | None = None
    statement: Statement | None = None
    match: re.Match[str] | None = None


#: Fábrica de canales: se llama de nuevo para reconectar.
ChannelFactory = Callable[[], Channel]


class CliSession:
    """Sesión CLI con estados y diálogos.

    ::

        sess = CliSession(lambda: TelnetChannel("ts1", 2003), os="iosxe",
                          credentials={"username": "admin", "password": "...",
                                       "enable_password": "..."},
                          console=True)
        sess.connect()
        sess.execute("show version")
        sess.configure(["interface Lo0", "description demo"])
        sess.reload()
    """

    def __init__(
        self,
        channel_factory: ChannelFactory,
        *,
        os: str = "generic",
        platform: PlatformSpec | None = None,
        credentials: dict[str, Any] | None = None,
        name: str = "device",
        console: bool = False,
        logged_in: bool = False,
        learn_hostname: bool = False,
        hostname: str | None = None,
        timeout: float = 60,
        login_timeout: float = 60,
        reload_timeout: float = 900,
        poll_interval: float = 0.05,
        init_exec_commands: Sequence[str] | None = None,
        init_config_commands: Sequence[str] | None = None,
        error_patterns: Sequence[str] | None = None,
        connect_retries: int = 0,
        connect_retry_wait: float = 5,
        save_config: bool = False,
        settle: float = 0.0,
    ) -> None:
        self.channel_factory = channel_factory
        self.platform = platform or get_platform(os)
        self.name = name
        self.console = console
        self.logged_in = logged_in
        self.learn_hostname = learn_hostname
        self.hostname = hostname
        self.timeout = timeout
        self.login_timeout = login_timeout
        self.reload_timeout = reload_timeout
        self.poll_interval = poll_interval
        self.settle = settle
        self.init_exec_commands = list(
            self.platform.init_exec_commands if init_exec_commands is None else init_exec_commands
        )
        self.init_config_commands = list(
            self.platform.init_config_commands if init_config_commands is None
            else init_config_commands
        )
        self.error_patterns = [
            re.compile(p, re.MULTILINE)
            for p in (self.platform.error_patterns if error_patterns is None else error_patterns)
        ]
        self.connect_retries = connect_retries
        self.connect_retry_wait = connect_retry_wait
        self.context: dict[str, Any] = {**(credentials or {}), "save_config": save_config}
        if hostname:
            self.context["hostname"] = hostname
        self.channel: Channel | None = None
        self.state: str | None = None
        self.last_prompt: str = ""
        self.log: list[str] = []  # transcript (sin secretos enviados)
        self._login_password_sent = 0
        self._compile_states()

    # ------------------------------------------------------------------ #
    # Patrones
    # ------------------------------------------------------------------ #
    def _host_regex(self) -> str:
        if self.learn_hostname and self.hostname:
            return re.escape(self.hostname) + r"(?:-stby|\(standby\))?"
        return HOST_ANY

    def _compile_states(self) -> None:
        host = self._host_regex()
        self._states = [(s.name, s.compile(host)) for s in self.platform.states]

    def _learn(self, prompt_line: str) -> None:
        if not self.learn_hostname or self.hostname:
            return
        m = re.match(r"\s*(?:\[edit[^\]]*\]\s*)?(?:[\w.\-]+@)?(?P<h>[\w.\-/:]+?)"
                     r"(?:-stby|\(standby\))?(?:\([^)]*\))?[#>$%]\s*$", prompt_line)
        if m:
            self.hostname = m.group("h")
            self.context["hostname"] = self.hostname
            self._compile_states()
            log.debug("%s: hostname aprendido %r", self.name, self.hostname)

    def match_state(self, text: str) -> tuple[str, str] | None:
        """Si el final de ``text`` es un prompt conocido, devuelve (estado, línea)."""
        tail = text.rstrip("\x00")
        last = tail.split("\n")[-1].lstrip("\r")
        for name, rx in self._states:
            if rx.search(last):
                return name, last
        return None

    # ------------------------------------------------------------------ #
    # Conexión
    # ------------------------------------------------------------------ #
    @property
    def connected(self) -> bool:
        return self.channel is not None and self.channel.is_open

    def connect(self) -> CliSession:
        attempts = self.connect_retries + 1
        last: Exception | None = None
        for i in range(1, attempts + 1):
            try:
                self._open_and_login(self.login_timeout)
                return self
            except DeviceConnectionError as exc:
                last = exc
                self._close_channel()
                if i < attempts:
                    log.warning("%s: intento %d/%d falló (%s); reintento en %ss",
                                self.name, i, attempts, exc, self.connect_retry_wait)
                    time.sleep(self.connect_retry_wait)
        assert last is not None
        raise last

    def _open_and_login(self, timeout: float) -> None:
        self.channel = self.channel_factory()
        self.channel.open()
        self._login_password_sent = 0
        self.state = None
        self.login(timeout=timeout)
        self.initialize()

    def login(self, timeout: float | None = None) -> str:
        """Atiende el login en banda hasta ver un prompt conocido."""
        assert self.channel is not None
        if self.console or self.logged_in:
            self.channel.sendline("")
        res = self.expect(dialog=LOGIN_DIALOG, timeout=timeout or self.login_timeout,
                          wake=self.poll_interval * 40)
        self._after_prompt(res)
        if self.state == "rommon":
            log.warning("%s: el equipo está en ROMMON", self.name)
        return res.output

    def initialize(self) -> None:
        """Comandos iniciales (``terminal length 0``...) en el estado por defecto."""
        if self.state == "rommon":
            return
        if self.init_exec_commands:
            self.goto(self.platform.default_state)
            for cmd in self.init_exec_commands:
                self.execute(cmd, error_patterns=[])
        if self.init_config_commands and self.platform.config_state:
            self.configure(self.init_config_commands)

    def disconnect(self) -> None:
        self._close_channel()
        self.state = None

    def _close_channel(self) -> None:
        if self.channel is not None:
            try:
                self.channel.close()
            finally:
                self.channel = None

    def reconnect(self, timeout: float | None = None) -> CliSession:
        self.disconnect()
        self._open_and_login(timeout or self.login_timeout)
        return self

    # ------------------------------------------------------------------ #
    # Núcleo: esperar prompts respondiendo diálogos
    # ------------------------------------------------------------------ #
    def _send_action(self, st: Statement, m: re.Match[str]) -> None:
        assert self.channel is not None
        act = st.action
        if act is None:
            return
        if callable(act):
            result = act(self, m)
            if isinstance(result, str):
                self.channel.sendline(result)
            return
        text = act.format(**{k: ("" if v is None else v) for k, v in self.context.items()})
        secret = any("{" + k + "}" in act for k in _SECRET_CTX)
        log.debug("%s: diálogo %r -> %s", self.name, st.name, "***" if secret else repr(text))
        if st.eol:
            self.channel.sendline(text)
        else:
            self.channel.write(text)

    def expect(
        self,
        *,
        dialog: Dialog | None = None,
        states: Sequence[str] | None = None,
        timeout: float | None = None,
        until: Sequence[str | re.Pattern[str]] = (),
        wake: float | None = None,
    ) -> MatchResult:
        """Lee hasta ver un prompt (de ``states`` o cualquiera) respondiendo ``dialog``.

        ``until``: patrones extra que también terminan la espera.
        ``wake``: si no llega nada en ese tiempo se envía un Enter (consolas).
        """
        assert self.channel is not None
        timeout = self.timeout if timeout is None else timeout
        deadline = time.monotonic() + timeout
        last_rx = time.monotonic()
        consumed, pending = "", ""
        hits: dict[int, int] = {}
        stops = [re.compile(p) if isinstance(p, str) else p for p in until]
        statements = list(dialog or [])
        while True:
            data = self.channel.read()
            if data:
                last_rx = time.monotonic()
                self.log.append(data)
                pending += clean_output(data)
            handled = False
            for idx, st in enumerate(statements):
                m = st.regex.search(pending)
                if not m:
                    continue
                hits[idx] = hits.get(idx, 0) + 1
                if st.max_hits is not None and hits[idx] > st.max_hits:
                    raise DeviceConnectionError(
                        f"{self.name}: el diálogo {st.name!r} se repitió más de "
                        f"{st.max_hits} veces; revisa credenciales o respuestas"
                    )
                consumed += pending[: m.end() if st.keep_match else m.start()]
                pending = pending[m.end():]
                self._send_action(st, m)
                if not st.loop_continue:
                    return MatchResult(consumed + pending, None, st, m)
                if st.reset_timer:
                    deadline = time.monotonic() + timeout
                handled = True
                break
            if handled:
                continue
            for rx in stops:
                m = rx.search(pending)
                if m:
                    return MatchResult(consumed + pending, None, None, m)
            hit = self.match_state(pending)
            if hit and (states is None or hit[0] in states):
                if self.settle:
                    time.sleep(self.settle)
                    extra = self.channel.read()
                    if extra:
                        self.log.append(extra)
                        pending += clean_output(extra)
                        continue
                self.last_prompt = hit[1]
                return MatchResult(consumed + pending, hit[0])
            now = time.monotonic()
            if now > deadline:
                raise SessionTimeoutError(
                    f"{self.name}: timeout ({timeout}s) esperando prompt"
                    + (f" {list(states)}" if states else ""),
                    consumed + pending,
                )
            if wake and now - last_rx > wake:
                self.channel.sendline("")
                last_rx = now
            if not data:
                time.sleep(self.poll_interval)

    def drain(self, quiet: float | None = None) -> str:
        """Descarta lo que quede en el canal (prompts repetidos, ecos tardíos)."""
        assert self.channel is not None
        quiet = self.poll_interval if quiet is None else quiet
        junk = ""
        while True:
            data = self.channel.read()
            if not data:
                time.sleep(quiet)
                data = self.channel.read()
                if not data:
                    return junk
            junk += data

    def _after_prompt(self, res: MatchResult) -> None:
        if res.state:
            self.state = res.state
            self._learn(self.last_prompt)

    # ------------------------------------------------------------------ #
    # Estados
    # ------------------------------------------------------------------ #
    def _require(self) -> Channel:
        if self.channel is None or not self.channel.is_open:
            raise DeviceConnectionError(f"{self.name}: sesión no conectada")
        return self.channel

    def detect_state(self, timeout: float | None = None) -> str:
        """Envía un Enter y lee el prompt para saber en qué estado está."""
        chan = self._require()
        chan.sendline("")
        res = self.expect(dialog=LOGIN_DIALOG + COMMAND_DIALOG, timeout=timeout or self.timeout)
        self._after_prompt(res)
        assert self.state is not None
        return self.state

    def goto(self, state: str, timeout: float | None = None) -> None:
        """Lleva la sesión al estado ``state`` siguiendo las transiciones."""
        self._require()
        if self.state is None:
            self.detect_state()
        if self.state == state:
            return
        try:
            route = self.platform.path(self.state or "", state)
        except LookupError as exc:
            raise StateTransitionError(f"{self.name}: {exc}") from exc
        for t in route:
            assert self.channel is not None
            self.channel.sendline(t.command)
            dialog = (t.dialog or Dialog()) + COMMAND_DIALOG
            res = self.expect(dialog=dialog, timeout=t.timeout or timeout or self.timeout)
            self._after_prompt(res)
            if self.state != t.dst:
                raise StateTransitionError(
                    f"{self.name}: se esperaba el estado {t.dst!r} tras {t.command!r} "
                    f"y se llegó a {self.state!r}.\n{res.output.strip()[-300:]}"
                )
        log.debug("%s: estado -> %s", self.name, state)

    def enable(self) -> None:
        self.goto(self.platform.default_state)

    def disable(self) -> None:
        self.goto("disable")

    # ------------------------------------------------------------------ #
    # Comandos
    # ------------------------------------------------------------------ #
    def _strip(self, command: str, output: str) -> str:
        lines = output.split("\n")
        cmd = command.strip()
        if lines and ((cmd and cmd in lines[0]) or (not cmd and not lines[0].strip())):
            lines = lines[1:]
        if lines and self.match_state(lines[-1]):
            lines = lines[:-1]
        return "\n".join(lines).strip("\n")

    def _check_errors(self, command: str, output: str,
                      patterns: Sequence[str] | None) -> None:
        rxs = self.error_patterns if patterns is None else [
            re.compile(p, re.MULTILINE) for p in patterns
        ]
        for rx in rxs:
            if rx.search(output):
                raise CommandError(command, output, rx.pattern)

    def execute(
        self,
        command: str,
        *,
        reply: Dialog | dict[str, str] | None = None,
        timeout: float | None = None,
        state: str | None = None,
        error_patterns: Sequence[str] | None = None,
        until: Sequence[str] = (),
    ) -> str:
        """Ejecuta ``command`` y devuelve su salida (sin eco ni prompt).

        * ``reply``: diálogo (o ``{patrón: respuesta}``) para preguntas del equipo.
        * ``state``: estado donde ejecutar (por defecto se queda donde está,
          salvo que esté en ``disable``/desconocido -> estado por defecto).
        * ``error_patterns``: regex que indican error (``[]`` desactiva).
        * ``until``: patrones extra que dan por terminado el comando.
        """
        chan = self._require()
        if state:
            self.goto(state)
        elif self.state is None:
            self.detect_state()
        dialog = (as_dialog(reply) or Dialog()) + COMMAND_DIALOG
        self.drain(0)
        chan.sendline(command)
        res = self.expect(dialog=dialog, timeout=timeout, until=until)
        self._after_prompt(res)
        out = self._strip(command, res.output)
        self._check_errors(command, out, error_patterns)
        return out

    def configure(
        self,
        lines: Sequence[str] | str,
        *,
        reply: Dialog | dict[str, str] | None = None,
        timeout: float | None = None,
        commit: bool | None = None,
        error_patterns: Sequence[str] | None = None,
    ) -> str:
        """Entra en modo configuración, aplica las líneas y vuelve.

        En IOS-XR/Junos hace ``commit`` antes de salir (``commit=False`` lo evita).
        """
        if isinstance(lines, str):
            lines = [ln for ln in lines.splitlines() if ln.strip()]
        cfg_state = self.platform.config_state
        if not cfg_state:
            raise StateTransitionError(f"{self.name}: la plataforma {self.platform.name} "
                                       "no tiene modo configuración")
        self.goto(cfg_state)
        outputs: list[str] = []
        try:
            for line in lines:
                outputs.append(self.execute(line, reply=reply, timeout=timeout,
                                            error_patterns=error_patterns))
            do_commit = commit if commit is not None else bool(self.platform.commit_command)
            if do_commit and self.platform.commit_command:
                outputs.append(self.execute(self.platform.commit_command, timeout=timeout))
        finally:
            if self.connected and self.state not in (None, self.platform.default_state):
                self.goto(self.platform.default_state)
        return "\n".join(o for o in outputs if o)

    # ------------------------------------------------------------------ #
    # Reload
    # ------------------------------------------------------------------ #
    def reload(
        self,
        command: str | None = None,
        *,
        reply: Dialog | dict[str, str] | None = None,
        timeout: float | None = None,
        reconnect: bool = True,
        reconnect_interval: float = 15,
        save_config: bool | None = None,
        initial_wait: float = 0,
    ) -> str:
        """Reinicia el equipo y espera a que vuelva.

        * Por consola (``console=True``) se queda leyendo el arranque hasta el
          prompt, atendiendo "Press RETURN", login, etc.
        * Por SSH/Telnet directo la sesión se cae: se reintenta conectar cada
          ``reconnect_interval`` segundos hasta ``timeout``.

        Devuelve la salida capturada (log de arranque en consola).
        """
        chan = self._require()
        timeout = timeout or self.reload_timeout
        deadline = time.monotonic() + timeout
        if save_config is not None:
            self.context["save_config"] = save_config
        self.goto(self.platform.default_state)
        dialog = (as_dialog(reply) or Dialog()) + self.platform.reload_dialog
        chan.sendline(command or self.platform.reload_command)
        log.info("%s: reload enviado", self.name)
        output = ""
        try:
            # Responde las preguntas hasta que el equipo deje de contestar con prompt.
            res = self.expect(
                dialog=dialog,
                timeout=min(120, timeout),
                until=[r"(?i)reload requested|restarting system|rebooting|system is going down|"
                       r"Reload Reason|Initializing Hardware|booting"],
            )
            output += res.output
            if res.state is not None:
                # Volvió un prompt sin reiniciar: el reload fue cancelado o falló.
                self._after_prompt(res)
                raise CommandError(command or self.platform.reload_command, res.output)
        except ChannelClosedError:
            pass  # típico por SSH: la sesión se cierra al reiniciar
        except SessionTimeoutError as exc:
            output += exc.buffer
            log.warning("%s: no se vio el inicio del reload; se asume en curso", self.name)
        self.state = None
        if not reconnect:
            self.disconnect()
            return output
        if initial_wait:
            time.sleep(initial_wait)
        if self.console and self.connected:
            remaining = max(1.0, deadline - time.monotonic())
            res = self.expect(dialog=LOGIN_DIALOG + dialog, timeout=remaining,
                              wake=None)
            output += res.output
            self._after_prompt(res)
            self.initialize()
            return output
        return output + self._wait_and_reconnect(deadline, reconnect_interval)

    def _wait_and_reconnect(self, deadline: float, interval: float) -> str:
        self._close_channel()
        last: Exception | None = None
        while time.monotonic() < deadline:
            try:
                self._open_and_login(min(self.login_timeout, max(1.0, deadline - time.monotonic())))
                log.info("%s: reconectado tras el reload", self.name)
                return ""
            except DeviceConnectionError as exc:
                last = exc
                self._close_channel()
                time.sleep(min(interval, max(0.0, deadline - time.monotonic())))
        raise SessionTimeoutError(f"{self.name}: el equipo no volvió tras el reload ({last})")

    def __repr__(self) -> str:
        return f"<CliSession {self.name} os={self.platform.name} state={self.state}>"

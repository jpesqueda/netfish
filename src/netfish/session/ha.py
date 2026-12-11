"""Conexiones HA: dos RPs (activo/standby) de un mismo equipo.

El testbed define dos sub-conexiones ``a`` y ``b`` (normalmente dos consolas
en un terminal server). :class:`HASession` conecta a ambas, detecta cuál es
el activo (por el prompt ``-stby`` o preguntando al equipo) y envía los
comandos siempre al activo. ``switchover()`` fuerza el cambio y espera a que
el standby tome el control.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Sequence
from typing import Any

from ..exceptions import (
    ChannelClosedError,
    DeviceConnectionError,
    SessionTimeoutError,
    StateTransitionError,
)
from .dialog import Dialog, as_dialog
from .platforms import LOGIN_DIALOG
from .session import CliSession

log = logging.getLogger(__name__)


class HASession:
    """Agrupa las sesiones de cada RP y expone la API de :class:`CliSession`."""

    def __init__(self, sessions: dict[str, CliSession], *, name: str = "device",
                 require_both: bool = False) -> None:
        if not sessions:
            raise ValueError("HASession necesita al menos una sesión")
        self.sessions = sessions
        self.name = name
        self.require_both = require_both
        self.roles: dict[str, str] = {}

    # ------------------------------------------------------------------ #
    @property
    def connected(self) -> bool:
        return any(s.connected for s in self.sessions.values())

    def connect(self) -> HASession:
        errors: dict[str, Exception] = {}
        for key, sess in self.sessions.items():
            try:
                sess.connect()
            except DeviceConnectionError as exc:
                errors[key] = exc
                log.warning("%s: no se pudo conectar al RP %s: %s", self.name, key, exc)
        if len(errors) == len(self.sessions) or (errors and self.require_both):
            for sess in self.sessions.values():
                sess.disconnect()
            detail = "; ".join(f"{k}: {e}" for k, e in errors.items())
            raise DeviceConnectionError(f"{self.name}: fallo de conexión HA ({detail})")
        self.detect_roles()
        return self

    def disconnect(self) -> None:
        for sess in self.sessions.values():
            sess.disconnect()

    def _role_of(self, sess: CliSession) -> str:
        p = sess.platform
        if p.standby_prompt and re.search(p.standby_prompt, sess.last_prompt):
            return "standby"
        if p.role_command and p.role_pattern:
            try:
                out = sess.execute(p.role_command, error_patterns=[])
            except (DeviceConnectionError, SessionTimeoutError):
                return "unknown"
            m = re.search(p.role_pattern, out, re.IGNORECASE)
            if m:
                return m.group("role").lower()
        return "unknown"

    def detect_roles(self) -> dict[str, str]:
        roles: dict[str, str] = {}
        for key, sess in self.sessions.items():
            if not sess.connected:
                roles[key] = "down"
                continue
            if sess.state is None:
                sess.detect_state()
            roles[key] = self._role_of(sess)
        if "active" not in roles.values():
            # Sin pista clara: el primer RP conectado que no sea standby es el activo.
            for key, role in roles.items():
                if role == "unknown":
                    roles[key] = "active"
                    break
        self.roles = roles
        log.info("%s: roles HA %s", self.name, roles)
        return roles

    def _by_role(self, role: str) -> CliSession:
        for key, r in self.roles.items():
            if r == role:
                return self.sessions[key]
        raise StateTransitionError(f"{self.name}: no hay RP {role} ({self.roles})")

    @property
    def active(self) -> CliSession:
        return self._by_role("active")

    @property
    def standby(self) -> CliSession:
        return self._by_role("standby")

    # Delegación al activo --------------------------------------------- #
    @property
    def state(self) -> str | None:
        return self.active.state

    @property
    def platform(self) -> Any:
        return self.active.platform

    def execute(self, command: str, **kwargs: Any) -> str:
        return self.active.execute(command, **kwargs)

    def configure(self, lines: Sequence[str] | str, **kwargs: Any) -> str:
        return self.active.configure(lines, **kwargs)

    def goto(self, state: str, timeout: float | None = None) -> None:
        self.active.goto(state, timeout)

    def enable(self) -> None:
        self.active.enable()

    def disable(self) -> None:
        self.active.disable()

    def reload(self, command: str | None = None, **kwargs: Any) -> str:
        out = self.active.reload(command, **kwargs)
        for sess in self.sessions.values():
            if not sess.connected:
                try:
                    sess.connect()
                except DeviceConnectionError as exc:
                    log.warning("%s: RP sin reconectar tras reload: %s", self.name, exc)
        self.detect_roles()
        return out

    # ------------------------------------------------------------------ #
    def switchover(
        self,
        *,
        reply: Dialog | dict[str, str] | None = None,
        timeout: float = 900,
        wait_standby: bool = True,
        poll: float = 5,
    ) -> dict[str, str]:
        """Fuerza el switchover y espera a que el standby pase a activo.

        Con ``wait_standby=True`` también espera a que el antiguo activo vuelva
        (como standby) y reconecta su sesión. Devuelve los roles nuevos.
        """
        old_key = next(k for k, r in self.roles.items() if r == "active")
        new_key = next((k for k, r in self.roles.items() if r == "standby"), None)
        if new_key is None:
            raise StateTransitionError(f"{self.name}: no hay standby para el switchover")
        old, new = self.sessions[old_key], self.sessions[new_key]
        cmd = old.platform.switchover_command
        if not cmd:
            raise StateTransitionError(f"{self.name}: {old.platform.name} no define switchover")
        deadline = time.monotonic() + timeout
        old.goto(old.platform.default_state)
        assert old.channel is not None
        old.channel.sendline(cmd)
        dialog = (as_dialog(reply) or Dialog()) + old.platform.switchover_dialog
        try:
            res = old.expect(dialog=dialog, timeout=min(120, timeout),
                             until=[r"(?i)switchover|reload|initializ|restarting"])
            if res.state is not None:
                raise StateTransitionError(
                    f"{self.name}: el equipo rechazó el switchover:\n{res.output.strip()[-300:]}"
                )
        except (ChannelClosedError, SessionTimeoutError):
            pass
        old.state = None

        # 1) El standby debe convertirse en activo.
        while True:
            try:
                if not new.connected:
                    new.reconnect()
                new.detect_state(timeout=poll * 2)
                if self._role_of(new) in ("active", "unknown"):
                    break
            except (DeviceConnectionError, SessionTimeoutError):
                pass
            if time.monotonic() > deadline:
                raise SessionTimeoutError(f"{self.name}: el standby no tomó el control")
            time.sleep(poll)
        self.roles = {old_key: "down", new_key: "active"}
        log.info("%s: switchover completado, activo = %s", self.name, new_key)

        # 2) El antiguo activo arranca como standby.
        if wait_standby:
            remaining = max(1.0, deadline - time.monotonic())
            try:
                if old.console and old.connected:
                    res = old.expect(dialog=LOGIN_DIALOG, timeout=remaining)
                    old._after_prompt(res)
                else:
                    old._wait_and_reconnect(time.monotonic() + remaining, poll)
                self.roles[old_key] = "standby" if self._role_of(old) != "active" else "active"
            except (DeviceConnectionError, SessionTimeoutError) as exc:
                log.warning("%s: el antiguo activo no volvió: %s", self.name, exc)
        return dict(self.roles)

    def __repr__(self) -> str:
        return f"<HASession {self.name} roles={self.roles}>"

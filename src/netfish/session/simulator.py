"""Equipo simulado tipo IOS para probar sesiones sin red.

Reproduce lo justo para ejercitar :class:`CliSession` en tests y laboratorio:
login, ``enable`` con contraseña, modo configuración, paginado, preguntas de
confirmación, ``reload`` (por consola o cerrando la sesión SSH) y un chasis
con dos RPs (activo/standby) con ``redundancy force-switchover``.

Uso directo::

    from netfish.session import CliSession, SimulatedDevice

    sim = SimulatedDevice("R1", enable_password="cisco",
                          outputs={"show clock": "10:00:00 UTC"})
    sess = CliSession(sim.channel, os="iosxe", credentials={"enable_password": "cisco"})
    sess.connect()

O desde un testbed con ``protocol: mock`` y ``settings: {simulate: true}``.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from ..exceptions import ChannelClosedError, DeviceConnectionError
from .channel import Channel

INVALID = "% Invalid input detected at '^' marker.\r\n"

Lookup = Callable[[str], "str | None"]


class SimulatedDevice:
    """Un RP/equipo simulado. Sus consolas y sesiones son :class:`SimulatedChannel`."""

    def __init__(
        self,
        hostname: str = "R1",
        *,
        enable_password: str | None = None,
        username: str | None = None,
        password: str | None = None,
        outputs: dict[str, str] | None = None,
        lookup: Lookup | None = None,
        boot_time: float = 0.2,
        start_state: str = "disable",
        role: str | None = None,
        chassis: SimulatedChassis | None = None,
    ) -> None:
        self.hostname = hostname
        self.enable_password = enable_password
        self.username = username
        self.password = password
        self.outputs = {" ".join(k.lower().split()): v for k, v in (outputs or {}).items()}
        self.lookup = lookup
        self.boot_time = boot_time
        self.start_state = start_state
        self.role = role  # None (sin HA), "active" o "standby"
        self.chassis = chassis
        self.state = start_state
        self.config: list[str] = []
        self.config_changed = False
        self.history: list[str] = []
        self.reloads = 0
        self.boot_until: float | None = None
        self.channels: list[SimulatedChannel] = []

    # API cómoda: ``CliSession(sim.channel)`` o ``CliSession(lambda: sim.channel(console=True))``
    def channel(self, console: bool = False) -> SimulatedChannel:
        return SimulatedChannel(self, console=console)

    def console(self) -> SimulatedChannel:
        return SimulatedChannel(self, console=True)

    @property
    def booting(self) -> bool:
        return self.boot_until is not None

    def prompt(self) -> str:
        host = self.hostname + ("-stby" if self.role == "standby" else "")
        return {
            "disable": f"{host}>",
            "enable": f"{host}#",
            "config": f"{host}(config)#",
            "config-if": f"{host}(config-if)#",
            "rommon": "rommon 1 >",
        }.get(self.state, f"{host}#")

    def tick(self) -> None:
        """Avanza el arranque si ya pasó el tiempo de boot."""
        if self.boot_until is not None and time.monotonic() >= self.boot_until:
            self.boot_until = None
            self.state = self.start_state
            if self.chassis is not None and self.role == "rebooting":
                self.role = "standby"
            for ch in self.channels:
                if ch.console:
                    ch.emit("\r\nInitializing Hardware ...\r\n\r\nCisco IOS XE Software, "
                            "Version 17.9.4\r\n\r\nPress RETURN to get started!\r\n")
                    ch.awaiting_return = True

    def start_reload(self, reason: str = "Reload requested by console") -> None:
        self.reloads += 1
        self.config_changed = False
        self.boot_until = time.monotonic() + self.boot_time
        for ch in list(self.channels):
            if ch.console:
                ch.emit(f"\r\n*{reason}. Reload Reason: Reload Command.\r\n")
                ch.mode = None
            else:
                ch.emit(f"\r\n{reason}\r\n")
                ch.drop_after_flush = True

    def output_for(self, command: str) -> str | None:
        key = " ".join(command.lower().split())
        if key in self.outputs:
            return self.outputs[key]
        if self.lookup is not None:
            return self.lookup(command)
        return None


class SimulatedChassis:
    """Chasis con dos RPs (``a`` activo y ``b`` standby) que comparten configuración."""

    def __init__(self, hostname: str = "R1", **kwargs: Any) -> None:
        self.hostname = hostname
        self.rps = {
            "a": SimulatedDevice(hostname, role="active", chassis=self, **kwargs),
            "b": SimulatedDevice(hostname, role="standby", chassis=self, **kwargs),
        }
        self.switchovers = 0

    def __getitem__(self, name: str) -> SimulatedDevice:
        return self.rps[name]

    @property
    def active(self) -> SimulatedDevice:
        return next(r for r in self.rps.values() if r.role == "active")

    def switchover(self, old: SimulatedDevice) -> None:
        self.switchovers += 1
        new = next(r for r in self.rps.values() if r is not old)
        new.role = "active"
        for ch in new.channels:
            ch.emit("\r\n%REDUNDANCY-3-SWITCHOVER: RP switchover (PEER_DOWN)\r\n")
        old.role = "rebooting"
        old.start_reload("Switchover requested")


class SimulatedChannel(Channel):
    """Canal hacia un :class:`SimulatedDevice` (consola o sesión de red)."""

    def __init__(self, device: SimulatedDevice, console: bool = False) -> None:
        self.device = device
        self.console = console
        self.eol = "\r" if console else "\n"
        self._open = False
        self._out: list[str] = []
        self._inbuf = ""
        self.mode: str | None = None  # login_user, login_pass, enable_pw, confirm...
        self._on_confirm: Callable[[str], None] | None = None
        self.awaiting_return = False
        self.drop_after_flush = False

    # -- Channel ---------------------------------------------------------- #
    def open(self) -> None:
        dev = self.device
        dev.tick()
        if dev.booting and not self.console:
            raise DeviceConnectionError(f"sim {dev.hostname}: conexión rechazada (arrancando)")
        self._open = True
        self.drop_after_flush = False
        dev.channels.append(self)
        if self.console:
            return  # la consola no dice nada hasta que se pulsa Enter
        if dev.username:
            self.emit("\r\nUser Access Verification\r\n\r\nUsername: ")
            self.mode = "login_user"
        else:
            self.emit("\r\n" + dev.prompt())

    def close(self) -> None:
        self._open = False
        if self in self.device.channels:
            self.device.channels.remove(self)

    @property
    def is_open(self) -> bool:
        return self._open

    def emit(self, text: str) -> None:
        self._out.append(text)

    def read(self) -> str:
        if not self._open:
            raise ChannelClosedError("sim: canal cerrado")
        self.device.tick()
        data = "".join(self._out)
        self._out.clear()
        if not data and self.drop_after_flush:
            self.close()
            raise ChannelClosedError("sim: el equipo cerró la sesión")
        return data

    def write(self, data: str) -> None:
        if not self._open:
            raise ChannelClosedError("sim: canal cerrado")
        self.device.tick()
        for ch in data:
            if self.mode == "confirm_char" and ch not in "\r\n":
                self.emit(ch + "\r\n")
                self._finish_confirm(ch)
                continue
            if ch in "\r\n":
                if ch == "\n" and self._inbuf == "" and getattr(self, "_last_cr", False):
                    self._last_cr = False
                    continue
                self._last_cr = ch == "\r"
                line, self._inbuf = self._inbuf, ""
                self._line(line)
            else:
                self._inbuf += ch

    # -- Lógica de la CLI -------------------------------------------------- #
    def _finish_confirm(self, answer: str) -> None:
        cb, self._on_confirm, self.mode = self._on_confirm, None, None
        if cb:
            cb(answer)

    def _ask(self, question: str, cb: Callable[[str], None], *, char: bool = False) -> None:
        self.emit(question)
        self.mode = "confirm_char" if char else "confirm_line"
        self._on_confirm = cb

    def _line(self, line: str) -> None:
        dev = self.device
        if dev.booting:
            return  # durante el arranque se ignora lo que se escriba
        if self.awaiting_return:
            self.awaiting_return = False
            if dev.username:
                self.emit("\r\nUser Access Verification\r\n\r\nUsername: ")
                self.mode = "login_user"
            else:
                self.emit("\r\n" + dev.prompt())
            return
        mode = self.mode
        if mode == "login_user":
            self.emit(line + "\r\nPassword: ")
            self._user = line
            self.mode = "login_pass"
            return
        if mode == "login_pass":
            if self._user == dev.username and line == dev.password:
                self.mode = None
                self.emit("\r\n" + dev.prompt())
            else:
                self.emit("\r\n% Login invalid\r\n\r\nUsername: ")
                self.mode = "login_user"
            return
        if mode == "enable_pw":
            self.mode = None
            if line == dev.enable_password:
                dev.state = "enable"
            else:
                self.emit("\r\n% Bad secrets\r\n")
            self.emit("\r\n" + dev.prompt())
            return
        if mode in ("confirm_line", "confirm_char"):
            self.emit("\r\n")
            self._finish_confirm(line)
            return
        if self.console and self.mode is None and dev.role == "standby" and dev.chassis and \
                getattr(dev.chassis, "lock_standby", False):
            self.emit("\r\nStandby console disabled\r\n")
            return
        self.emit(line + "\r\n")
        dev.history.append(line)
        out = self._command(line.strip())
        if out is None:
            return  # el comando dejó una pregunta pendiente
        self.emit(out + dev.prompt())

    def _command(self, cmd: str) -> str | None:  # noqa: C901 - es una CLI simulada
        dev = self.device
        low = " ".join(cmd.lower().split())
        if not low:
            return ""
        if dev.state in ("config", "config-if"):
            if low in ("end",):
                dev.state = "enable"
                return ""
            if low == "exit":
                dev.state = "enable" if dev.state == "config" else "config"
                return ""
            if low.startswith("interface "):
                dev.state = "config-if"
            if low.startswith("hostname "):
                dev.hostname = cmd.split(None, 1)[1]
            if low.startswith("do "):
                return self._command(cmd[3:])
            dev.config.append(cmd)
            dev.config_changed = True
            return ""
        if low == "enable" or low == "en":
            if dev.state == "disable":
                if dev.enable_password:
                    self.emit("Password: ")
                    self.mode = "enable_pw"
                    return None
                dev.state = "enable"
            return ""
        if low == "disable":
            dev.state = "disable"
            return ""
        if low in ("configure terminal", "conf t", "configure"):
            if dev.state != "enable":
                return INVALID
            if dev.role == "standby":
                return "Standby console disabled\r\n"
            return self._enter_config()
        if low.startswith("terminal ") or low.startswith("term "):
            return ""
        if low in ("write memory", "wr", "copy running-config startup-config"):
            dev.config_changed = False
            return "Building configuration...\r\n[OK]\r\n"
        if low == "show redundancy states":
            role = "13 -ACTIVE" if dev.role in (None, "active") else "8  -STANDBY HOT"
            peer = "8  -STANDBY HOT" if dev.role in (None, "active") else "13 -ACTIVE"
            return f"       my state = {role}\r\n     peer state = {peer}\r\n"
        if low == "show long":  # salida paginada
            self.emit("line 1\r\nline 2\r\n --More-- ")

            def more(_: str) -> None:
                self.emit("\r\nline 3\r\n" + dev.prompt())

            self.mode = "confirm_char"
            self._on_confirm = more
            return None
        if low == "clear counters":
            def clear(ans: str) -> None:
                if ans.strip().lower() in ("", "y", "yes"):
                    self.emit("\r\n")
                self.emit(dev.prompt())

            self._ask('Clear "show interface" counters on all interfaces [confirm]', clear,
                      char=True)
            return None
        if low == "reload":
            if dev.state != "enable":
                return INVALID

            def proceed(ans: str) -> None:
                if ans.strip().lower() in ("", "y", "yes"):
                    dev.start_reload()
                else:
                    self.emit(dev.prompt())

            def save(ans: str) -> None:
                if ans.strip().lower().startswith("y"):
                    dev.config_changed = False
                    self.emit("Building configuration...\r\n[OK]\r\n")
                self._ask("Proceed with reload? [confirm]", proceed, char=True)

            if dev.config_changed:
                self._ask("System configuration has been modified. Save? [yes/no]: ", save)
            else:
                self._ask("Proceed with reload? [confirm]", proceed, char=True)
            return None
        if low == "redundancy force-switchover":
            if dev.chassis is None or dev.role != "active" or dev.state != "enable":
                return INVALID

            def go(ans: str) -> None:
                if ans.strip().lower() in ("", "y", "yes"):
                    dev.chassis.switchover(dev)  # type: ignore[union-attr]
                else:
                    self.emit(dev.prompt())

            self._ask("Proceed with switchover to standby RP? [confirm]", go, char=True)
            return None
        out = dev.output_for(cmd)
        if out is None:
            return INVALID
        out = out.replace("\r\n", "\n").replace("\n", "\r\n")
        return out if out.endswith("\r\n") else out + "\r\n"

    def _enter_config(self) -> str:
        self.device.state = "config"
        return "Enter configuration commands, one per line.  End with CNTL/Z.\r\n"

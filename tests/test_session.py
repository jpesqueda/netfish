"""Sesiones con estados: diálogos, enable, config, reload, consola, HA y canales."""

from __future__ import annotations

import socket
import sys
import threading
import time
import types
from typing import Any

import pytest

from netfish import load_testbed
from netfish.exceptions import (
    CommandError,
    DeviceConnectionError,
    SessionTimeoutError,
    StateTransitionError,
)
from netfish.session import (
    CliSession,
    Dialog,
    SimulatedChassis,
    SimulatedDevice,
    Statement,
    TelnetChannel,
    as_dialog,
    clean_output,
    get_platform,
)
from netfish.session.ha import HASession

FAST = {"poll_interval": 0.002, "timeout": 5, "login_timeout": 5}


def make(sim: SimulatedDevice, *, console: bool = False, **kw: Any) -> CliSession:
    creds = kw.pop("credentials", {"enable_password": sim.enable_password,
                                   "username": sim.username, "password": sim.password})
    return CliSession(lambda: sim.channel(console=console), os="iosxe", credentials=creds,
                      name=sim.hostname, console=console, **{**FAST, **kw})


# --------------------------------------------------------------------------- #
# Piezas sueltas
# --------------------------------------------------------------------------- #
def test_dialog_merge_priority_and_shortcuts() -> None:
    a = Dialog([Statement(r"\[confirm\]", action="y")])
    b = Dialog([Statement(r"\[confirm\]", action="n"), Statement(r"Save\?", action="no")])
    merged = a + b
    assert len(merged) == 2
    assert merged.statements[0].action == "y"
    assert len(as_dialog({"x": "1", "y": "2"})) == 2
    assert as_dialog(None) is None
    assert (None + a).statements == a.statements


def test_platform_paths() -> None:
    ios = get_platform("iosxe")
    assert [t.command for t in ios.path("disable", "config")] == ["enable", "configure terminal"]
    assert [t.command for t in ios.path("config", "disable")] == ["end", "disable"]
    assert get_platform("os-desconocido").name == "generic"
    with pytest.raises(LookupError):
        ios.path("rommon", "enable")


def test_clean_output() -> None:
    assert clean_output("a\x1b[2Kb\r\nc\x08d") == "ab\nd"


# --------------------------------------------------------------------------- #
# CliSession contra el simulador
# --------------------------------------------------------------------------- #
def test_enable_execute_configure() -> None:
    sim = SimulatedDevice("R1", enable_password="cisco",
                          outputs={"show clock": "*10:00:00.000 UTC Mon Dec 7 2026"})
    s = make(sim)
    s.connect()
    # init_exec_commands obliga a pasar a enable
    assert s.state == "enable"
    assert s.execute("show clock") == "*10:00:00.000 UTC Mon Dec 7 2026"
    s.disable()
    assert s.state == "disable"
    out = s.configure(["interface Loopback0", "description netfish"])
    assert s.state == "enable"
    assert sim.config == ["interface Loopback0", "description netfish"]
    assert "Invalid" not in out
    assert "terminal length 0" in sim.history


def test_bad_enable_password() -> None:
    sim = SimulatedDevice("R1", enable_password="cisco")
    s = make(sim, credentials={"enable_password": "mala"}, init_exec_commands=[])
    s.connect()
    with pytest.raises(StateTransitionError):
        s.enable()


def test_missing_enable_password() -> None:
    sim = SimulatedDevice("R1", enable_password="cisco")
    s = make(sim, credentials={})
    with pytest.raises(StateTransitionError, match="enable_password"):
        s.connect()


def test_login_and_bad_login() -> None:
    sim = SimulatedDevice("R1", username="admin", password="pw", start_state="enable")
    s = make(sim)
    s.connect()
    assert s.state == "enable"
    bad = make(sim, credentials={"username": "admin", "password": "otra"})
    with pytest.raises(DeviceConnectionError, match="rechazada"):
        bad.connect()


def test_errors_paging_and_reply() -> None:
    sim = SimulatedDevice("R1", start_state="enable")
    s = make(sim)
    s.connect()
    with pytest.raises(CommandError):
        s.execute("show nada")
    assert s.execute("show nada", error_patterns=[]).startswith("% Invalid")
    assert s.execute("show long").split() == ["line", "1", "line", "2", "line", "3"]
    # sin respuesta el [confirm] se queda colgado -> timeout
    with pytest.raises(SessionTimeoutError):
        s.execute("clear counters", timeout=0.3)
    s.detect_state()
    s.execute("clear counters", reply={r"\[confirm\]": "y"})
    s.execute("clear counters", reply=Dialog([Statement(r"\[confirm\]", action="y", eol=False)]))
    assert s.state == "enable"


def test_learn_hostname() -> None:
    sim = SimulatedDevice("core-sw01", start_state="enable")
    s = make(sim, learn_hostname=True)
    s.connect()
    assert s.hostname == "core-sw01"
    assert s.match_state("otro#") is None
    assert s.match_state("core-sw01(config)#")[0] == "config"  # type: ignore[index]


def test_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"n": 0}
    sim = SimulatedDevice("R1", start_state="enable")

    def factory() -> Any:
        calls["n"] += 1
        if calls["n"] < 3:
            raise DeviceConnectionError("todavía no")
        return sim.channel()

    s = CliSession(factory, os="iosxe", connect_retries=2, connect_retry_wait=0, **FAST)
    s.connect()
    assert calls["n"] == 3 and s.state == "enable"


def test_reload_over_ssh_reconnects() -> None:
    sim = SimulatedDevice("R1", start_state="enable", boot_time=0.2)
    s = make(sim)
    s.connect()
    s.configure(["hostname R1"])  # deja cambios sin guardar -> pregunta "Save?"
    t0 = time.monotonic()
    s.reload(reconnect_interval=0.05, timeout=10)
    assert time.monotonic() - t0 >= 0.2
    assert sim.reloads == 1 and s.state == "enable"
    assert s.execute("terminal length 0", error_patterns=[]) == ""


def test_reload_over_console_waits_boot() -> None:
    sim = SimulatedDevice("R1", start_state="disable", enable_password="cisco", boot_time=0.1)
    s = make(sim, console=True)
    s.connect()
    out = s.reload(timeout=10, save_config=True)
    assert "Press RETURN" in out
    assert sim.reloads == 1
    assert s.state == "enable"  # initialize() vuelve a entrar en enable


def test_reload_without_reconnect() -> None:
    sim = SimulatedDevice("R1", start_state="enable")
    s = make(sim)
    s.connect()
    s.reload(reconnect=False)
    assert not s.connected


# --------------------------------------------------------------------------- #
# HA
# --------------------------------------------------------------------------- #
def test_ha_roles_and_switchover() -> None:
    chassis = SimulatedChassis("R1", start_state="enable", boot_time=0.1)
    sessions = {k: make(chassis[k], console=True) for k in ("a", "b")}
    ha = HASession(sessions, name="R1")
    ha.connect()
    assert ha.roles == {"a": "active", "b": "standby"}
    ha.execute("terminal length 0", error_patterns=[])
    roles = ha.switchover(timeout=10, poll=0.02)
    assert roles == {"a": "standby", "b": "active"}
    assert chassis.switchovers == 1
    assert ha.active is sessions["b"]


# --------------------------------------------------------------------------- #
# Testbed: mock con simulate y HA
# --------------------------------------------------------------------------- #
TB = {
    "devices": {
        "R1": {
            "os": "iosxe",
            "connections": {
                "cli": {
                    "protocol": "mock",
                    "settings": {
                        "outputs": {"show clock": "10:00 UTC"},
                        "simulate": {"enable_password": "cisco", "boot_time": 0.05},
                        "poll_interval": 0.002,
                    },
                },
                "ha": {
                    "protocol": "mock",
                    "settings": {"outputs": {"show clock": "10:00 UTC"},
                                 "simulate": {"start_state": "enable", "boot_time": 0.05,
                                              "console": True},
                                 "poll_interval": 0.002},
                    "a": {"protocol": "mock"},
                    "b": {"protocol": "mock"},
                },
            },
        },
        "R2": {"os": "iosxe", "connections": {"cli": {"protocol": "mock", "settings": {
            "outputs": {"show clock": "x"}}}}},
    }
}


def test_device_stateful_api() -> None:
    tb = load_testbed(TB, allow_plaintext=True)
    r1 = tb.devices["R1"]
    r1.connect()
    assert r1.state == "enable"
    assert r1.execute("show clock") == "10:00 UTC"
    r1.disable()
    assert r1.state == "disable"
    r1.enable()
    r1.execute("clear counters", reply={r"\[confirm\]": "y"})
    r1.configure("interface Lo1\n description x")
    r1.reload(reconnect_interval=0.02, timeout=10)
    assert r1.backend.sim.reloads == 1  # type: ignore[union-attr]
    assert r1.state == "enable"
    r1.reconnect()
    assert r1.connected
    r1.disconnect()


def test_device_ha_switchover() -> None:
    tb = load_testbed(TB, allow_plaintext=True)
    r1 = tb.devices["R1"]
    r1.connect(via="ha")
    assert r1.roles == {"a": "active", "b": "standby"}
    assert r1.execute("show clock") == "10:00 UTC"
    assert r1.switchover(timeout=10, poll=0.02) == {"a": "standby", "b": "active"}
    r1.disconnect()


def test_stateless_backend_explains() -> None:
    tb = load_testbed(TB, allow_plaintext=True)
    r2 = tb.devices["R2"]
    r2.connect()
    assert r2.state is None
    with pytest.raises(StateTransitionError, match="no maneja estados"):
        r2.reload()
    with pytest.raises(StateTransitionError):
        r2.execute("show clock", reply={"x": "y"})


def test_device_connect_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    import netfish.device as devmod

    monkeypatch.setattr(devmod.time, "sleep", lambda s: None)
    tb = load_testbed({"devices": {"R9": {"os": "iosxe", "connections": {"cli": {
        "protocol": "mock", "settings": {"fail_connect": True, "connect_retries": 2}}}}}})
    from netfish.connectors import mock

    calls = {"n": 0}
    orig = mock.MockBackend.connect

    def counting(self: Any) -> None:
        calls["n"] += 1
        orig(self)

    monkeypatch.setattr(mock.MockBackend, "connect", counting)
    with pytest.raises(DeviceConnectionError):
        tb.devices["R9"].connect()
    assert calls["n"] == 3


# --------------------------------------------------------------------------- #
# Telnet real (socket local) con negociación IAC, como un terminal server
# --------------------------------------------------------------------------- #
class _TelnetServer(threading.Thread):
    """Expone un SimulatedDevice por telnet en 127.0.0.1 (como una línea de consola)."""

    def __init__(self, sim: SimulatedDevice) -> None:
        super().__init__(daemon=True)
        self.sim = sim
        self.srv = socket.socket()
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(1)
        self.port = self.srv.getsockname()[1]
        self.negotiation: bytes = b""
        self.stop = False

    def run(self) -> None:
        conn, _ = self.srv.accept()
        conn.settimeout(0.01)
        # IAC WILL ECHO, IAC WILL SGA, IAC DO NAWS (31)
        conn.sendall(bytes([255, 251, 1, 255, 251, 3, 255, 253, 31]))
        chan = self.sim.channel(console=True)
        chan.open()
        while not self.stop:
            try:
                data = conn.recv(4096)
                if not data:
                    break
                text = bytearray()
                i = 0
                while i < len(data):
                    if data[i] == 255:
                        self.negotiation += data[i:i + 3]
                        i += 3
                    else:
                        text.append(data[i])
                        i += 1
                if text:
                    chan.write(text.decode())
            except TimeoutError:
                pass
            out = chan.read()
            if out:
                conn.sendall(out.encode().replace(b"\xff", b"\xff\xff"))
        conn.close()
        self.srv.close()


def test_telnet_console_end_to_end() -> None:
    sim = SimulatedDevice("R1", username="admin", password="pw", enable_password="en")
    server = _TelnetServer(sim)
    server.start()
    s = CliSession(lambda: TelnetChannel("127.0.0.1", server.port, timeout=5), os="iosxe",
                   credentials={"username": "admin", "password": "pw", "enable_password": "en"},
                   console=True, **FAST)
    try:
        s.connect()
        assert s.state == "enable"
        assert s.execute("show redundancy states").splitlines()[0].strip().startswith("my state")
        # respondimos WONT NAWS y DO ECHO/SGA
        assert bytes([255, 252, 31]) in server.negotiation
        assert bytes([255, 253, 1]) in server.negotiation
    finally:
        server.stop = True
        s.disconnect()


def test_telnet_iac_parsing() -> None:
    ch = TelnetChannel("x")
    sent: list[bytes] = []
    ch._send_raw = sent.append  # type: ignore[method-assign]
    assert ch._process(b"ab\xff\xff c\xff") == b"ab\xff c"
    assert ch._process(b"\xfb\x01d\xff\xfa\x18\x01\xff\xf0e") == b"de"
    assert sent == [bytes([255, 253, 1])]


# --------------------------------------------------------------------------- #
# SSH (Paramiko falso) y Netmiko como canal
# --------------------------------------------------------------------------- #
class _FakeParamikoChannel:
    def __init__(self, sim: SimulatedDevice) -> None:
        self.inner = sim.channel()
        self.inner.open()
        self.closed = False
        self.buf = b""

    def settimeout(self, t: float) -> None: ...

    def recv_ready(self) -> bool:
        self.buf += self.inner.read().encode()
        return bool(self.buf)

    def recv(self, n: int) -> bytes:
        data, self.buf = self.buf[:n], self.buf[n:]
        return data

    def exit_status_ready(self) -> bool:
        return False

    def sendall(self, data: bytes) -> None:
        self.inner.write(data.decode())

    def close(self) -> None:
        self.closed = True


def test_ssh_channel_with_fake_paramiko(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = SimulatedDevice("R1", start_state="enable", outputs={"show clock": "now"})
    seen: dict[str, Any] = {}

    class Client:
        def load_system_host_keys(self) -> None: ...
        def set_missing_host_key_policy(self, p: Any) -> None: seen["policy"] = p
        def connect(self, host: str, **kw: Any) -> None: seen.update(kw, host=host)
        def invoke_shell(self, **kw: Any) -> Any: return _FakeParamikoChannel(sim)
        def close(self) -> None: ...

    fake = types.SimpleNamespace(SSHClient=Client, AutoAddPolicy=lambda: "auto",
                                 RejectPolicy=lambda: "reject")
    monkeypatch.setitem(sys.modules, "paramiko", fake)
    tb = load_testbed({"devices": {"R1": {"os": "iosxe", "credentials": {"default": {
        "username": "u", "password": "%ENV{NF_SESSION_PW}"}}, "connections": {"cli": {
            "ip": "10.0.0.1", "port": 2222, "backend": "native",
            "settings": {"poll_interval": 0.002, "timeout": 5}}}}}})
    monkeypatch.setenv("NF_SESSION_PW", "secreto")
    r1 = tb.devices["R1"]
    r1.connect()
    assert seen["host"] == "10.0.0.1" and seen["port"] == 2222 and seen["password"] == "secreto"
    assert seen["policy"] == "auto"
    assert r1.execute("show clock") == "now"
    assert r1.state == "enable"
    r1.disconnect()


def test_netmiko_backend_session(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = SimulatedDevice("R1", start_state="enable")

    class FakeConn:
        RETURN = "\n"

        def __init__(self, **params: Any) -> None:
            self.ch = sim.channel()
            self.ch.open()
            self.ch.read()

        def is_alive(self) -> bool:
            return self.ch.is_open

        def write_channel(self, data: str) -> None:
            self.ch.write(data)

        def read_channel(self) -> str:
            return self.ch.read()

        def disconnect(self) -> None:
            self.ch.close()

    monkeypatch.setitem(sys.modules, "netmiko", types.SimpleNamespace(ConnectHandler=FakeConn))
    tb = load_testbed({"devices": {"R1": {"os": "iosxe", "connections": {"cli": {
        "ip": "10.0.0.1", "settings": {"poll_interval": 0.002, "learn_hostname": True}}}}}})
    r1 = tb.devices["R1"]
    r1.connect(backend="netmiko")
    assert "learn_hostname" not in r1.backend._params()  # type: ignore[union-attr]
    r1.execute("clear counters", reply={r"\[confirm\]": "y"})
    assert r1.state == "enable"
    r1.reload(reconnect_interval=0.02, timeout=10)
    assert sim.reloads == 1 and r1.connected

"""Backends Netmiko/Scrapli probados con módulos falsos (sin red)."""

from __future__ import annotations

import sys
import types
from typing import Any

import pytest

from netfish import DeviceConnectionError, load_testbed

TB = {
    "testbed": {"credentials": {"default": {"username": "u", "password": "%ENV{NF_PW}"}}},
    "devices": {
        "R1": {"os": "iosxe", "connections": {"cli": {"ip": "10.0.0.1", "port": 2222,
                                                      "settings": {"fast_cli": False}}}},
        "SW1": {"os": "eos", "connections": {"cli": {"ip": "10.0.0.2", "backend": "scrapli"}}},
    },
}


class FakeNetmiko:
    instances: list[FakeNetmiko] = []

    def __init__(self, **params: Any) -> None:
        self.params = params
        self.alive = True
        FakeNetmiko.instances.append(self)

    def is_alive(self) -> bool:
        return self.alive

    def send_command(self, cmd: str, **kw: Any) -> str:
        return f"netmiko:{cmd}"

    def send_config_set(self, lines: list[str], **kw: Any) -> str:
        return "cfg:" + ";".join(lines)

    def disconnect(self) -> None:
        self.alive = False


class FakeScrapli:
    def __init__(self, **params: Any) -> None:
        self.params = params
        self.opened = False

    def open(self) -> None:
        self.opened = True

    def isalive(self) -> bool:
        return self.opened

    def close(self) -> None:
        self.opened = False

    def send_command(self, cmd: str, **kw: Any) -> Any:
        return types.SimpleNamespace(result=f"scrapli:{cmd}")

    def send_configs(self, lines: list[str], **kw: Any) -> Any:
        return types.SimpleNamespace(result="cfg:" + ";".join(lines))


@pytest.fixture(autouse=True)
def fakes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NF_PW", "pw")
    nm = types.ModuleType("netmiko")
    nm.ConnectHandler = FakeNetmiko  # type: ignore[attr-defined]
    sc = types.ModuleType("scrapli")
    sc.Scrapli = FakeScrapli  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "netmiko", nm)
    monkeypatch.setitem(sys.modules, "scrapli", sc)


def test_netmiko_backend() -> None:
    tb = load_testbed(TB)
    r1 = tb["R1"].connect()
    params = r1.backend._conn.params
    assert params == {"device_type": "cisco_xe", "host": "10.0.0.1", "username": "u",
                      "password": "pw", "fast_cli": False, "port": 2222}
    assert r1.execute("show clock") == "netmiko:show clock"
    assert r1.configure(["a", "b"]) == "cfg:a;b"
    r1.disconnect()
    assert not r1.connected


def test_scrapli_backend_uses_paramiko_transport() -> None:
    sw = load_testbed(TB)["SW1"].connect()
    p = sw.backend._conn.params
    assert p["platform"] == "arista_eos" and p["transport"] == "paramiko"
    assert p["auth_username"] == "u" and p["auth_password"] == "pw"
    assert sw.execute("show version") == "scrapli:show version"
    assert sw.configure("x\ny") == "cfg:x;y"


def test_scrapli_system_transport_rejected() -> None:
    with pytest.raises(DeviceConnectionError, match="Windows"):
        load_testbed(TB)["SW1"].connect(transport="system")


def test_default_backend_from_testbed_custom() -> None:
    data = {**TB, "testbed": {**TB["testbed"], "custom": {"default_backend": "scrapli"}}}
    r1 = load_testbed(data)["R1"].connect()
    assert r1.backend.name == "scrapli"
    assert r1.backend._conn.params["platform"] == "cisco_iosxe"


def test_unknown_os_needs_device_type() -> None:
    tb = load_testbed({"devices": {"X": {"os": "raro", "connections": {"cli": {"ip": "1.1.1.1"}}}}})
    with pytest.raises(DeviceConnectionError, match="device_type"):
        tb["X"].connect()

from __future__ import annotations

import pytest

from netfish import DeviceConnectionError, NotConnectedError, ParserNotFoundError
from netfish.connectors.mock import command_to_filename


def test_connect_execute_parse(lab_testbed) -> None:  # type: ignore[no-untyped-def]
    r1 = lab_testbed["R1"]
    assert not r1.connected
    with pytest.raises(NotConnectedError):
        r1.execute("show clock")
    r1.connect()
    assert r1.connected and r1.via == "cli"
    assert "UTC" in r1.execute("show clock")
    data = r1.parse("show ip interface brief")
    assert data["interface"]["Loopback0"]["ip_address"] == "1.1.1.1"
    assert r1.parse("show version")["version"]["chassis"] == "CSR1000V"
    multi = r1.execute(["show clock", "show version"])
    assert set(multi) == {"show clock", "show version"}
    r1.disconnect()
    assert not r1.connected


def test_parse_with_given_output_needs_no_connection(lab_testbed) -> None:  # type: ignore[no-untyped-def]
    raw = (lab_testbed.source.parent / "mocks/SW1/show_version.txt").read_text()
    assert lab_testbed["SW1"].parse("show version", output=raw)["model"] == "DCS-7050TX-64-R"


def test_configure_and_context_manager(lab_testbed) -> None:  # type: ignore[no-untyped-def]
    r1 = lab_testbed["R1"]
    with r1:
        out = r1.configure("""
            interface Loopback99
             description prueba
        """)
        assert "(config)# interface Loopback99" in out
        assert r1.backend.config_log == ["interface Loopback99", " description prueba"]
    assert not r1.connected


def test_unknown_command_without_genie(lab_testbed) -> None:  # type: ignore[no-untyped-def]
    r1 = lab_testbed["R1"].connect()
    with pytest.raises(ParserNotFoundError):
        r1.parse("show nada", output="x", fallback=None)
    with pytest.raises(DeviceConnectionError, match="no hay salida grabada"):
        r1.execute("show nada")


def test_parallel_connect_reports_failures(lab_testbed) -> None:  # type: ignore[no-untyped-def]
    lab_testbed["SW1"].connections["cli"].settings["fail_connect"] = True
    results = lab_testbed.connect()
    assert results["R1"] is lab_testbed["R1"]
    assert isinstance(results["SW1"], DeviceConnectionError)


def test_backend_override_and_errors(lab_testbed) -> None:  # type: ignore[no-untyped-def]
    r1 = lab_testbed["R1"]
    with pytest.raises(DeviceConnectionError, match="'ssh' no existe"):
        r1.connect(via="ssh")
    with pytest.raises(ValueError, match="Backend desconocido"):
        r1.connect(backend="telepatia")


def test_command_to_filename_is_windows_safe() -> None:
    assert command_to_filename("show ip  interface brief") == "show_ip_interface_brief.txt"
    assert command_to_filename('show run | include "hostname"') == "show_run_include_hostname.txt"

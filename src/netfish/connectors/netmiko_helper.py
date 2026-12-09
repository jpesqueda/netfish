"""Ayudante para Netmiko. Requiere ``pip install "netfish[netmiko]"``.

Netmiko usa Paramiko (SSH puro en Python), por lo que funciona nativo en
Windows sin WSL.
"""

from __future__ import annotations

from typing import Any

from ..engine import ParserEngine, get_engine

#: device_type de Netmiko -> os de netfish
DEVICE_TYPE_TO_OS: dict[str, str] = {
    "cisco_ios": "ios",
    "cisco_xe": "iosxe",
    "cisco_nxos": "nxos",
    "cisco_xr": "iosxr",
    "arista_eos": "eos",
    "juniper_junos": "junos",
    "f5_tmsh": "f5",
    "f5_linux": "f5",
}


def os_from_device_type(device_type: str) -> str:
    base = device_type.removesuffix("_ssh").removesuffix("_telnet")
    try:
        return DEVICE_TYPE_TO_OS[base]
    except KeyError as exc:
        raise ValueError(f"device_type sin mapeo a os: {device_type!r}") from exc


def send_and_parse(
    connection: Any,
    command: str,
    *,
    os: str | None = None,
    engine: ParserEngine | None = None,
    **send_kwargs: Any,
) -> dict[str, Any]:
    """Envía ``command`` por una conexión Netmiko abierta y devuelve el JSON parseado."""
    os_name = os or os_from_device_type(connection.device_type)
    raw = connection.send_command(command, **send_kwargs)
    return (engine or get_engine()).parse(os_name, command, raw, device=connection)

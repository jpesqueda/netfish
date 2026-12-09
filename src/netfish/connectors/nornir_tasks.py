"""Tarea Nornir. Requiere ``pip install "netfish[nornir]"``.

Uso::

    from netfish.connectors.nornir_tasks import parse_command
    result = nr.run(task=parse_command, command="show ip interface brief")
"""

from __future__ import annotations

from typing import Any

from ..engine import get_engine
from .netmiko_helper import os_from_device_type

# Plataforma de Nornir/Napalm -> os de netfish
PLATFORM_TO_OS: dict[str, str] = {"ios": "ios", "iosxe": "iosxe", "eos": "eos", "nxos": "nxos"}


def parse_command(task: Any, command: str, os: str | None = None) -> Any:
    from nornir.core.task import Result  # import perezoso
    from nornir_netmiko.tasks import netmiko_send_command

    platform = task.host.platform or ""
    os_name = os or PLATFORM_TO_OS.get(platform) or os_from_device_type(platform)
    raw = task.run(task=netmiko_send_command, command_string=command).result
    parsed = get_engine().parse(os_name, command, raw)
    return Result(host=task.host, result=parsed)

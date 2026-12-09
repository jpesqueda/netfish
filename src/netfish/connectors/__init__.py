"""Conectores: backends de sesión (Netmiko, Scrapli, mock) e integraciones (Nornir).

El núcleo nunca importa netmiko/scrapli/nornir: se importan sólo al conectar.
"""

from .base import OS_TO_NETMIKO, OS_TO_SCRAPLI, Backend, get_backend, register_backend
from .netmiko_helper import DEVICE_TYPE_TO_OS, os_from_device_type, send_and_parse

__all__ = [
    "DEVICE_TYPE_TO_OS",
    "OS_TO_NETMIKO",
    "OS_TO_SCRAPLI",
    "Backend",
    "get_backend",
    "os_from_device_type",
    "register_backend",
    "send_and_parse",
]

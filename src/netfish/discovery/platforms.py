"""Platform normalization: connection drivers, operating systems and vendors.

Netfish keeps four ideas apart:

* **connection driver** - the Netmiko ``device_type`` used to open a session
  (``cisco_xe``); a driver that connects does not mean anything can be parsed.
* **platform** - the netfish OS name that selects parsers and features
  (``iosxe``).
* **vendor** - who makes the device (``Cisco``).
* **hardware family / model** - see :mod:`netfish.capabilities.hardware`.

The driver names below were checked against Netmiko 4.8 (``CLASS_MAPPER`` and
``SSH_MAPPER_DICT``). Netmiko's ``SSHDetect`` reports IOS-XE devices that print
"Cisco IOS Software" as ``cisco_ios``; netfish refines that with the device's own
``show version`` (see :mod:`netfish.discovery.fingerprint`).
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class PlatformInfo:
    name: str
    vendor: str
    os_name: str
    #: Netmiko device_type used to connect (first one is preferred)
    netmiko_drivers: tuple[str, ...]
    #: read-only commands that identify the device, in order
    identify_commands: tuple[str, ...] = ("show version",)
    aliases: tuple[str, ...] = field(default=())


PLATFORMS: dict[str, PlatformInfo] = {p.name: p for p in (
    PlatformInfo("ios", "Cisco", "IOS", ("cisco_ios",), ("show version",)),
    PlatformInfo("iosxe", "Cisco", "IOS-XE", ("cisco_xe", "cisco_ios"), ("show version",)),
    PlatformInfo("nxos", "Cisco", "NX-OS", ("cisco_nxos",), ("show version",)),
    PlatformInfo("iosxr", "Cisco", "IOS-XR", ("cisco_xr",), ("show version",)),
    PlatformInfo("asa", "Cisco", "ASA", ("cisco_asa",), ("show version",)),
    PlatformInfo("eos", "Arista", "EOS", ("arista_eos",), ("show version",)),
    PlatformInfo("junos", "Juniper", "Junos", ("juniper_junos",), ("show version",)),
    PlatformInfo("f5", "F5", "BIG-IP TMOS", ("f5_tmsh", "f5_linux"),
                 ("show sys version", "tmsh show sys version")),
    PlatformInfo("fortios", "Fortinet", "FortiOS", ("fortinet",), ("get system status",)),
    PlatformInfo("panos", "Palo Alto Networks", "PAN-OS", ("paloalto_panos",),
                 ("show system info",)),
)}

#: Netmiko driver -> netfish platform (drivers verified in Netmiko 4.8)
DRIVER_TO_PLATFORM: dict[str, str] = {
    "cisco_ios": "ios",
    "cisco_xe": "iosxe",
    "cisco_nxos": "nxos",
    "cisco_xr": "iosxr",
    "cisco_asa": "asa",
    "arista_eos": "eos",
    "juniper_junos": "junos",
    "f5_tmsh": "f5",
    "f5_linux": "f5",
    "fortinet": "fortios",
    "paloalto_panos": "panos",
}

#: drivers whose platform cannot be trusted without the device's own output
AMBIGUOUS_DRIVERS = frozenset({"cisco_ios"})  # IOS and older IOS-XE both match


def platform_for_driver(driver: str | None) -> str | None:
    return DRIVER_TO_PLATFORM.get(driver or "")


def driver_for_platform(platform: str) -> str | None:
    info = PLATFORMS.get(platform)
    return info.netmiko_drivers[0] if info else None


def vendor_for_platform(platform: str | None) -> str | None:
    info = PLATFORMS.get(platform or "")
    return info.vendor if info else None


def display_name(platform: str | None) -> str:
    info = PLATFORMS.get(platform or "")
    return info.os_name if info else (platform or "UNKNOWN").upper()


__all__ = [
    "AMBIGUOUS_DRIVERS",
    "DRIVER_TO_PLATFORM",
    "PLATFORMS",
    "PlatformInfo",
    "display_name",
    "driver_for_platform",
    "platform_for_driver",
    "vendor_for_platform",
]

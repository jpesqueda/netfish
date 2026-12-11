"""Vendor adapter contract and a registry built from the tables Netfish already uses.

Each adapter gathers, for one platform, what is otherwise spread across modules:
identification, connection drivers, identification commands, capability detectors,
parser routes, learn features, backup command and CLI error patterns. The registry is
derived from those existing tables (no duplicated data), so it always matches the
running code. Adding a vendor plugin means providing the same fields.

Support claims come from :mod:`netfish.support`, not from the presence of an adapter.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class VendorAdapter:
    platform: str
    vendor: str
    os_name: str
    netmiko_drivers: tuple[str, ...] = ()
    scrapli_platform: str | None = None
    discovery_commands: tuple[str, ...] = ()
    capability_commands: tuple[str, ...] = ()
    parser_commands: tuple[str, ...] = ()
    features: tuple[str, ...] = ()
    backup_command: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


def adapters() -> dict[str, VendorAdapter]:
    from ..capabilities.registry import rules_for
    from ..connectors.base import OS_TO_NETMIKO, OS_TO_SCRAPLI
    from ..discovery.platforms import PLATFORMS
    from ..engine import get_engine
    from ..ops import get_feature, list_features
    from ..profiles import BACKUP_COMMANDS

    parsers = get_engine().list_parsers()
    out = {}
    for name, info in PLATFORMS.items():
        drivers = tuple(dict.fromkeys([*((OS_TO_NETMIKO[name],) if name in OS_TO_NETMIKO
                                         else ()), *info.netmiko_drivers]))
        out[name] = VendorAdapter(
            platform=name, vendor=info.vendor, os_name=info.os_name,
            netmiko_drivers=drivers, scrapli_platform=OS_TO_SCRAPLI.get(name),
            discovery_commands=tuple(info.identify_commands),
            capability_commands=tuple(r.command for r in rules_for(name)),
            parser_commands=tuple(parsers.get(name, [])),
            features=tuple(f for f in list_features() if name in get_feature(f).commands),
            backup_command=BACKUP_COMMANDS.get(name))
    return out


def get_adapter(platform: str) -> VendorAdapter:
    try:
        return adapters()[platform]
    except KeyError:
        raise KeyError(f"no adapter for platform {platform!r}; known: "
                       f"{', '.join(sorted(adapters()))}") from None


__all__ = ["VendorAdapter", "adapters", "get_adapter"]

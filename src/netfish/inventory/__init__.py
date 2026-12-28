"""Device inventories: TXT, CSV and testbed YAML, all turned into a :class:`Testbed`.

TXT, one device per line (``#`` starts a comment)::

    192.0.2.10
    CORE-SW01 192.0.2.11 iosxe        # optional: name, address, platform

CSV with a header row (column names are case-insensitive; ``ip`` may also be
``host``/``address``/``mgmt_ip``, ``platform`` may also be ``os``)::

    hostname,ip,platform
    CORE-SW01,192.0.2.10,iosxe

Records are validated before any connection is opened: invalid addresses,
duplicates and unsupported platforms are reported together.
"""

from __future__ import annotations

import csv
import io
import ipaddress
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import SecretStr

from ..connectors.base import OS_TO_NETMIKO
from ..exceptions import TestbedError
from ..testbed import Testbed
from ..testbed import load as load_testbed

#: platform aliases accepted in inventories -> netfish OS name
PLATFORM_ALIASES: dict[str, str] = {
    "ios": "ios", "cisco_ios": "ios",
    "iosxe": "iosxe", "ios-xe": "iosxe", "ios_xe": "iosxe", "cisco_xe": "iosxe",
    "nxos": "nxos", "nx-os": "nxos", "cisco_nxos": "nxos",
    "iosxr": "iosxr", "ios-xr": "iosxr", "cisco_xr": "iosxr",
    "eos": "eos", "arista_eos": "eos",
    "asa": "asa", "cisco_asa": "asa",
    "junos": "junos", "juniper_junos": "junos",
    "f5": "f5", "bigip": "f5", "f5_tmsh": "f5", "f5_linux": "f5",
    "fortios": "fortios", "fortinet": "fortios",
    "panos": "panos", "pan-os": "panos", "paloalto_panos": "panos",
}

#: platform values that mean "detect it" (0.3.0)
AUTO_PLATFORMS = frozenset({"auto", "autodetect", "detect", "unknown", ""})

_HOSTNAME = re.compile(
    r"^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9_-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9_-]{0,61}[A-Za-z0-9])?)*$"
)
_ADDR_COLUMNS = ("ip", "host", "address", "mgmt_ip", "management_ip", "ip_address")
_NAME_COLUMNS = ("hostname", "name", "device")
_OS_COLUMNS = ("platform", "os", "device_type")


@dataclass(frozen=True)
class InventoryRecord:
    name: str
    address: str
    platform: str | None = None
    port: int | None = None
    source: str = ""  # "file:line" for error messages


def normalize_platform(value: str) -> str:
    key = value.strip().lower()
    if key not in PLATFORM_ALIASES:
        known = ", ".join(sorted(set(PLATFORM_ALIASES.values())))
        raise TestbedError(f"unsupported platform {value!r}; supported: {known}")
    return PLATFORM_ALIASES[key]


def valid_address(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        return bool(_HOSTNAME.match(value)) and not value.replace(".", "").isdigit()


def _split_port(address: str) -> tuple[str, int | None]:
    """``10.0.0.1:2222`` / ``[2001:db8::1]:2222`` -> (address, port)."""
    m = re.fullmatch(r"\[([^\]]+)\](?::(\d+))?", address)
    if m:
        return m.group(1), int(m.group(2)) if m.group(2) else None
    if address.count(":") == 1:
        host, _, port = address.partition(":")
        if port.isdigit():
            return host, int(port)
    return address, None


def parse_txt(text: str, source: str = "<txt>") -> list[InventoryRecord]:
    records: list[InventoryRecord] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.replace(",", " ").split()
        where = f"{source}:{lineno}"
        if len(parts) == 1:
            addr, port = _split_port(parts[0])
            records.append(InventoryRecord(addr, addr, None, port, where))
        elif len(parts) in (2, 3):
            addr, port = _split_port(parts[1])
            records.append(InventoryRecord(parts[0], addr, parts[2] if len(parts) == 3 else None,
                                           port, where))
        else:
            raise TestbedError(f"{where}: expected 'address' or 'name address [platform]'")
    return records


def parse_csv(text: str, source: str = "<csv>") -> list[InventoryRecord]:
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise TestbedError(f"{source}: empty CSV")
    cols = {c.strip().lower(): c for c in reader.fieldnames if c}

    def pick(options: Sequence[str]) -> str | None:
        return next((cols[o] for o in options if o in cols), None)

    addr_col, name_col, os_col = pick(_ADDR_COLUMNS), pick(_NAME_COLUMNS), pick(_OS_COLUMNS)
    port_col = pick(("port",))
    if addr_col is None and name_col is None:
        raise TestbedError(f"{source}: CSV needs an 'ip' or 'hostname' column "
                           f"(found: {', '.join(reader.fieldnames)})")
    records: list[InventoryRecord] = []
    for lineno, row in enumerate(reader, 2):
        where = f"{source}:{lineno}"
        name = (row.get(name_col) or "").strip() if name_col else ""
        addr = (row.get(addr_col) or "").strip() if addr_col else ""
        if not name and not addr:
            continue
        if not addr and "access" in cols:
            continue  # a netfish discovery inventory: this device has no known address
        port_text = (row.get(port_col) or "").strip() if port_col else ""
        if port_text and not port_text.isdigit():
            raise TestbedError(f"{where}: invalid port {port_text!r}")
        records.append(InventoryRecord(
            name or addr, addr or name,
            ((row.get(os_col) or "").strip() or None) if os_col else None,
            int(port_text) if port_text else None, where))
    return records


def validate(records: Iterable[InventoryRecord], *, platform: str | None = None,
             require_platform: bool = True) -> list[InventoryRecord]:
    """Normalize platforms and report every invalid record at once."""
    problems: list[str] = []
    out: list[InventoryRecord] = []
    names: dict[str, str] = {}
    addrs: dict[tuple[str, int | None], str] = {}
    for rec in records:
        plat = rec.platform if rec.platform and rec.platform.strip().lower() not in \
            AUTO_PLATFORMS else None
        if not plat and platform and platform.strip().lower() not in AUTO_PLATFORMS:
            plat = platform
        if plat:
            try:
                plat = normalize_platform(plat)
            except TestbedError as exc:
                problems.append(f"{rec.source}: {exc}")
                continue
        elif require_platform:
            problems.append(f"{rec.source}: no platform for {rec.name!r}; add a platform "
                            "column or use --platform")
            continue
        if not valid_address(rec.address):
            problems.append(f"{rec.source}: invalid IP address or hostname {rec.address!r}")
            continue
        if rec.port is not None and not 0 < rec.port < 65536:
            problems.append(f"{rec.source}: invalid port {rec.port}")
            continue
        key = rec.name.lower()
        if key in names:
            problems.append(f"{rec.source}: duplicate device {rec.name!r} (first at {names[key]})")
            continue
        akey = (rec.address.lower(), rec.port)
        if akey in addrs:
            problems.append(f"{rec.source}: duplicate address {rec.address!r} "
                            f"(first at {addrs[akey]})")
            continue
        names[key] = rec.source
        addrs[akey] = rec.source
        out.append(InventoryRecord(rec.name, rec.address, plat, rec.port, rec.source))
    if problems:
        raise TestbedError("invalid inventory:\n  " + "\n  ".join(problems))
    if not out:
        raise TestbedError("the inventory has no devices")
    return out


def _excel_as_csv(path: Path) -> str:
    """The inventory sheet of a workbook ("Device Inventory", else the first one)."""
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise TestbedError(f"{path}: reading Excel inventories needs openpyxl "
                           "(pip install netfish[excel])") from exc
    try:
        book = load_workbook(path, read_only=True, data_only=True)
    except Exception as exc:  # openpyxl raises many types for a damaged file
        raise TestbedError(f"{path}: cannot read the workbook: {exc}") from exc
    try:
        sheet = book["Device Inventory"] if "Device Inventory" in book.sheetnames else \
            book.worksheets[0]
        rows = [["" if c is None else str(c).strip() for c in row]
                for row in sheet.iter_rows(values_only=True)]
    finally:
        book.close()
    known = {*_ADDR_COLUMNS, *_NAME_COLUMNS}
    for i, row in enumerate(rows[:20]):  # the table may start below a title
        header = [c.lower().replace(" ", "_") for c in row]
        if known & set(header):
            buf = io.StringIO()
            writer = csv.writer(buf, lineterminator="\n")
            writer.writerow(header)
            writer.writerows(rows[i + 1:])
            return buf.getvalue()
    raise TestbedError(f"{path}: no header row with an 'ip' or 'hostname' column in the first "
                       f"20 rows of {sheet.title!r}")


def read_records(path: str | Path) -> list[InventoryRecord]:
    p = Path(path)
    if not p.is_file():
        raise TestbedError(f"inventory file not found: {p}")
    if p.suffix.lower() in (".xlsx", ".xlsm"):
        return parse_csv(_excel_as_csv(p), p.name)
    text = p.read_text(encoding="utf-8-sig")
    if p.suffix.lower() == ".csv":
        return parse_csv(text, p.name)
    return parse_txt(text, p.name)


def build_testbed(
    records: Sequence[InventoryRecord],
    *,
    username: str | None,
    password: str | None,
    enable_password: str | None = None,
    backend: str = "netmiko",
    settings: dict[str, Any] | None = None,
    name: str = "inventory",
    credentials: Mapping[str, Mapping[str, Any]] | None = None,
) -> Testbed:
    """Turn validated records into an in-memory testbed.

    ``credentials``: per-device credentials (device name -> username / password /
    enable_password); the other devices use ``username`` and ``password``.

    Secrets are wrapped in :class:`~pydantic.SecretStr`; they are never written
    to disk by netfish.
    """
    cred: dict[str, Any] = {}
    if username:
        cred["username"] = username
    if password:
        cred["password"] = SecretStr(password)
    if enable_password:
        cred["enable_password"] = SecretStr(enable_password)
    devices: dict[str, Any] = {}
    for rec in records:
        conn: dict[str, Any] = {"protocol": "ssh", "ip": rec.address, "backend": backend,
                                "settings": dict(settings or {})}
        if rec.port:
            conn["port"] = rec.port
        # never assume a platform: undiscovered devices are "unknown" until resolved
        devices[rec.name] = {"os": rec.platform or "unknown", "connections": {"cli": conn}}
        own = {k: v for k, v in ((credentials or {}).get(rec.name) or {}).items() if v}
        if own:
            devices[rec.name]["credentials"] = {"default": own}
    return load_testbed({"testbed": {"name": name, "credentials": {"default": cred}},
                         "devices": devices})


def supported_platforms() -> list[str]:
    return sorted(set(PLATFORM_ALIASES.values()) & set(OS_TO_NETMIKO))


__all__ = [
    "AUTO_PLATFORMS",
    "InventoryRecord",
    "build_testbed",
    "normalize_platform",
    "parse_csv",
    "parse_txt",
    "read_records",
    "supported_platforms",
    "valid_address",
    "validate",
]

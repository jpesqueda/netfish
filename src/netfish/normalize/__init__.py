"""Value normalization shared by every parser backend (0.3.2).

Parsers disagree about spelling: NTC Templates returns ``Gi1/0/1`` and
``aabb.cc00.0100``, a Genie-derived parser ``GigabitEthernet1/0/1`` and
``aa:bb:cc:00:01:00``. Netfish compares *normalized* values, so the same object
gets the same key whatever backend parsed it. The functions here are pure and
conservative:

* a value that cannot be recognized is returned unchanged (never guessed);
* ``None`` stays ``None``: a missing value is never turned into ``0``, ``False``
  or ``""`` (and ``0`` / ``False`` / ``""`` are never turned into ``None``).

:data:`NORMALIZATION_VERSION` is recorded with every normalized result; bump it
when a function changes its output, so snapshots normalized by different
versions are not compared silently.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Callable
from typing import Any

NORMALIZATION_VERSION = "1"

# --------------------------------------------------------------------------- #
# Interfaces
# --------------------------------------------------------------------------- #
#: abbreviation (lower case) -> canonical IOS / IOS-XE / NX-OS name. Longest first
#: when matching, so ``Twe`` wins over ``Tw`` and ``Fo`` is not read as ``F``.
INTERFACE_NAMES: dict[str, str] = {
    "fa": "FastEthernet", "fastethernet": "FastEthernet",
    "gi": "GigabitEthernet", "gig": "GigabitEthernet", "ge": "GigabitEthernet",
    "gigabitethernet": "GigabitEthernet",
    "te": "TenGigabitEthernet", "ten": "TenGigabitEthernet", "tengig": "TenGigabitEthernet",
    "tengigabitethernet": "TenGigabitEthernet",
    "tw": "TwoGigabitEthernet", "twogigabitethernet": "TwoGigabitEthernet",
    "fi": "FiveGigabitEthernet", "fivegigabitethernet": "FiveGigabitEthernet",
    "twe": "TwentyFiveGigE", "twentyfivegige": "TwentyFiveGigE",
    "twentyfivegigabitethernet": "TwentyFiveGigE",
    "fo": "FortyGigabitEthernet", "fortygigabitethernet": "FortyGigabitEthernet",
    "hu": "HundredGigE", "hundredgige": "HundredGigE",
    "hundredgigabitethernet": "HundredGigE",
    "fou": "FourHundredGigE", "fourhundredgige": "FourHundredGigE",
    "eth": "Ethernet", "et": "Ethernet", "ethernet": "Ethernet",
    "po": "Port-channel", "port-channel": "Port-channel", "portchannel": "Port-channel",
    "vl": "Vlan", "vlan": "Vlan",
    "lo": "Loopback", "loopback": "Loopback",
    "tu": "Tunnel", "tunnel": "Tunnel",
    "mgmt": "mgmt", "ap": "AppGigabitEthernet", "appgigabitethernet": "AppGigabitEthernet",
    "se": "Serial", "serial": "Serial",
    "nve": "nve", "bdi": "BDI", "nu": "Null", "null": "Null",
}
_INTF = re.compile(r"^(?P<prefix>[A-Za-z][A-Za-z-]*?)\s*(?P<rest>\d[\d/:.]*(?:\.\d+)?)$")


def interface_name(value: Any) -> Any:
    """``Gi1/0/1`` -> ``GigabitEthernet1/0/1``; unknown prefixes are kept as given."""
    if not isinstance(value, str):
        return value
    text = value.strip()
    m = _INTF.match(text)
    if not m:
        return text
    prefix = m.group("prefix").lower()
    full = INTERFACE_NAMES.get(prefix)
    if full is None:
        return text
    return f"{full}{m.group('rest')}"


# --------------------------------------------------------------------------- #
# Addresses and identifiers
# --------------------------------------------------------------------------- #
_HEX = re.compile(r"[0-9a-fA-F]")


def mac_address(value: Any) -> Any:
    """Any MAC notation (``aabb.cc00.0100``, ``AA-BB-...``, ``aa:bb:...``) ->
    ``aa:bb:cc:00:01:00``. Values without exactly 12 hex digits are kept."""
    if not isinstance(value, str):
        return value
    text = value.strip()
    if not re.fullmatch(r"[0-9a-fA-F.:\-]+", text):
        return text
    digits = "".join(_HEX.findall(text)).lower()
    if len(digits) != 12:
        return text
    return ":".join(digits[i:i + 2] for i in range(0, 12, 2))


def ip_address(value: Any) -> Any:
    """Canonical IPv4/IPv6 address or prefix (``2001:DB8::0001`` -> ``2001:db8::1``)."""
    if not isinstance(value, str):
        return value
    text = value.strip()
    try:
        if "/" in text:
            return str(ipaddress.ip_interface(text))
        return str(ipaddress.ip_address(text))
    except ValueError:
        return text


def vlan_id(value: Any) -> Any:
    """``"VLAN0100"``, ``"100"``, ``100`` -> ``100``; anything else unchanged."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        m = re.fullmatch(r"\s*(?:vlan\s*0*)?(\d{1,4})\s*", value, re.IGNORECASE)
        if m:
            return int(m.group(1))
    return value


# --------------------------------------------------------------------------- #
# States and booleans
# --------------------------------------------------------------------------- #
_TRUE = {"true", "yes", "y", "enabled", "enable", "on", "1"}
_FALSE = {"false", "no", "n", "disabled", "disable", "off", "0"}


def boolean(value: Any) -> Any:
    """Common yes/no spellings -> bool; anything else unchanged (never None)."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        low = value.strip().lower()
        if low in _TRUE:
            return True
        if low in _FALSE:
            return False
    return value


_STATE_MAP = {
    "connected": "up", "up": "up", "notconnect": "down", "notconnected": "down",
    "down": "down", "disabled": "disabled", "err-disabled": "err-disabled",
    "errdisabled": "err-disabled", "administratively down": "admin-down",
    "admin down": "admin-down", "admin-down": "admin-down", "deleted": "deleted",
    "inactive": "inactive", "monitoring": "monitoring", "sfpabsent": "down",
    "suspended": "suspended", "lower layer down": "down",
}


def oper_state(value: Any) -> Any:
    """Operational state spellings -> ``up`` / ``down`` / ``admin-down`` / ...;
    unknown words are only lower-cased."""
    if not isinstance(value, str):
        return value
    low = " ".join(value.strip().lower().split())
    return _STATE_MAP.get(low, low)


def lower(value: Any) -> Any:
    return value.strip().lower() if isinstance(value, str) else value


def text(value: Any) -> Any:
    return " ".join(value.split()) if isinstance(value, str) else value


# --------------------------------------------------------------------------- #
# Numbers and units
# --------------------------------------------------------------------------- #
def number(value: Any) -> Any:
    """``"1,234"`` -> ``1234``, ``"12.5"`` -> ``12.5``; non numbers unchanged."""
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        t = value.strip().replace(",", "")
        if re.fullmatch(r"[-+]?\d+", t):
            return int(t)
        if re.fullmatch(r"[-+]?\d*\.\d+(?:[eE][-+]?\d+)?|[-+]?\d+[eE][-+]?\d+", t):
            return float(t)
    return value


_SPEED = re.compile(r"^\s*(?:a-)?(?P<n>\d+(?:\.\d+)?)\s*(?P<u>[kmgt]?)(?:b(?:ps|/s|it/s)?)?\s*$",
                    re.IGNORECASE)
_SPEED_FACTOR = {"": 1, "k": 0.001, "m": 1, "g": 1000, "t": 1_000_000}


def speed_mbps(value: Any) -> Any:
    """``"1000"``, ``"a-1000"``, ``"1G"``, ``"10Gb/s"``, ``"100Mbps"`` -> Mb/s (int when exact).

    ``auto`` and other words are kept as text: an unknown speed is not a number.
    A plain number is read as Mb/s (the IOS ``show interfaces status`` unit)."""
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return value
    if not isinstance(value, str):
        return value
    m = _SPEED.match(value)
    if not m:
        return value.strip().lower()
    n = float(m.group("n")) * _SPEED_FACTOR[m.group("u").lower()]
    return int(n) if n == int(n) else n


_MEM = re.compile(r"^\s*(?P<n>\d+(?:\.\d+)?)\s*(?P<u>[kmgt]?)(?:i?b(?:ytes)?)?\s*$",
                  re.IGNORECASE)
_MEM_FACTOR = {"": 1, "k": 1024, "m": 1024 ** 2, "g": 1024 ** 3, "t": 1024 ** 4}


def memory_bytes(value: Any) -> Any:
    """``"512K"``, ``"1.5 GB"`` -> bytes (binary multiples); numbers unchanged."""
    if isinstance(value, bool) or value is None or isinstance(value, (int, float)):
        return value
    if not isinstance(value, str):
        return value
    m = _MEM.match(value)
    if not m:
        return value
    return int(float(m.group("n")) * _MEM_FACTOR[m.group("u").lower()])


def temperature_c(value: Any) -> Any:
    """``"41 Celsius"``, ``"41C"``, ``"105.8 F"`` -> degrees Celsius."""
    if isinstance(value, bool) or value is None or isinstance(value, (int, float)):
        return value
    if not isinstance(value, str):
        return value
    m = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)\s*(?:°)?\s*(c|celsius|f|fahrenheit)?\s*", value,
                     re.IGNORECASE)
    if not m:
        return value
    n = float(m.group(1))
    if (m.group(2) or "c").lower().startswith("f"):
        n = round((n - 32) * 5 / 9, 1)
    return int(n) if n == int(n) else n


_DUR = re.compile(r"(\d+)\s*(y|w|d|h|m(?!s)|s)", re.IGNORECASE)
_DUR_S = {"y": 365 * 86400, "w": 7 * 86400, "d": 86400, "h": 3600, "m": 60, "s": 1}
_WORDS = re.compile(r"(\d+)\s*(year|week|day|hour|minute|second)s?", re.IGNORECASE)
_WORD_S = {"year": 365 * 86400, "week": 7 * 86400, "day": 86400, "hour": 3600, "minute": 60,
           "second": 1}


def duration_seconds(value: Any) -> Any:
    """Cisco durations -> seconds: ``"3w2d"``, ``"1d02h"``, ``"00:07:00"``,
    ``"12 weeks, 3 days, 4 hours"``. ``never`` and unknown text unchanged."""
    if isinstance(value, bool) or value is None or isinstance(value, (int, float)):
        return value
    if not isinstance(value, str):
        return value
    t = value.strip()
    m = re.fullmatch(r"(\d+):(\d{2}):(\d{2})", t)
    if m:
        h, mi, s = (int(x) for x in m.groups())
        return h * 3600 + mi * 60 + s
    words = _WORDS.findall(t)
    if words:
        return sum(int(n) * _WORD_S[u.lower()] for n, u in words)
    if re.fullmatch(r"(?:\d+\s*[ywdhms]\s*)+", t, re.IGNORECASE):
        return sum(int(n) * _DUR_S[u.lower()] for n, u in _DUR.findall(t))
    return value


# --------------------------------------------------------------------------- #
# VRF, admin status, duplex, MTU, power, optics, timestamps (0.3.2)
# --------------------------------------------------------------------------- #
_GLOBAL_VRF = {"default", "global", "(default)", "<not set>", "-"}


def vrf_name(value: Any) -> Any:
    """``"default"``, ``"Global"``, ``""`` (no VRF column) -> ``"default"``;
    other VRF names are kept as given (they are case sensitive)."""
    if not isinstance(value, str):
        return value
    t = value.strip()
    return "default" if t == "" or t.lower() in _GLOBAL_VRF else t


_ADMIN = {"up": "up", "enabled": "up", "enable": "up", "no shutdown": "up",
          "down": "down", "administratively down": "down", "admin down": "down",
          "admin-down": "down", "disabled": "down", "disable": "down", "shutdown": "down"}


def admin_status(value: Any) -> Any:
    """Administrative status -> ``up`` / ``down``; anything else unchanged."""
    if not isinstance(value, str):
        return value
    return _ADMIN.get(" ".join(value.strip().lower().split()), value)


_DUPLEX = {"full": "full", "a-full": "full", "full-duplex": "full", "fdx": "full",
           "half": "half", "a-half": "half", "half-duplex": "half", "hdx": "half",
           "auto": "auto", "a-auto": "auto"}


def duplex(value: Any) -> Any:
    """``"a-full"``, ``"Full-duplex"`` -> ``full``; ``auto`` kept; unknown unchanged."""
    if not isinstance(value, str):
        return value
    return _DUPLEX.get(value.strip().lower(), value)


def mtu(value: Any) -> Any:
    """``"1500"``, ``"MTU 9216 bytes"``, ``1500`` -> int bytes; unknown unchanged."""
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        m = re.fullmatch(r"(?:mtu\s*)?(\d+)(?:\s*bytes?)?", value.strip(), re.IGNORECASE)
        if m:
            return int(m.group(1))
    return value


def power_watts(value: Any) -> Any:
    """``"15.4W"``, ``"15.4 watts"``, ``"350 mW"`` -> watts (float); unknown unchanged."""
    if isinstance(value, bool) or value is None or isinstance(value, (int, float)):
        return value
    if not isinstance(value, str):
        return value
    m = re.fullmatch(r"(-?\d+(?:\.\d+)?)\s*(mw|w|watts?)?", value.strip(), re.IGNORECASE)
    if not m:
        return value
    n = float(m.group(1))
    return n / 1000 if (m.group(2) or "").lower() == "mw" else n


def optical_dbm(value: Any) -> Any:
    """``"-2.3 dBm"``, ``"-2.3"`` -> float dBm. ``N/A``, ``"--"`` and unknown text are
    returned unchanged: a missing optical reading is never turned into 0 dBm."""
    if isinstance(value, bool) or value is None or isinstance(value, (int, float)):
        return value
    if not isinstance(value, str):
        return value
    m = re.fullmatch(r"([-+]?\d+(?:\.\d+)?)\s*(?:dbm)?", value.strip(), re.IGNORECASE)
    return float(m.group(1)) if m else value


_TS_FORMATS = ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%d %H:%M:%S%z", "%Y-%m-%dT%H:%M:%S",
               "%Y-%m-%d %H:%M:%S", "%b %d %Y %H:%M:%S", "%a %b %d %Y %H:%M:%S",
               "%H:%M:%S.%f %Z %a %b %d %Y", "%H:%M:%S %Z %a %b %d %Y")


def timestamp_iso(value: Any) -> Any:
    """Absolute timestamps (``"2026-01-02 03:04:05"``, IOS ``show clock``
    ``"*10:11:12.345 UTC Mon Jan 5 2026"``) -> ISO 8601 text. The time zone is
    kept only when the text states a numeric offset or UTC; relative times
    (``"00:01:02"``, ``"3w2d"``) and unknown text are unchanged."""
    from datetime import datetime, timezone

    if not isinstance(value, str):
        return value
    t = value.strip().lstrip("*.").strip()
    utc = bool(re.search(r"\b(UTC|GMT)\b", t))
    for fmt in _TS_FORMATS:
        try:
            dt = datetime.strptime(t.replace("Z", "+0000") if t.endswith("Z") else t, fmt)
        except ValueError:
            continue
        if dt.tzinfo is None and utc:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.isoformat()
    return value


NORMALIZERS: dict[str, Callable[[Any], Any]] = {
    "interface": interface_name, "mac": mac_address, "ip": ip_address, "vlan": vlan_id,
    "bool": boolean, "state": oper_state, "lower": lower, "text": text, "number": number,
    "speed_mbps": speed_mbps, "memory_bytes": memory_bytes, "temperature_c": temperature_c,
    "duration_s": duration_seconds, "vrf": vrf_name, "admin": admin_status,
    "duplex": duplex, "mtu": mtu, "power_w": power_watts, "dbm": optical_dbm,
    "timestamp": timestamp_iso, "raw": lambda v: v,
}


def normalizer(name: str) -> Callable[[Any], Any]:
    try:
        return NORMALIZERS[name]
    except KeyError as exc:
        raise ValueError(f"unknown normalizer {name!r}; use {', '.join(sorted(NORMALIZERS))}"
                         ) from exc


__all__ = ["INTERFACE_NAMES", "NORMALIZATION_VERSION", "NORMALIZERS", "admin_status",
           "boolean", "duplex", "duration_seconds", "interface_name", "ip_address", "lower",
           "mac_address", "memory_bytes", "mtu", "normalizer", "number", "oper_state",
           "optical_dbm", "power_watts", "speed_mbps", "temperature_c", "text",
           "timestamp_iso", "vlan_id", "vrf_name"]

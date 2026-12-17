"""Inventory and testbed generation from discovery results.

::

    Discovery/
    ├── Inventory.csv       # reusable with: netfish pre -hf Discovery/Inventory.csv -u admin
    ├── Inventory.json      # full results: identity with provenance, discovery evidence
    ├── Capabilities.json   # device -> capability -> state / level / evidence
    ├── testbed.yaml        # credentials as %ENV{} / %KEYRING{} / %ASK{} markers only
    ├── RAW/<device>/*.txt  # identification outputs (secrets redacted)
    └── discovery.log

No password is ever written: the generated testbed references a secret source.
"""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal

import yaml

from ..assurance.storage import safe_name
from ..connectors.mock import command_to_filename
from ..redaction import redact
from .models import DiscoveryResult
from .platforms import vendor_for_platform

SecretSource = Literal["env", "keyring", "ask"]
SECRET_SOURCES: tuple[str, ...] = ("env", "keyring", "ask")

CSV_COLUMNS = ("hostname", "ip", "port", "vendor", "platform", "model", "family", "version",
               "serial", "driver", "method", "status", "confidence")


def device_names(results: Sequence[DiscoveryResult]) -> dict[int, str]:
    """index -> device name: the discovered hostname when the inventory only had an
    address, unless two devices report the same hostname (then ``hostname_<address>``),
    so no device ever overwrites another one."""
    wanted: dict[int, str] = {}
    for i, r in enumerate(results):
        host = r.identity.hostname if r.identity else None
        wanted[i] = host if host and r.name == r.host else r.name
    counts: dict[str, int] = {}
    for name in wanted.values():
        counts[name.lower()] = counts.get(name.lower(), 0) + 1
    out: dict[int, str] = {}
    for i, name in wanted.items():
        r = results[i]
        out[i] = name if counts[name.lower()] == 1 or name == r.host else f"{name}_{r.host}"
    used: dict[str, int] = {}
    for i, name in out.items():  # last resort: still unique
        key = name.lower()
        used[key] = used.get(key, 0) + 1
        if used[key] > 1:
            out[i] = f"{name}_{used[key]}"
    return out


def _row(r: DiscoveryResult, name: str | None = None) -> dict[str, Any]:
    ident = r.identity
    return {
        "hostname": name or r.name,
        "ip": r.host,
        "port": r.port or "",
        "vendor": (ident.vendor if ident else None) or vendor_for_platform(r.platform) or "",
        "platform": r.platform if r.ok else "",
        "model": (ident.model if ident else None) or "",
        "family": (ident.family if ident else None) or "",
        "version": (ident.software_version if ident else None) or "",
        "serial": (ident.serial_number if ident else None) or "",
        "driver": r.driver or "",
        "method": r.method or "",
        "status": r.status.value,
        "confidence": r.confidence.value,
    }


def inventory_csv(results: Sequence[DiscoveryResult]) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_COLUMNS, lineterminator="\n")
    writer.writeheader()
    names = device_names(results)
    for i, r in enumerate(results):
        writer.writerow(_row(r, names[i]))
    return buf.getvalue()


def _secret(source: SecretSource, username: str | None) -> str:
    if source == "env":
        return "%ENV{NETFISH_PASSWORD}"
    if source == "keyring":
        return f"%KEYRING{{netfish:{username or 'admin'}}}"
    return "%ASK{}"


def testbed_yaml(results: Sequence[DiscoveryResult], *, username: str | None,
                 secret_source: SecretSource = "env", name: str = "discovered",
                 backend: str = "netmiko") -> str:
    """A testbed for the devices discovered successfully. No secret values."""
    if secret_source not in SECRET_SOURCES:
        raise ValueError(f"secret_source must be one of {', '.join(SECRET_SOURCES)}")
    devices: dict[str, Any] = {}
    names = device_names(results)
    for i, r in enumerate(results):
        if not r.ok or r.platform is None:
            continue
        conn: dict[str, Any] = {"protocol": "ssh", "ip": r.host, "backend": backend}
        if r.port:
            conn["port"] = r.port
        spec: dict[str, Any] = {"os": r.platform, "connections": {"cli": conn}}
        if r.identity is not None:
            custom = {k: v for k, v in (("model", r.identity.model),
                                        ("family", r.identity.family),
                                        ("serial_number", r.identity.serial_number),
                                        ("software_version", r.identity.software_version))
                      if v}
            if custom:
                spec["custom"] = custom
            if r.identity.family:
                spec["platform"] = r.identity.family
        devices[names[i]] = spec
    data = {"testbed": {"name": name, "credentials": {"default": {
        "username": username or "%ENV{NETFISH_USERNAME}",
        "password": _secret(secret_source, username)}}},
        "devices": devices}
    header = ("# Generated by netfish discover. Credentials are references, never values:\n"
              f"# password source: {secret_source}\n")
    return header + str(yaml.safe_dump(data, sort_keys=False))


def write_discovery(results: Sequence[DiscoveryResult], out_dir: Path, *,
                    username: str | None, secret_source: SecretSource = "env",
                    save_raw: bool = True) -> dict[str, Path]:
    """Write the discovery outputs to ``out_dir``; returns name -> path."""
    out_dir.mkdir(parents=True, exist_ok=True)
    files: dict[str, Path] = {}

    def write(name: str, text: str) -> None:
        path = out_dir / name
        with path.open("w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        files[name] = path

    write("Inventory.csv", inventory_csv(results))
    write("Inventory.json", json.dumps([r.to_dict() for r in results], indent=2,
                                       ensure_ascii=False))
    names = device_names(results)
    write("Capabilities.json", json.dumps(
        {names[i]: {"platform": r.platform, "address": r.host,
                    "capabilities": r.capabilities} for i, r in enumerate(results)},
        indent=2, ensure_ascii=False))
    write("testbed.yaml", testbed_yaml(results, username=username,
                                       secret_source=secret_source))
    if save_raw:
        for i, r in enumerate(results):
            if not r.raw:
                continue
            ddir = out_dir / "RAW" / safe_name(names[i])
            ddir.mkdir(parents=True, exist_ok=True)
            for cmd, text in r.raw.items():
                with (ddir / command_to_filename(cmd)).open("w", encoding="utf-8",
                                                            newline="") as fh:
                    fh.write(redact(text))
        files["RAW"] = out_dir / "RAW"
    return files


__all__ = ["CSV_COLUMNS", "SECRET_SOURCES", "SecretSource", "device_names", "inventory_csv",
           "testbed_yaml", "write_discovery"]

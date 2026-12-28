"""Discovery commands of the CLI: ``netfish discover`` and ``netfish inventory``.

::

    netfish discover -hf hosts.txt -u admin [-o Discovery] [--refresh | --no-cache]
    netfish discover -ho 192.0.2.10 -u admin
    netfish inventory list | show HOST | clear-cache

Also provides :func:`resolve_devices`, used by ``pre``/``post`` to detect the
platform of devices that do not declare one.
"""

from __future__ import annotations

import argparse
import logging
import os
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import timedelta
from pathlib import Path
from typing import Any

from .exceptions import TestbedError
from .status import CaptureStatus, ExitCode

log = logging.getLogger("netfish.cli")

_DISCOVERY_TO_CAPTURE = {
    "AUTHENTICATION_ERROR": CaptureStatus.AUTHENTICATION_ERROR,
    "CONNECTION_ERROR": CaptureStatus.CONNECTION_ERROR,
    "TIMEOUT": CaptureStatus.TIMEOUT,
}


def cache_args(p: argparse.ArgumentParser, *, discover: bool = False) -> None:
    g = p.add_argument_group("discovery cache")
    g.add_argument("--refresh", action="store_true",
                   help="Detect platforms again instead of using the discovery cache")
    g.add_argument("--no-cache", action="store_true",
                   help="Neither read nor write the discovery cache")
    g.add_argument("--cache-file", type=Path,
                   help="Discovery cache file (default: ~/.netfish/discovery-cache.json or "
                        "$NETFISH_CACHE_DIR)")
    if discover:
        g.add_argument("--ttl-days", type=float, default=7.0,
                       help="Days a cache entry stays valid (default: 7)")


def add_parsers(sub: Any) -> None:
    from .discovery.export import SECRET_SOURCES

    d = sub.add_parser(
        "discover", help="Identify devices: platform, model, version, capabilities",
        description="Detect the platform of each device (Netmiko SSHDetect verified with the "
                    "device's own output), collect its identity and capabilities with "
                    "read-only commands, and write a reusable inventory and testbed.")
    src = d.add_argument_group("devices (one of)")
    src.add_argument("-ho", "--host", action="append", default=[], metavar="HOST",
                     help="Device address; repeat or separate with commas")
    src.add_argument("-hf", "--host-file", type=Path, help="TXT or CSV inventory")
    src.add_argument("-t", "--testbed", type=Path, help="Testbed YAML (os: auto to detect)")
    d.add_argument("-d", "--devices", nargs="*", default=[], help="Only these devices")
    d.add_argument("--platform", help="Skip detection: use this platform for every device "
                                      "without one (identity is still collected)")
    cred = d.add_argument_group("credentials")
    cred.add_argument("-u", "--username", help="Username (inventory files and --host)")
    cred.add_argument("-p", "--password", help="Password (prefer the prompt or "
                                                "$NETFISH_PASSWORD)")
    cred.add_argument("--allow-plaintext", action="store_true",
                      help="Allow plain-text passwords in the testbed (lab only)")
    out = d.add_argument_group("output")
    out.add_argument("-o", "--output", type=Path, default=Path("Discovery"),
                     help="Output directory (default: Discovery)")
    out.add_argument("--secret-source", choices=SECRET_SOURCES, default="env",
                     help="How the generated testbed references the password: "
                          "%%ENV{NETFISH_PASSWORD} (default), %%KEYRING{netfish:USER} or %%ASK{}")
    out.add_argument("--no-raw", action="store_true",
                     help="Do not save the identification outputs under RAW/")
    run = d.add_argument_group("execution")
    run.add_argument("-w", "--workers", type=_positive, default=20,
                     help="Devices in parallel (default: 20)")
    run.add_argument("--conn-timeout", type=_positive, default=30,
                     help="Connection timeout in seconds (default: 30)")
    run.add_argument("--no-capabilities", action="store_true",
                     help="Do not run the capability detection commands")
    run.add_argument("--ssh-banner", action="store_true",
                     help="Also read the SSH server banner as a vendor hint")
    cache_args(d, discover=True)

    inv = sub.add_parser("inventory", help="Saved discovery inventory (cache)",
                         description="Show or clear the discovery cache. No credentials are "
                                     "stored in it.")
    isub = inv.add_subparsers(dest="inventory_cmd", required=True)
    for name, text in (("list", "List cached devices"), ("show", "Show one cached device"),
                       ("clear-cache", "Delete every cached entry")):
        sp = isub.add_parser(name, help=text)
        sp.add_argument("--cache-file", type=Path, help="Discovery cache file")
        if name == "show":
            sp.add_argument("host", help="Address (optionally address:port)")
        if name == "clear-cache":
            sp.add_argument("--yes", "-y", action="store_true",
                            help="Do not ask for confirmation")


def _positive(value: str) -> int:
    from .cli_activity import _positive as pos

    return pos(value)


def _cache(args: argparse.Namespace, ttl_days: float | None = None) -> Any:
    from .discovery import DiscoveryCache

    if getattr(args, "no_cache", False):
        return None
    ttl = timedelta(days=ttl_days if ttl_days is not None else
                    getattr(args, "ttl_days", 7.0) or 7.0)
    return DiscoveryCache(getattr(args, "cache_file", None), ttl=ttl)


def _targets(devices: Sequence[Any]) -> list[Any]:
    from .discovery import Target

    out = []
    for dev in devices:
        conn = next(iter(dev.connections.values()), None)
        out.append(Target(dev.name, (conn.address if conn else None) or dev.name,
                          conn.port if conn else None, device=dev,
                          source=f"device {dev.name}"))
    return out


def _credentials(devices: Sequence[Any], username: str | None, password: str | None) -> Any:
    from .discovery import Credentials

    own = any((getattr(getattr(d, "spec", None), "credentials", None) or {}).get("default")
              for d in devices)
    if (username or password) and not own:
        return Credentials(username, password, os.environ.get("NETFISH_ENABLE_PASSWORD"))
    for dev in devices:  # testbed: the default credential of the first device
        cred = dev._credentials("default") if hasattr(dev, "_credentials") else {}
        if cred:
            from .testbed import reveal

            return Credentials(cred.get("username"), reveal(cred.get("password")),
                               reveal(cred.get("enable_password")))
    return Credentials()


def _by_credential(devices: Sequence[Any]) -> list[list[Any]]:
    """Devices grouped by the credential they use (compared without reading secrets)."""
    groups: dict[str, list[Any]] = {}
    keys: list[Any] = []
    for dev in devices:
        spec = getattr(dev, "spec", None)
        cred = (getattr(spec, "credentials", None) or {}).get("default")
        if cred is not None and cred not in keys:
            keys.append(cred)
        groups.setdefault("shared" if cred is None else str(keys.index(cred)), []).append(dev)
    return list(groups.values())


def _session_factory(conn_timeout: float, settings: Mapping[str, Any] | None = None) -> Any:
    """Like the default factory, but testbed devices are copied (never mutated)."""
    from .device import Device
    from .discovery import default_session_factory

    base = default_session_factory(conn_timeout, settings=settings)

    def factory(target: Any, driver: str | None, creds: Any) -> Any:
        if target.device is not None:
            orig = target.device
            copy = Device(orig.name, orig.spec.model_copy(deep=True), orig.testbed)
            target = type(target)(target.name, target.host, target.port, target.platform,
                                  copy, target.source)
        return base(target, driver, creds)

    return factory


def resolve_devices(devices: Sequence[Any], *, username: str | None, password: str | None,
                    platform: str | None, args: argparse.Namespace, workers: int,
                    conn_timeout: float, pre_platforms: Mapping[str, str] | None = None,
                    detector: Callable[..., Any] | None = None) -> list[Any]:
    """Fill ``Device.os`` for devices whose platform is unknown (``pre``/``post``).

    Devices that cannot be identified keep ``os="unknown"`` and get
    ``discovery_error``: the snapshot records them as ``DETECTION_ERROR`` (or the
    connection/authentication error) and never assumes a platform.
    """
    from .discovery import DiscoveryEngine
    from .inventory import AUTO_PLATFORMS

    pending = [d for d in devices if (d.os or "").lower() in AUTO_PLATFORMS]
    if not pending:
        return list(devices)
    print(f"    Detecting the platform of {len(pending)} device(s)...")
    results: list[Any] = []
    pairs: list[tuple[Any, Any, Any]] = []
    # one engine per credential: a password is never tried on a device it is not for
    for group in _by_credential(pending):
        engine = DiscoveryEngine(
            _credentials(group, username, password), platform=platform, cache=_cache(args),
            use_cache=not getattr(args, "no_cache", False),
            refresh=bool(getattr(args, "refresh", False)), pre_platforms=pre_platforms,
            conn_timeout=conn_timeout, session_factory=_session_factory(conn_timeout),
            detector=detector, capabilities=False, workers=workers)
        found = engine.run(_targets(group), full=False)
        results += found
        pairs += [(d, r, engine) for d, r in zip(group, found, strict=True)]
    for dev, res, engine in pairs:
        dev.discovery = res.summary()
        log.info("%s: discovery %s platform=%s method=%s driver=%s score=%s %s", dev.name,
                 res.status.value, res.platform, res.method, res.driver, res.score,
                 "; ".join(res.warnings))
        if res.ok and res.platform:
            dev.os = res.platform
            dev.spec.os = res.platform
            if res.capabilities:
                dev.capabilities = dict(res.capabilities)
            if res.status.value == "CACHED" and engine.cache is not None:
                entry = engine.cache.get(res.host, res.port)
                if entry is not None:
                    dev.identity = {k: entry.data.get(k) for k in (
                        "hostname", "vendor", "model", "family", "software_version",
                        "serial_number") if entry.data.get(k)}
            if res.ok and engine.cache is not None and res.status.value == "SUCCESS":
                engine.cache.put(res)
        else:
            status = _DISCOVERY_TO_CAPTURE.get(res.status.value, CaptureStatus.DETECTION_ERROR)
            dev.os = "unknown"  # never assume a platform
            dev.discovery_error = (status, f"discovery {res.status.value}: "
                                           f"{res.error or 'platform not identified'}")
    ok = sum(1 for r in results if r.ok)
    print(f"    Platform detection: {ok} identified, {len(results) - ok} failed")
    return list(devices)


# --------------------------------------------------------------------------- #
# netfish discover
# --------------------------------------------------------------------------- #
def dispatch(args: argparse.Namespace) -> int:
    if args.cmd == "inventory":
        return _inventory(args)
    return _discover(args)


def _source_devices(args: argparse.Namespace, password: str | None) -> list[Any]:
    from . import inventory
    from .testbed import load

    sources = sum(bool(x) for x in (args.host, args.host_file, args.testbed))
    if sources != 1:
        raise TestbedError("give exactly one of -ho/--host, -hf/--host-file or -t/--testbed")
    if args.testbed:
        tb = load(args.testbed, allow_plaintext=args.allow_plaintext)
    else:
        if args.host_file:
            records = inventory.read_records(args.host_file)
        else:
            hosts = [h.strip() for item in args.host for h in item.split(",") if h.strip()]
            records = inventory.parse_txt("\n".join(hosts), "--host")
        records = inventory.validate(records, platform=args.platform, require_platform=False)
        if not args.username:
            raise TestbedError("-u/--username is required with an inventory file or --host")
        tb = inventory.build_testbed(records, username=args.username, password=password,
                                     settings={"conn_timeout": args.conn_timeout})
    devices = [tb[n] for n in args.devices] if args.devices else list(tb)
    if not devices:
        raise TestbedError("no devices selected")
    return devices


def run_discovery(args: argparse.Namespace, *, detector: Callable[..., Any] | None = None,
                  session_factory: Any = None,
                  progress: Callable[[Any], None] | None = None) -> tuple[list[Any], list[Any]]:
    """(devices, results) of a discovery run; shared by the CLI and the interactive mode."""
    from .cli_activity import _password
    from .discovery import DiscoveryEngine

    password = _password(args) if (args.host or args.host_file) else None
    devices = _source_devices(args, password)
    targets = _targets(devices)
    for t, dev in zip(targets, devices, strict=True):
        from .inventory import AUTO_PLATFORMS
        if (dev.os or "").lower() not in AUTO_PLATFORMS:
            t.platform = dev.os
    engine = DiscoveryEngine(
        _credentials(devices, args.username, password), platform=args.platform,
        cache=_cache(args), use_cache=not args.no_cache, refresh=args.refresh,
        conn_timeout=args.conn_timeout,
        session_factory=session_factory or _session_factory(args.conn_timeout),
        detector=detector, banner=args.ssh_banner, capabilities=not args.no_capabilities,
        workers=args.workers)
    return devices, engine.run(targets, full=True, progress=progress)


def _discover(args: argparse.Namespace) -> int:
    from .cli_activity import _banner, _hms, _kv
    from .discovery import device_names, write_discovery
    from .logging_setup import activity_log

    out_dir: Path = args.output
    started = time.monotonic()
    _banner("NETFISH DEVICE DISCOVERY")
    done = [0]

    def progress(res: Any) -> None:
        done[0] += 1
        print(f"    [{done[0]}] {res.name:<24} {res.status.value}")

    out_dir.mkdir(parents=True, exist_ok=True)
    with activity_log(out_dir / "discovery.log"):
        devices, results = run_discovery(args, progress=progress)
        files = write_discovery(results, out_dir, username=args.username,
                                secret_source=args.secret_source, save_raw=not args.no_raw)
        for r in results:
            log.info("%s %s: %s platform=%s method=%s driver=%s score=%s alt=%s %s %s",
                     r.name, r.host, r.status.value, r.platform, r.method, r.driver, r.score,
                     r.alternatives, r.error or "", "; ".join(r.warnings))
    print()
    print_table(results)
    ok = sum(1 for r in results if r.ok)
    print()
    _kv([("Devices", len(results)), ("Identified", ok), ("Failed", len(results) - ok),
         ("Inventory", files["Inventory.csv"]), ("Testbed", files["testbed.yaml"]),
         ("Log", out_dir / "discovery.log"), ("Execution time", _hms(time.monotonic() - started))])
    names = device_names(results)
    for i, r in enumerate(results):
        for w in r.warnings:
            print(f"    warning: {names[i]}: {w}")
    if ok == len(results):
        return int(ExitCode.OK)
    return int(ExitCode.COLLECTION_FAILED if ok == 0 else ExitCode.INCOMPLETE)


def print_table(results: Sequence[Any]) -> None:
    from .cli import _table
    from .discovery import device_names
    from .discovery.platforms import display_name

    names = device_names(results)
    rows = []
    for i, r in enumerate(results):
        ident = r.identity
        rows.append((names[i], r.host, display_name(r.platform) if r.ok else "UNKNOWN",
                     (ident.model if ident and ident.model else "UNKNOWN"),
                     (ident.software_version if ident and ident.software_version else "-"),
                     r.method or "-", r.confidence.value, r.status.value))
    _table(("Hostname", "IP", "Platform", "Model", "Version", "Method", "Confidence",
            "Status"), rows)


def _inventory(args: argparse.Namespace) -> int:
    from .cli import _confirm, _table
    from .discovery import DiscoveryCache

    cache = DiscoveryCache(args.cache_file)
    if args.inventory_cmd == "list":
        entries = cache.entries()
        if not entries:
            print(f"discovery cache is empty ({cache.path})")
            return int(ExitCode.OK)
        _table(("Host", "Hostname", "Platform", "Model", "Version", "Serial", "Discovered",
                "Expires", "State"),
               [(f"{e.data.get('host')}:{e.data.get('port')}", str(e.data.get("hostname") or "-"),
                 str(e.platform or "-"), str(e.data.get("model") or "-"),
                 str(e.data.get("software_version") or "-"),
                 str(e.data.get("serial_number") or "-"), str(e.data.get("discovered_at")),
                 str(e.data.get("expires_at")), "expired" if e.expired else "valid")
                for e in entries])
        print(f"\n{len(entries)} entr{'y' if len(entries) == 1 else 'ies'} in {cache.path}")
        return int(ExitCode.OK)
    if args.inventory_cmd == "show":
        import json

        host, _, port = args.host.partition(":")
        entry = cache.get(host, int(port) if port.isdigit() else None, include_expired=True)
        if entry is None:
            raise TestbedError(f"{args.host} is not in the discovery cache ({cache.path})")
        print(json.dumps({**entry.data, "expired": entry.expired}, indent=2, ensure_ascii=False))
        return int(ExitCode.OK)
    import sys

    if not args.yes:
        if not sys.stdin.isatty():
            raise TestbedError("refusing to clear the cache without confirmation: add --yes")
        if not _confirm(f"Delete every entry of {cache.path}?"):
            print("cancelled")
            return int(ExitCode.OK)
    print(f"Removed {cache.clear()} entr(ies) from {cache.path}")
    return int(ExitCode.OK)


__all__ = ["add_parsers", "cache_args", "dispatch", "print_table", "resolve_devices",
           "run_discovery"]

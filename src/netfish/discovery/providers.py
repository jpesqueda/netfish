"""Discovery providers: small, replaceable ways of learning what a device is.

=========================  ===================================================
Provider                   What it does
=========================  ===================================================
``InventoryProvider``      platform written in the inventory or ``--platform``
``SnapshotProvider``       platform recorded in a previous (PRE) snapshot
``CacheProvider``          platform from a valid discovery-cache entry
``SSHFingerprintProvider`` vendor *hint* from the SSH server banner (no login)
``NetmikoDiscoveryProvider`` Netmiko ``SSHDetect`` (logs in, runs show commands)
``CLIPlatformProvider``    the device's own identification output (verification)
=========================  ===================================================

No provider scans networks or tries alternative credentials: every target and
credential comes from the user. SNMP discovery is not implemented in 0.3.0; a
provider for it can be added through the same protocol.
"""

from __future__ import annotations

import contextlib
import logging
import socket
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol, cast

from ..status import CaptureStatus, classify_cli_error, classify_exception
from .fingerprint import FingerprintResult, fingerprint, ssh_banner_hint
from .models import DiscoveryStatus
from .platforms import PLATFORMS, platform_for_driver

if TYPE_CHECKING:
    from .cache import DiscoveryCache

log = logging.getLogger(__name__)


@dataclass
class Target:
    """One device to discover."""

    name: str
    host: str
    port: int | None = None
    #: platform written in the inventory for this device (wins over everything)
    platform: str | None = None
    #: prebuilt netfish Device (testbed source); None for inventory records
    device: Any = None
    source: str = ""


@dataclass
class Credentials:
    username: str | None = None
    password: str | None = field(default=None, repr=False)
    enable_password: str | None = field(default=None, repr=False)

    def __repr__(self) -> str:  # never show secrets
        return f"Credentials(username={self.username!r}, password=***)"


@dataclass
class Answer:
    platform: str | None = None
    driver: str | None = None
    score: int | None = None
    alternatives: dict[str, int] = field(default_factory=dict)
    evidence: list[dict[str, str]] = field(default_factory=list)
    status: DiscoveryStatus | None = None
    error: str | None = None
    hint_vendor: str | None = None


class DiscoveryProvider(Protocol):
    name: str

    def detect(self, target: Target) -> Answer | None: ...


_STATUS = {
    CaptureStatus.AUTHENTICATION_ERROR: DiscoveryStatus.AUTHENTICATION_ERROR,
    CaptureStatus.TIMEOUT: DiscoveryStatus.TIMEOUT,
}


def status_for(exc: BaseException) -> DiscoveryStatus:
    return _STATUS.get(classify_exception(exc, "connect"), DiscoveryStatus.CONNECTION_ERROR)


class InventoryProvider:
    name = "inventory"

    def __init__(self, default_platform: str | None = None) -> None:
        self.default_platform = default_platform

    def detect(self, target: Target) -> Answer | None:
        if target.platform:
            return Answer(target.platform, status=DiscoveryStatus.PROVIDED,
                          evidence=[{"source": "inventory", "detail": target.source}])
        if self.default_platform:
            return Answer(self.default_platform, status=DiscoveryStatus.PROVIDED,
                          evidence=[{"source": "--platform", "detail": self.default_platform}])
        return None


class SnapshotProvider:
    """Reuse platforms recorded in a PRE snapshot (POST keeps the PRE identities)."""

    name = "pre-snapshot"

    def __init__(self, platforms: Mapping[str, str]) -> None:
        self.platforms = dict(platforms)

    def detect(self, target: Target) -> Answer | None:
        plat = self.platforms.get(target.name)
        if not plat or plat not in PLATFORMS:
            return None
        return Answer(plat, status=DiscoveryStatus.PROVIDED,
                      evidence=[{"source": "pre-snapshot", "detail": plat}])


class CacheProvider:
    name = "cache"

    def __init__(self, cache: DiscoveryCache) -> None:
        self.cache = cache

    def detect(self, target: Target) -> Answer | None:
        entry = self.cache.get(target.host, target.port)
        if entry is None or not entry.platform:
            return None
        return Answer(entry.platform, entry.data.get("driver"), entry.data.get("score"),
                      status=DiscoveryStatus.CACHED,
                      evidence=[{"source": "cache",
                                 "detail": f"discovered {entry.data.get('discovered_at')}"}])


class SSHFingerprintProvider:
    """Read the SSH server banner (no authentication). A vendor hint only."""

    name = "ssh-banner"

    def __init__(self, timeout: float = 5.0) -> None:
        self.timeout = timeout

    def detect(self, target: Target) -> Answer | None:
        try:
            with socket.create_connection((target.host, target.port or 22),
                                          timeout=self.timeout) as sock:
                banner = sock.recv(256).decode("ascii", "replace").splitlines()[0]
        except (OSError, IndexError) as exc:
            log.debug("%s: no SSH banner: %s", target.name, exc)
            return None
        vendor, text = ssh_banner_hint(banner)
        return Answer(hint_vendor=vendor, evidence=[{"source": "ssh-banner", "detail": text}])


class NetmikoDiscoveryProvider:
    """Netmiko ``SSHDetect``. Its score ranks candidates; it is not a probability."""

    name = "sshdetect"

    def __init__(self, credentials: Credentials, *, conn_timeout: float = 30,
                 detector: Callable[..., Any] | None = None) -> None:
        self.credentials = credentials
        self.conn_timeout = conn_timeout
        self._detector = detector

    def _factory(self) -> Callable[..., Any] | None:
        if self._detector is not None:
            return self._detector
        try:
            from netmiko import SSHDetect
        except ImportError:
            return None
        return cast("Callable[..., Any]", SSHDetect)

    def detect(self, target: Target) -> Answer | None:
        factory = self._factory()
        if factory is None:
            return Answer(error="netmiko is not installed: pip install 'netfish[netmiko]'")
        params: dict[str, Any] = {"device_type": "autodetect", "host": target.host,
                                  "username": self.credentials.username,
                                  "password": self.credentials.password,
                                  "conn_timeout": self.conn_timeout}
        if target.port:
            params["port"] = target.port
        guesser = None
        try:
            guesser = factory(**params)
            best = guesser.autodetect()
            matches = dict(getattr(guesser, "potential_matches", {}) or {})
        except Exception as exc:
            return Answer(status=status_for(exc), error=f"{type(exc).__name__}: {exc}")
        finally:
            conn = getattr(guesser, "connection", None)
            if conn is not None:
                with contextlib.suppress(Exception):  # cleanup only
                    conn.disconnect()
        if not best:
            return Answer(alternatives={k: int(v) for k, v in matches.items()},
                          error="SSHDetect found no match")
        plat = platform_for_driver(best)
        return Answer(plat, best, int(matches.get(best, 0)) or None,
                      {k: int(v) for k, v in matches.items() if k != best},
                      [{"source": "sshdetect", "detail": f"{best} ({matches.get(best)})"}],
                      error=None if plat else f"driver {best!r} has no netfish platform")


class CLIPlatformProvider:
    """Run identification commands on an open session and fingerprint the output."""

    name = "cli"

    #: tried in order when nothing else is known about the device
    FALLBACK_COMMANDS = ("show version", "show system info", "get system status",
                         "show sys version")

    def identify(self, run: Callable[[str], str], candidates: tuple[str, ...]
                 ) -> tuple[FingerprintResult, dict[str, str]]:
        outputs: dict[str, str] = {}
        best = FingerprintResult()
        for cmd in dict.fromkeys(candidates):
            try:
                out = run(cmd)
            except Exception as exc:
                log.debug("identify %r failed: %s", cmd, exc)
                continue
            if classify_cli_error(out) is not None:
                continue
            outputs[cmd] = out
            res = fingerprint(out, cmd)
            if res.best and (best.best is None or res.best.score > best.best.score):
                best = res
            if best.conclusive:
                break
        return best, outputs


__all__ = [
    "Answer",
    "CLIPlatformProvider",
    "CacheProvider",
    "Credentials",
    "DiscoveryProvider",
    "InventoryProvider",
    "NetmikoDiscoveryProvider",
    "SSHFingerprintProvider",
    "SnapshotProvider",
    "Target",
    "status_for",
]

"""Persistent discovery cache (``~/.netfish/discovery-cache.json``).

One entry per ``address:port`` with what discovery learned: hostname, vendor,
platform, driver, model, version, serial, capabilities and timestamps. **No
credentials are ever stored.** Entries expire after a TTL (default 7 days).

An entry is invalidated when the user asks (``--refresh`` /
``netfish inventory clear-cache``), when it expires, when the driver stops
working, or when a new discovery finds another identity (serial number or
model) at the same address. A software upgrade alone does not invalidate the
identity: the cached version is simply updated.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .models import DiscoveryResult, now

CACHE_ENV = "NETFISH_CACHE_DIR"
CACHE_FILE = "discovery-cache.json"
DEFAULT_TTL = timedelta(days=7)
CACHE_VERSION = 1
#: keys that must never appear in a cache entry
_FORBIDDEN = ("password", "secret", "enable_password", "passphrase", "token")


def default_cache_path() -> Path:
    base = os.environ.get(CACHE_ENV)
    return (Path(base) if base else Path.home() / ".netfish") / CACHE_FILE


def _key(host: str, port: int | None) -> str:
    return f"{host.lower()}:{port or 22}"


def _parse(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts)
    except ValueError:
        return None


@dataclass
class CacheEntry:
    data: dict[str, Any]

    @property
    def platform(self) -> str | None:
        return self.data.get("platform")

    @property
    def expired(self) -> bool:
        exp = _parse(self.data.get("expires_at"))
        return exp is None or exp <= datetime.now(timezone.utc)


class DiscoveryCache:
    """Thread-safe JSON cache. Writes are atomic (temp file + replace)."""

    def __init__(self, path: str | Path | None = None, *, ttl: timedelta = DEFAULT_TTL) -> None:
        self.path = Path(path) if path else default_cache_path()
        self.ttl = ttl
        self._lock = threading.Lock()
        self._entries: dict[str, dict[str, Any]] | None = None

    # ------------------------------------------------------------------ #
    def _load(self) -> dict[str, dict[str, Any]]:
        if self._entries is None:
            entries: dict[str, dict[str, Any]] = {}
            if self.path.is_file():
                try:
                    data = json.loads(self.path.read_text(encoding="utf-8"))
                    if isinstance(data, dict) and isinstance(data.get("entries"), dict):
                        entries = data["entries"]
                except (OSError, ValueError):
                    entries = {}  # a corrupt cache is discarded, never trusted
            self._entries = entries
        return self._entries

    def _save(self) -> None:
        entries = self._load()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({"version": CACHE_VERSION, "entries": entries}, indent=2,
                             ensure_ascii=False, sort_keys=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".cache-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    # ------------------------------------------------------------------ #
    def get(self, host: str, port: int | None = None, *, include_expired: bool = False
            ) -> CacheEntry | None:
        with self._lock:
            data = self._load().get(_key(host, port))
        if data is None:
            return None
        entry = CacheEntry(dict(data))
        return entry if include_expired or not entry.expired else None

    def entries(self) -> list[CacheEntry]:
        with self._lock:
            return [CacheEntry(dict(v)) for _, v in sorted(self._load().items())]

    def put(self, result: DiscoveryResult) -> list[str]:
        """Store a successful discovery; returns the invalidation reasons, if any.

        An existing entry with a different serial number or model is replaced
        (and the reason returned) instead of being merged.
        """
        if not result.ok or result.platform is None:
            return []
        ident = result.identity
        entry: dict[str, Any] = {
            "host": result.host, "port": result.port or 22, "name": result.name,
            "platform": result.platform, "driver": result.driver,
            "method": result.method, "score": result.score,
            "hostname": ident.hostname if ident else None,
            "vendor": ident.vendor if ident else None,
            "model": ident.model if ident else None,
            "family": ident.family if ident else None,
            "software_version": ident.software_version if ident else None,
            "serial_number": ident.serial_number if ident else None,
            "capabilities": dict(result.capabilities),
            "discovered_at": result.timestamp,
            "last_success": now(),
            "expires_at": (datetime.now(timezone.utc) + self.ttl).isoformat(
                timespec="seconds"),
        }
        assert not any(k in entry for k in _FORBIDDEN)
        reasons: list[str] = []
        with self._lock:
            entries = self._load()
            old = entries.get(_key(result.host, result.port))
            if old:
                for fld in ("serial_number", "model"):
                    a, b = old.get(fld), entry.get(fld)
                    if a and b and str(a).upper() != str(b).upper():
                        reasons.append(f"{fld} changed from {a} to {b}")
                if old.get("software_version") and entry.get("software_version") and \
                        old["software_version"] != entry["software_version"]:
                    entry["previous_software_version"] = old["software_version"]
            entries[_key(result.host, result.port)] = entry
            self._save()
        return reasons

    def invalidate(self, host: str, port: int | None = None, reason: str = "") -> bool:
        with self._lock:
            removed = self._load().pop(_key(host, port), None) is not None
            if removed:
                self._save()
        return removed

    def clear(self) -> int:
        with self._lock:
            n = len(self._load())
            self._entries = {}
            self._save()
        return n


__all__ = ["CACHE_ENV", "DEFAULT_TTL", "CacheEntry", "DiscoveryCache", "default_cache_path"]

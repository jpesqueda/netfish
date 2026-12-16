"""Netfish Device Discovery Engine.

Platform selection, in priority order (first answer wins)::

    1. platform written in the inventory for the device
    2. global --platform
    3. platform recorded in the PRE snapshot (POST only)
    4. valid discovery-cache entry
    5. automatic detection: Netmiko SSHDetect, verified with the device's own
       identification output
    6. safe fallback: a generic session and read-only identification commands
    7. DETECTION_ERROR

IOS-XE is never assumed when detection fails. ``resolve()`` only finds the
platform (used by ``pre``/``post``); ``discover()`` also collects the device
identity and capabilities (used by ``netfish discover``).
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from ..capabilities import detect_capabilities
from .cache import DiscoveryCache
from .identity import build_identity, stack_members
from .models import DiscoveryResult, DiscoveryStatus
from .platforms import AMBIGUOUS_DRIVERS, PLATFORMS, driver_for_platform
from .providers import (
    CacheProvider,
    CLIPlatformProvider,
    Credentials,
    InventoryProvider,
    NetmikoDiscoveryProvider,
    SnapshotProvider,
    SSHFingerprintProvider,
    Target,
    status_for,
)

log = logging.getLogger(__name__)

#: session_factory(target, driver, credentials) -> object with execute()/disconnect()
SessionFactory = Callable[[Target, str | None, Credentials], Any]


def default_session_factory(conn_timeout: float = 30, backend: str = "netmiko",
                            settings: Mapping[str, Any] | None = None) -> SessionFactory:
    """Open a netfish :class:`~netfish.device.Device` with a given Netmiko driver."""

    def factory(target: Target, driver: str | None, creds: Credentials) -> Any:
        if target.device is not None:
            dev = target.device
            conn = next(iter(dev.connections.values()), None)
            if driver and conn is not None and (conn.backend or "netmiko") == "netmiko" \
                    and conn.protocol != "mock":
                conn.settings["device_type"] = driver
            dev.connect()
            return dev
        from ..inventory import InventoryRecord, build_testbed

        rec = InventoryRecord(target.name, target.host, None, target.port, target.source)
        extra = {"conn_timeout": conn_timeout, **dict(settings or {})}
        if driver:
            extra["device_type"] = driver
        tb = build_testbed([rec], username=creds.username, password=creds.password,
                           enable_password=creds.enable_password, backend=backend,
                           settings=extra)
        dev = tb[target.name]
        dev.connect()
        return dev

    return factory


class DiscoveryEngine:
    def __init__(
        self,
        credentials: Credentials | None = None,
        *,
        platform: str | None = None,
        cache: DiscoveryCache | None = None,
        use_cache: bool = True,
        refresh: bool = False,
        pre_platforms: Mapping[str, str] | None = None,
        conn_timeout: float = 30,
        session_factory: SessionFactory | None = None,
        detector: Callable[..., Any] | None = None,
        sshdetect: bool = True,
        banner: bool = False,
        capabilities: bool = True,
        workers: int = 20,
    ) -> None:
        self.credentials = credentials or Credentials()
        self.inventory = InventoryProvider(platform)
        self.snapshot = SnapshotProvider(pre_platforms or {})
        self.cache = cache if use_cache else None
        self.refresh = refresh
        self.cache_provider = CacheProvider(self.cache) if self.cache is not None else None
        self.sshdetect = NetmikoDiscoveryProvider(self.credentials, conn_timeout=conn_timeout,
                                                  detector=detector) if sshdetect else None
        self.banner = SSHFingerprintProvider(min(conn_timeout, 5)) if banner else None
        self.cli = CLIPlatformProvider()
        self.session_factory = session_factory or default_session_factory(conn_timeout)
        self.capabilities = capabilities
        if workers < 1:
            raise ValueError("workers must be >= 1")
        self.workers = workers

    # ------------------------------------------------------------------ #
    def run(self, targets: Iterable[Target], *, full: bool = True,
            progress: Callable[[DiscoveryResult], None] | None = None
            ) -> list[DiscoveryResult]:
        """Discover (``full``) or resolve every target, in parallel; input order kept."""
        items = list(targets)
        if not items:
            return []
        fn = self.discover if full else self.resolve

        def one(t: Target) -> DiscoveryResult:
            res = fn(t)
            if progress is not None:
                progress(res)
            return res

        with ThreadPoolExecutor(max_workers=min(self.workers, len(items))) as pool:
            return list(pool.map(one, items))

    # ------------------------------------------------------------------ #
    def resolve(self, target: Target) -> DiscoveryResult:
        """Platform only. Provided/pre-snapshot/cached platforms do not connect."""
        t0 = time.perf_counter()
        res = self._known(target)
        if res is None:
            res = self._detect(target, keep_session=False)[0]
        res.duration = time.perf_counter() - t0
        return res

    def discover(self, target: Target) -> DiscoveryResult:
        """Platform, identity and capabilities (connects to the device)."""
        t0 = time.perf_counter()
        session = None
        res = self._known(target)
        try:
            if res is not None:
                session, res = self._verify_known(target, res)
            if res is None:
                res, session = self._detect(target, keep_session=True)
            if session is not None and res.ok:
                self._identify(target, res, session)
            if res.ok and self.cache is not None and res.status is not DiscoveryStatus.PROVIDED:
                for reason in self.cache.put(res):
                    res.warnings.append(f"cache entry replaced: {reason}")
        finally:
            _close(session)
        res.duration = time.perf_counter() - t0
        return res

    # ------------------------------------------------------------------ #
    def _known(self, target: Target) -> DiscoveryResult | None:
        providers: list[Any] = [self.inventory, self.snapshot]
        if self.cache_provider is not None and not self.refresh:
            providers.append(self.cache_provider)
        for prov in providers:
            ans = prov.detect(target)
            if ans is None or not ans.platform:
                continue
            res = DiscoveryResult(target.name, target.host, target.port, ans.status or
                                  DiscoveryStatus.PROVIDED, ans.platform,
                                  ans.driver or driver_for_platform(ans.platform),
                                  prov.name if prov is not self.inventory or target.platform
                                  else "user", ans.score, evidence=list(ans.evidence))
            if prov is self.cache_provider and self.cache is not None:
                entry = self.cache.get(target.host, target.port)
                if entry is not None:
                    res.capabilities = dict(entry.data.get("capabilities") or {})
            return res
        return None

    def _verify_known(self, target: Target, res: DiscoveryResult
                      ) -> tuple[Any, DiscoveryResult | None]:
        """Open a session with the known driver. A cached driver that fails is dropped."""
        try:
            session = self.session_factory(target, res.driver, self.credentials)
        except Exception as exc:
            status = status_for(exc)
            if res.status is DiscoveryStatus.CACHED and status is \
                    DiscoveryStatus.CONNECTION_ERROR and self.cache is not None:
                self.cache.invalidate(target.host, target.port, "driver failed")
                log.info("%s: cached driver %s failed (%s); detecting again", target.name,
                         res.driver, exc)
                return None, None
            res.status, res.error = status, f"{type(exc).__name__}: {exc}"
            return None, res
        return session, res

    def _detect(self, target: Target, *, keep_session: bool
                ) -> tuple[DiscoveryResult, Any]:
        res = DiscoveryResult(target.name, target.host, target.port)
        if self.banner is not None and target.device is None:
            hint = self.banner.detect(target)
            if hint is not None:
                res.evidence.extend(hint.evidence)
        ans = None
        if self.sshdetect is not None and _sshdetect_applies(target):
            ans = self.sshdetect.detect(target)
            if ans is not None:
                res.evidence.extend(ans.evidence)
                res.alternatives = dict(ans.alternatives)
                if ans.status in (DiscoveryStatus.AUTHENTICATION_ERROR,):
                    res.status, res.error = ans.status, ans.error
                    return res, None  # never retry other ways with rejected credentials
                if ans.error:
                    res.warnings.append(f"sshdetect: {ans.error}")
        driver = ans.driver if ans is not None and ans.driver else "generic"
        try:
            session = self.session_factory(target, driver, self.credentials)
        except Exception as exc:
            if ans is not None and ans.platform:
                res.status, res.platform, res.driver = (DiscoveryStatus.UNVERIFIED,
                                                        ans.platform, ans.driver)
                res.method, res.score = "sshdetect", ans.score
                res.warnings.append(f"verification session failed: {exc}")
            else:
                res.status, res.error = status_for(exc), f"{type(exc).__name__}: {exc}"
            return res, None
        candidates: tuple[str, ...] = ()
        if ans is not None and ans.platform in PLATFORMS:
            candidates = PLATFORMS[ans.platform].identify_commands
        fp, outputs = self.cli.identify(_runner(session),
                                        (*candidates, *self.cli.FALLBACK_COMMANDS))
        res.raw.update(outputs)
        if fp.best is not None:
            res.evidence.append({"source": "cli", "command": fp.best.command,
                                 "detail": fp.best.evidence})
        if fp.conclusive and fp.best is not None:
            res.platform, res.score = fp.best.platform, fp.best.score
            res.status = DiscoveryStatus.SUCCESS
            res.verified = True
            if ans is not None and ans.platform:
                if ans.platform == fp.best.platform:
                    res.method = "sshdetect+cli"
                    res.score = max(fp.best.score, ans.score or 0)
                elif ans.driver in AMBIGUOUS_DRIVERS and fp.best.platform in ("ios", "iosxe"):
                    res.method = "sshdetect+cli"  # refined: cisco_ios -> iosxe
                else:
                    res.method = "cli"
                    res.warnings.append(f"SSHDetect suggested {ans.driver!r} but the device "
                                        f"output identifies {fp.best.platform!r}")
                    res.alternatives.setdefault(ans.driver or "?", ans.score or 0)
            else:
                res.method = "cli"
            res.driver = driver_for_platform(res.platform)
            for cand in fp.candidates[1:]:
                res.alternatives.setdefault(cand.platform, cand.score)
        elif ans is not None and ans.platform:
            res.status, res.platform, res.driver = (DiscoveryStatus.UNVERIFIED, ans.platform,
                                                    ans.driver)
            res.method, res.score = "sshdetect", ans.score
            res.warnings.append("the device's identification output did not confirm the "
                                "SSHDetect match")
        else:
            res.status = DiscoveryStatus.DETECTION_ERROR
            res.error = ("platform could not be identified" if not fp.candidates else
                         "ambiguous identification: " + ", ".join(
                             f"{c.platform}({c.score})" for c in fp.candidates))
        if not keep_session or not res.ok:
            _close(session)
            session = None
        return res, session

    def _identify(self, target: Target, res: DiscoveryResult, session: Any) -> None:
        assert res.platform is not None
        run = _runner(session)
        outputs = {c: res.raw[c] for c in PLATFORMS[res.platform].identify_commands
                   if c in res.raw} if res.platform in PLATFORMS else {}
        for cmd in (PLATFORMS[res.platform].identify_commands if res.platform in PLATFORMS
                    else ("show version",)):
            if cmd in outputs:
                continue
            try:
                outputs[cmd] = run(cmd)
                res.raw[cmd] = outputs[cmd]
                break
            except Exception as exc:
                res.warnings.append(f"identification command {cmd!r} failed: {exc}")
        if res.status in (DiscoveryStatus.PROVIDED, DiscoveryStatus.CACHED):
            from .fingerprint import fingerprint

            for cmd, out in outputs.items():
                fp = fingerprint(out, cmd)
                if fp.conclusive and fp.platform != res.platform:
                    res.warnings.append(f"{res.method} platform {res.platform!r} does not match "
                                        f"the device output ({fp.platform!r}: "
                                        f"{fp.best.evidence if fp.best else ''})")
                    res.status = DiscoveryStatus.DETECTION_ERROR
                    res.error = (f"platform mismatch: {res.platform!r} given, device reports "
                                 f"{fp.platform!r}")
                    if self.cache is not None:
                        self.cache.invalidate(target.host, target.port, "platform mismatch")
                    return
                if fp.conclusive and fp.platform == res.platform:
                    res.verified = True
                    res.evidence.append({"source": "cli", "command": cmd,
                                         "detail": f"confirms {res.platform}"})
        backend = getattr(getattr(session, "backend", None), "name", None)
        res.identity = build_identity(res.platform, outputs, host=target.host,
                                      port=target.port, driver=res.driver, backend=backend,
                                      name=target.name)
        if res.status is DiscoveryStatus.CACHED and self.cache is not None:
            entry = self.cache.get(target.host, target.port, include_expired=True)
            for fld in ("serial_number", "model"):
                old = entry.data.get(fld) if entry else None
                new = getattr(res.identity, fld)
                if old and new and str(old).upper() != str(new).upper():
                    res.warnings.append(f"identity changed since the cached discovery: {fld} "
                                        f"{old} -> {new}; cache entry replaced")
        if self.capabilities:
            caps = detect_capabilities(res.platform, res.identity, run=run, outputs=res.raw)
            res.capabilities = {k: v.to_dict() for k, v in sorted(caps.items())}
            if "show switch" in res.raw:
                res.identity.set("stack_members", stack_members(res.raw["show switch"]),
                                 "show switch")


def _sshdetect_applies(target: Target) -> bool:
    if target.device is None:
        return True
    conn = next(iter(target.device.connections.values()), None)
    return conn is not None and conn.protocol == "ssh" and (conn.backend or "netmiko") == \
        "netmiko"


def _runner(session: Any) -> Callable[[str], str]:
    def run(cmd: str) -> str:
        return str(session.execute(cmd))
    return run


def _close(session: Any) -> None:
    if session is None:
        return
    try:
        session.disconnect()
    except Exception as exc:  # cleanup must not hide results
        log.debug("disconnect failed: %s", exc)


__all__ = ["DiscoveryEngine", "SessionFactory", "default_session_factory"]

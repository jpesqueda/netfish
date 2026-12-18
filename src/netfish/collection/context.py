"""RAW command cache of one collection cycle (Collect Once - Parse Once).

A :class:`CollectionContext` lives for exactly one device in one collection
cycle (one ``take_snapshot`` run). While it is installed on a
:class:`~netfish.device.Device`, every ``execute()`` of a command goes through
it: the first request runs on the device; later requests for the same or an
equivalent command (see :mod:`netfish.collection.registry`) get the same RAW
output, or the same error, without touching the device again. Parse results
are cached the same way, so a command read by several learn models, health
checks and reports is parsed once.

The cache never outlives its cycle: a new collection (PRE, POST, a retry, a
convergence attempt) always starts empty, so old outputs can never stand in for
a live collection. Each :class:`RawRecord` keeps the run ID, snapshot ID,
phase, requested and executed command, start time, duration, status, SHA-256
and size of the output, and the number of attempts. Credentials are never part
of a record.
"""

from __future__ import annotations

import hashlib
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from ..exceptions import CommandError
from ..status import CaptureStatus, classify_cli_error, classify_exception
from .registry import CommandRegistry, get_registry
from .status import CommandStatus, command_status

log = logging.getLogger(__name__)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def checksum(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


@dataclass
class RawRecord:
    run_id: str
    snapshot_id: str
    device: str
    phase: str
    key: str
    requested: str
    executed: str
    started_at: str
    duration: float = 0.0
    status: CommandStatus = CommandStatus.SUCCESS
    checksum: str | None = None
    size: int = 0
    attempts: int = 1
    error: str | None = None
    #: every spelling that was served from this record (deduplicated requests)
    served: list[str] = field(default_factory=list)
    sensitive: bool = False
    #: effective timeout applied to the command, seconds (0.3.2; None = backend default)
    timeout: float | None = None
    #: where the output is stored in the snapshot (raw, commands, backup) or None
    stored_as: str | None = None
    output: str | None = field(default=None, repr=False)
    exception: BaseException | None = field(default=None, repr=False)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "run_id": self.run_id, "snapshot_id": self.snapshot_id, "device": self.device,
            "phase": self.phase, "key": self.key, "requested": self.requested,
            "executed": self.executed, "started_at": self.started_at,
            "duration": round(self.duration, 3), "status": self.status.value,
            "checksum": self.checksum, "size": self.size, "attempts": self.attempts,
            "served": list(self.served), "sensitive": self.sensitive,
            "stored_as": self.stored_as}
        if self.timeout is not None:
            out["timeout"] = self.timeout
        if self.error:
            out["error"] = self.error
        return out


class CollectionContext:
    """Per device, per cycle: RAW cache, parse cache and progress reporting."""

    def __init__(self, device: str, platform: str, *, run_id: str, snapshot_id: str,
                 phase: str = "", registry: CommandRegistry | None = None,
                 progress: Any = None, command_retries: int = 0,
                 selector: Any = None) -> None:
        self.device = device
        self.platform = platform
        self.run_id = run_id
        self.snapshot_id = snapshot_id
        self.phase = phase
        self.registry = registry or get_registry()
        self.progress = progress
        self.command_retries = max(int(command_retries), 0)
        self.selector = selector
        self.records: dict[str, RawRecord] = {}
        #: command key -> per-command timeout from the collection plan (0.3.2)
        self.timeouts: dict[str, float] = {}
        self.parsed: dict[str, Any] = {}  # key -> ParseOutcome
        self.hits = 0
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ #
    def key(self, command: str) -> str:
        return self.registry.key(self.platform, command)

    def timeout_for(self, command: str, default: float | None) -> float | None:
        """Effective timeout (0.3.2): plan per-command timeout (profile or command
        file) > max(registry recommended timeout, ``default``) > ``default``."""
        explicit = self.timeouts.get(self.key(command))
        if explicit:
            return explicit
        spec = self.registry.lookup(self.platform, command)
        if spec is not None and spec.timeout:
            return max(float(spec.timeout), float(default or 0))
        return default

    def record(self, command: str) -> RawRecord | None:
        return self.records.get(self.key(command))

    def execute(self, run: Callable[..., str], command: str, *,
                applied_timeout: float | None = None, **kwargs: Any) -> str:
        """Run ``command`` once per cycle through ``run(command, **kwargs)``.

        ``applied_timeout`` is only recorded in the evidence (the backend timeout
        itself travels in ``kwargs``)."""
        key = self.key(command)
        with self._lock:
            rec = self.records.get(key)
            if rec is not None:
                self.hits += 1
                spelled = " ".join(command.split())
                if spelled not in rec.served:
                    rec.served.append(spelled)
                log.debug("%s: %r served from the cycle cache (%s)", self.device, command,
                          rec.executed)
                if rec.exception is not None:
                    raise rec.exception
                return rec.output or ""
            rec = self._run(run, key, command, **kwargs)
            rec.timeout = applied_timeout
            self.records[key] = rec
        if self.progress is not None:
            self.progress.event("command", device=self.device, command=rec.executed,
                                status=rec.status.value, ok=rec.status.ok)
        if rec.exception is not None:
            raise rec.exception
        return rec.output or ""

    def _attempt(self, run: Callable[..., str], cmd: str, **kwargs: Any
                 ) -> tuple[str | None, BaseException | None, CommandStatus, float]:
        t0 = time.perf_counter()
        try:
            out = str(run(cmd, **kwargs))
        except Exception as exc:
            return None, exc, command_status(classify_exception(exc, "command")), \
                time.perf_counter() - t0
        rejected = classify_cli_error(out)
        status = CommandStatus.SUCCESS if rejected is None else command_status(rejected)
        return out, None, status, time.perf_counter() - t0

    def _run(self, run: Callable[..., str], key: str, command: str, **kwargs: Any
             ) -> RawRecord:
        spec = self.registry.lookup(self.platform, command)
        to_run = spec.command if spec is not None else " ".join(command.split())
        rec = RawRecord(run_id=self.run_id, snapshot_id=self.snapshot_id, device=self.device,
                        phase=self.phase, key=key, requested=" ".join(command.split()),
                        executed=to_run, started_at=_now(),
                        sensitive=self.registry.is_sensitive(self.platform, command),
                        served=[" ".join(command.split())], attempts=0)
        out, exc, status, elapsed = None, None, CommandStatus.SUCCESS, 0.0
        tries = 1 + self.command_retries
        for attempt in range(tries):
            rec.attempts += 1
            out, exc, status, dt = self._attempt(run, to_run, **kwargs)
            elapsed += dt
            if status is not CommandStatus.TIMEOUT or attempt + 1 >= tries:
                break
            log.info("%s: %r timed out, retry %d/%d", self.device, to_run, attempt + 1,
                     self.command_retries)
        if status is CommandStatus.UNSUPPORTED and spec is not None and spec.alternatives:
            for alt in spec.alternatives:
                rec.attempts += 1
                a_out, a_exc, a_status, dt = self._attempt(run, alt, **kwargs)
                elapsed += dt
                log.info("%s: %r rejected; verified alternative %r -> %s", self.device,
                         to_run, alt, a_status.value)
                if a_status.ok:
                    out, exc, status, rec.executed = a_out, a_exc, a_status, alt
                    break
        rec.duration, rec.status = elapsed, status
        if exc is not None:
            rec.exception = exc
            rec.error = f"{type(exc).__name__}: {exc}"
        else:
            rec.output = out
            rec.checksum = checksum(out or "")
            rec.size = len(out or "")
            if not status.ok:
                rec.error = f"device rejected the command ({status.value})"
        return rec

    # ------------------------------------------------------------------ #
    def parse(self, command: str, output: str, *, candidates: Any = None) -> Any:
        """Parse once per cycle; returns a :class:`~netfish.parsing.ParseOutcome`.

        A previous outcome is reused when the parser that produced it is one of
        the allowed ``candidates`` (learn features only accept schema-compatible
        parsers, so an NTC result is never handed to a feature).
        """
        from ..parsing import get_selector

        key = self.key(command)
        allowed = set(candidates) if candidates is not None else None
        with self._lock:
            done = self.parsed.get(key)
        if done is not None:
            kind = (done.parser or "").split(":", 1)[0]
            if allowed is None or (done.parser and kind in allowed) or (
                    not done.parser and done.status.value in ("NO_PARSER", "RAW_ONLY")
                    and allowed is not None and "ntc" not in allowed):
                return done
        selector = self.selector or get_selector()
        outcome = selector.parse(self.platform, command, output, candidates=candidates)
        with self._lock:
            if done is None or outcome.ok or not done.ok:
                self.parsed[key] = outcome
        if self.progress is not None:
            self.progress.event("parsed", device=self.device, command=command,
                                status=outcome.status.value,
                                ok=outcome.status.value != "PARSE_ERROR")
        return outcome

    def outputs(self, *, include_sensitive: bool = False) -> dict[str, str]:
        """executed command -> RAW output of the successful records."""
        return {r.executed: r.output for r in self.records.values()
                if r.output is not None and (include_sensitive or not r.sensitive)}

    def evidence(self) -> list[dict[str, Any]]:
        return [r.to_dict() for r in self.records.values()]


def capture_status_of(rec: RawRecord) -> CaptureStatus:
    """Reverse mapping used when a record must become a snapshot item."""
    if rec.exception is not None:
        return classify_exception(rec.exception, "command")
    if rec.output is not None:
        return classify_cli_error(rec.output) or CaptureStatus.SUCCESS
    return CaptureStatus.MISSING_DATA


__all__ = ["CollectionContext", "CommandError", "RawRecord", "capture_status_of", "checksum"]

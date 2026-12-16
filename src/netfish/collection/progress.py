"""Progress events shared by the CLI and the interactive mode.

Collection code reports what happens through a :class:`ProgressListener`;
renderers decide how to show it. :class:`ProgressTracker` keeps thread-safe
counters (devices running / completed / failed, commands planned / executed,
outputs parsed, models built, errors) and fans events out to its listeners.
:class:`RichProgress` draws live bars with Rich when it is installed and the
stream is a terminal; otherwise nothing is drawn and the counters still work.

Totals grow as the real plan of every device becomes known, so the bars never
promise a fixed number of commands that will not run.
"""

from __future__ import annotations

import contextlib
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Protocol, TextIO


class ProgressListener(Protocol):
    def event(self, kind: str, **data: Any) -> None: ...


@dataclass
class ProgressState:
    devices_total: int = 0
    devices_running: int = 0
    devices_completed: int = 0
    devices_failed: int = 0
    discovered: int = 0
    discover_total: int = 0
    commands_total: int = 0
    commands_done: int = 0
    commands_failed: int = 0
    commands_unsupported: int = 0
    parse_total: int = 0
    parse_done: int = 0
    parse_failed: int = 0
    models_total: int = 0
    models_done: int = 0
    errors: int = 0
    started: float = field(default_factory=time.monotonic)

    @property
    def commands_pending(self) -> int:
        return max(self.commands_total - self.commands_done, 0)

    @property
    def elapsed(self) -> float:
        return time.monotonic() - self.started

    def to_dict(self) -> dict[str, Any]:
        return {k: getattr(self, k) for k in (
            "devices_total", "devices_running", "devices_completed", "devices_failed",
            "commands_total", "commands_done", "commands_failed", "commands_unsupported",
            "parse_total",
            "parse_done", "parse_failed", "models_total", "models_done", "errors")} | {
            "commands_pending": self.commands_pending, "elapsed": round(self.elapsed, 1)}


class ProgressTracker:
    """Counts events and forwards them to listeners (thread-safe)."""

    def __init__(self, *listeners: ProgressListener) -> None:
        self.state = ProgressState()
        self.listeners = list(listeners)
        self._lock = threading.Lock()

    def event(self, kind: str, **data: Any) -> None:
        s = self.state
        with self._lock:
            if kind == "start":
                s.devices_total = int(data.get("devices", 0))
                s.started = time.monotonic()
            elif kind == "discover_total":
                s.discover_total = int(data.get("total", 0))
            elif kind == "discovered":
                s.discovered += 1
            elif kind == "device_start":
                s.devices_running += 1
            elif kind == "plan":
                s.commands_total += int(data.get("commands", 0))
                s.models_total += int(data.get("models", 0))
            elif kind == "command":
                s.commands_done += 1
                if data.get("status") in ("UNSUPPORTED", "NOT_APPLICABLE"):
                    s.commands_unsupported += 1
                elif not data.get("ok", True):
                    s.commands_failed += 1
                    s.errors += 1
            elif kind == "parse_planned":
                s.parse_total += int(data.get("count", 1))
            elif kind == "parsed":
                s.parse_done += 1
                if not data.get("ok", True):
                    s.parse_failed += 1
            elif kind == "model":
                s.models_done += 1
            elif kind == "device_done":
                s.devices_running = max(s.devices_running - 1, 0)
                s.devices_completed += 1
                if not data.get("ok", True):
                    s.devices_failed += 1
                    s.errors += 1
        for listener in self.listeners:
            # a broken renderer never stops a collection
            with contextlib.suppress(Exception):
                listener.event(kind, **data)


def _hms(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


class RichProgress:
    """Live progress bars (Rich). Use as a context manager around the collection."""

    def __init__(self, tracker: ProgressTracker, *, title: str = "", stream: TextIO | None = None,
                 info: list[tuple[str, Any]] | None = None) -> None:
        self.tracker = tracker
        self.title = title
        self.info = info or []
        self.stream = stream or sys.stderr
        self._progress: Any = None
        self._live: Any = None
        self._tasks: dict[str, Any] = {}
        tracker.listeners.append(self)

    @staticmethod
    def available(stream: TextIO | None = None) -> bool:
        stream = stream or sys.stderr
        try:
            import rich  # noqa: F401
        except ImportError:
            return False
        return bool(getattr(stream, "isatty", lambda: False)())

    def __enter__(self) -> RichProgress:
        from rich.console import Console, Group
        from rich.live import Live
        from rich.progress import BarColumn, MofNCompleteColumn, Progress, TextColumn
        from rich.text import Text

        console = Console(file=self.stream)
        self._progress = Progress(TextColumn("{task.description:<22}"), BarColumn(bar_width=None),
                                  MofNCompleteColumn(), console=console, expand=False)
        for key, label in (("discover", "Discovering devices"),
                           ("collect", "Collecting commands"), ("parse", "Parsing outputs"),
                           ("models", "Building models")):
            self._tasks[key] = self._progress.add_task(label, total=None)
        header = Text(self.title, style="bold") if self.title else Text("")
        info = Text("\n".join(f"{k}: {v}" for k, v in self.info))
        self._footer = Text("")

        def render() -> Any:
            return Group(header, info, Text(""), self._progress, Text(""), self._status_line())

        self._render = render
        self._live = Live(render(), console=console, refresh_per_second=8, transient=False)
        self._live.__enter__()
        return self

    def _status_line(self) -> Any:
        from rich.text import Text

        s = self.tracker.state
        return Text(f"Completed: {s.devices_completed} | Running: {s.devices_running} | "
                    f"Failed: {s.devices_failed} | Errors: {s.errors} | "
                    f"Pending commands: {s.commands_pending}\nElapsed: {_hms(s.elapsed)}")

    def event(self, kind: str, **data: Any) -> None:
        if self._progress is None:
            return
        s = self.tracker.state
        p, t = self._progress, self._tasks
        p.update(t["discover"], total=s.discover_total or None, completed=s.discovered)
        p.update(t["collect"], total=s.commands_total or None, completed=s.commands_done)
        p.update(t["parse"], total=s.parse_total or None, completed=s.parse_done)
        p.update(t["models"], total=s.models_total or None, completed=s.models_done)
        self._live.update(self._render())

    def __exit__(self, *exc: object) -> None:
        if self._live is not None:
            self.event("refresh")
            self._live.__exit__(*exc)
        if self in self.tracker.listeners:
            self.tracker.listeners.remove(self)


__all__ = ["ProgressListener", "ProgressState", "ProgressTracker", "RichProgress"]

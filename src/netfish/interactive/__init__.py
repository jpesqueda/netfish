"""Interactive terminal mode: ``netfish`` (on a terminal), ``netfish interactive``, ``nf``."""

from __future__ import annotations

import sys

from .app import Collect, Session, run
from .ui import UI, Back, Quit

__all__ = ["UI", "Back", "Collect", "Quit", "Session", "is_interactive", "run"]


def is_interactive() -> bool:
    """True only when both stdin and stdout are terminals (never in pipelines/CI)."""
    try:
        return sys.stdin.isatty() and sys.stdout.isatty()
    except (AttributeError, ValueError):
        return False

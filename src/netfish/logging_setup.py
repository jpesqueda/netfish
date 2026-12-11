"""File logging for activities, with secret redaction.

::

    with activity_log(Path("CHG1/Logs/pre.log")):
        ...  # every netfish log record at DEBUG and above goes to pre.log

Console output stays clean; the log file carries the detail (device, command,
durations, retries, tracebacks). Values that look like secrets are masked.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from .redaction import redact  # noqa: E402  (re-exported: the 0.2 import path)


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # pragma: no cover - malformed record, keep it as is
            return True
        record.msg = redact(message)
        record.args = None
        return True


_FORMAT = "%(asctime)s %(levelname)-7s %(threadName)s %(name)s: %(message)s"


@contextmanager
def activity_log(path: Path, level: int = logging.DEBUG) -> Iterator[logging.Handler]:
    """Send ``netfish.*`` log records to ``path`` for the duration of the block."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(path, encoding="utf-8")
    handler.setLevel(level)
    handler.setFormatter(logging.Formatter(_FORMAT))
    handler.addFilter(RedactingFilter())
    logger = logging.getLogger("netfish")
    previous = logger.level
    if logger.level == logging.NOTSET or logger.level > level:
        logger.setLevel(level)
    logger.addHandler(handler)
    try:
        yield handler
    finally:
        logger.removeHandler(handler)
        logger.setLevel(previous)
        handler.close()

"""File logging for activities, with secret redaction.

::

    with activity_log(Path("CHG1/Logs/pre.log")):
        ...  # every netfish log record at DEBUG and above goes to pre.log

Console output stays clean; the log file carries the detail (device, command,
durations, retries, tracebacks). Values that look like secrets are masked.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

_REDACT = [
    # key=value / key: value pairs
    (re.compile(r"(?i)\b(password|passwd|secret|token|api[_-]?key|community|passphrase)"
                r"(\s*[=:]\s*)(['\"]?)[^\s'\",;]+"), r"\1\2\3***"),
    # Cisco config: "secret 9 $9$...", "password 7 0822...", "key 7 ...", "key 0 clear"
    (re.compile(r"(?i)\b(secret|password|key)(\s+\d{1,2})\s+\S+"), r"\1\2 ***"),
    # "enable secret X", "username u ... password X" without an encryption type
    (re.compile(r"(?im)^(\s*(?:enable|username\s+\S+.*?)\s+(?:secret|password))\s+(?!\d{1,2}\s)\S+"),
     r"\1 ***"),
    (re.compile(r"(?i)\b(snmp-server community)\s+\S+"), r"\1 ***"),
]


def redact(text: str) -> str:
    """Mask secrets in ``text`` (passwords, keys, SNMP communities...)."""
    for pattern, repl in _REDACT:
        text = pattern.sub(repl, text)
    return text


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

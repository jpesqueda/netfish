"""Status model shared by snapshots, comparisons and the CLI.

Two families of status exist:

* :class:`CaptureStatus` describes how well a piece of data was *collected*
  (a device, a feature or a raw command in a snapshot).
* :class:`ResultStatus` describes the *outcome* of a comparison or validation.

The rule that ties them together: a result can only be ``PASS`` when every
piece of data it depends on was captured with ``SUCCESS`` on both sides.

:class:`ExitCode` documents the process exit codes of the CLI.
"""

from __future__ import annotations

import socket
from collections.abc import Iterable
from enum import Enum, IntEnum
from typing import Literal

from .exceptions import (
    AuthenticationError,
    CommandError,
    DeviceConnectionError,
    EmptyOutputError,
    FeatureNotSupportedError,
    MissingOutputError,
    NotConnectedError,
    ParserNotFoundError,
    SchemaValidationError,
)

Stage = Literal["connect", "command", "parse", "feature"]


class CaptureStatus(str, Enum):
    """How a device, feature or command was collected."""

    SUCCESS = "SUCCESS"
    PARTIAL = "PARTIAL"
    CONNECTION_ERROR = "CONNECTION_ERROR"
    AUTHENTICATION_ERROR = "AUTHENTICATION_ERROR"
    COMMAND_ERROR = "COMMAND_ERROR"
    PARSE_ERROR = "PARSE_ERROR"
    UNSUPPORTED = "UNSUPPORTED"
    MISSING_DATA = "MISSING_DATA"
    TIMEOUT = "TIMEOUT"

    @property
    def ok(self) -> bool:
        return self is CaptureStatus.SUCCESS

    @property
    def is_connection_failure(self) -> bool:
        return self in _CONNECTION_FAILURES

    def __str__(self) -> str:
        return self.value


_CONNECTION_FAILURES = frozenset({
    CaptureStatus.CONNECTION_ERROR,
    CaptureStatus.AUTHENTICATION_ERROR,
    CaptureStatus.TIMEOUT,
})


class ResultStatus(str, Enum):
    """Outcome of a comparison or validation, ordered from best to worst."""

    PASS = "PASS"
    SKIP = "SKIP"
    EXPECTED = "EXPECTED"
    UNSUPPORTED = "UNSUPPORTED"
    CHANGE = "CHANGE"
    WARNING = "WARNING"
    PARTIAL = "PARTIAL"
    FAIL = "FAIL"
    ERROR = "ERROR"

    @property
    def severity(self) -> int:
        return _SEVERITY[self]

    @classmethod
    def worst(cls, statuses: Iterable[ResultStatus]) -> ResultStatus:
        """The most severe status of ``statuses`` (``PASS`` when empty)."""
        return max(statuses, key=lambda s: s.severity, default=cls.PASS)

    def __str__(self) -> str:
        return self.value


_SEVERITY = {s: i for i, s in enumerate(ResultStatus)}


class ExitCode(IntEnum):
    """Process exit codes of the ``netfish`` CLI.

    ``learn`` and ``diff`` (and every command added in 0.2.0) use this table.
    ``exec`` and ``run`` keep their 0.1.0 behaviour (0 ok, 1 failure, 2 usage).
    """

    OK = 0                  #: all required checks passed
    FAILED = 1              #: unexpected changes or validation failure
    INVALID_INPUT = 2       #: invalid arguments or configuration
    COLLECTION_FAILED = 3   #: connection or collection failure
    INCOMPLETE = 4          #: incomplete snapshot or insufficient data
    INTERNAL_ERROR = 5      #: internal application error


def classify_exception(exc: BaseException, stage: Stage = "command") -> CaptureStatus:
    """Map an exception raised while collecting data to a :class:`CaptureStatus`.

    ``stage`` tells where it happened, because the same backend exception means
    a connection problem while connecting and a command problem afterwards.
    """
    if isinstance(exc, AuthenticationError):
        return CaptureStatus.AUTHENTICATION_ERROR
    if isinstance(exc, (TimeoutError, socket.timeout)) or _looks_like(exc, "timeout"):
        return CaptureStatus.TIMEOUT
    if isinstance(exc, (ParserNotFoundError, FeatureNotSupportedError)):
        return CaptureStatus.UNSUPPORTED
    if isinstance(exc, (EmptyOutputError, MissingOutputError)):
        return CaptureStatus.MISSING_DATA
    if isinstance(exc, SchemaValidationError):
        return CaptureStatus.PARSE_ERROR
    if _looks_like(exc, "authentication"):
        return CaptureStatus.AUTHENTICATION_ERROR
    if isinstance(exc, NotConnectedError):
        return CaptureStatus.CONNECTION_ERROR
    if isinstance(exc, CommandError):
        return CaptureStatus.COMMAND_ERROR
    if isinstance(exc, DeviceConnectionError):
        return CaptureStatus.CONNECTION_ERROR if stage == "connect" else CaptureStatus.COMMAND_ERROR
    if stage == "connect":
        return CaptureStatus.CONNECTION_ERROR
    if stage in ("parse", "feature"):
        return CaptureStatus.PARSE_ERROR
    return CaptureStatus.COMMAND_ERROR


def _looks_like(exc: BaseException, word: str) -> bool:
    """True when ``exc`` or its cause is a third-party exception named after ``word``.

    Netmiko and Scrapli are optional, so their exception classes are matched
    by name (``NetmikoAuthenticationException``, ``ScrapliTimeout``, ...).
    """
    seen: BaseException | None = exc
    while seen is not None:
        if word in type(seen).__name__.lower():
            return True
        seen = seen.__cause__
    return False


def summarize_capture(statuses: Iterable[CaptureStatus]) -> CaptureStatus:
    """Roll item statuses up to one: ``SUCCESS`` only if all items succeeded.

    Nothing collected at all is ``MISSING_DATA``, never ``SUCCESS``.
    """
    items = list(statuses)
    if not items:
        return CaptureStatus.MISSING_DATA
    if all(s.ok for s in items):
        return CaptureStatus.SUCCESS
    if any(s.ok for s in items):
        return CaptureStatus.PARTIAL
    # every item failed: keep the reason when it is the same for all of them
    return items[0] if len(set(items)) == 1 else CaptureStatus.MISSING_DATA


#: First lines of a CLI reply that mean the device rejected the command
#: (IOS/IOS-XE/NX-OS/EOS "% Invalid ...", Junos "syntax error").
_CLI_ERROR_PREFIXES = ("% invalid", "% incomplete", "% ambiguous", "% unknown command",
                       "% unrecognized", "syntax error")


def looks_like_cli_error(output: str) -> bool:
    """True when the first non-empty lines of ``output`` are a CLI error reply.

    Only the head of the output is checked so that logs or configs that merely
    *contain* such text are not misread. An empty output is not an error.
    """
    head = [ln.strip().lower() for ln in output.splitlines() if ln.strip()][:3]
    return any(ln.startswith(_CLI_ERROR_PREFIXES) for ln in head)


#: Precedence of exit codes when several conditions apply (most severe first).
_EXIT_PRECEDENCE = (ExitCode.INTERNAL_ERROR, ExitCode.INVALID_INPUT,
                    ExitCode.COLLECTION_FAILED, ExitCode.INCOMPLETE, ExitCode.FAILED,
                    ExitCode.OK)


def worst_exit(*codes: ExitCode) -> ExitCode:
    """The most severe of ``codes``: 5 > 2 > 3 > 4 > 1 > 0."""
    return min(codes, key=_EXIT_PRECEDENCE.index, default=ExitCode.OK)

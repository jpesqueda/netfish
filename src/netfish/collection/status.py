"""Execution and parsing statuses of the collection pipeline (0.3.1).

:class:`CommandStatus` is the status of *one command* in a collection plan.
:class:`ParseStatus` is the outcome of parsing one RAW output.

They complement :class:`~netfish.status.CaptureStatus` (the 0.2/0.3 status of a
feature, command or device in a snapshot), which is unchanged; see
:func:`command_status` for the mapping.
"""

from __future__ import annotations

from enum import Enum

from ..status import CaptureStatus


class CommandStatus(str, Enum):
    SUCCESS = "SUCCESS"
    #: the device rejected the command as unknown (``% Invalid input``)
    UNSUPPORTED = "UNSUPPORTED"
    #: the plan decided the command does not apply (platform, model, capability)
    NOT_APPLICABLE = "NOT_APPLICABLE"
    TIMEOUT = "TIMEOUT"
    AUTH_ERROR = "AUTH_ERROR"
    CONNECTION_ERROR = "CONNECTION_ERROR"
    AUTHORIZATION_ERROR = "AUTHORIZATION_ERROR"
    COMMAND_ERROR = "COMMAND_ERROR"
    PARSE_ERROR = "PARSE_ERROR"
    #: not executed on purpose (deduplicated, cancelled, device failed earlier)
    SKIPPED = "SKIPPED"

    @property
    def ok(self) -> bool:
        return self is CommandStatus.SUCCESS

    @property
    def transient(self) -> bool:
        """Failures a later attempt may fix (never authentication errors)."""
        return self in (CommandStatus.TIMEOUT, CommandStatus.CONNECTION_ERROR)

    def __str__(self) -> str:
        return self.value


_FROM_CAPTURE = {
    CaptureStatus.SUCCESS: CommandStatus.SUCCESS,
    CaptureStatus.PARTIAL: CommandStatus.SUCCESS,
    CaptureStatus.CONNECTION_ERROR: CommandStatus.CONNECTION_ERROR,
    CaptureStatus.SESSION_ERROR: CommandStatus.CONNECTION_ERROR,
    CaptureStatus.DETECTION_ERROR: CommandStatus.CONNECTION_ERROR,
    CaptureStatus.AUTHENTICATION_ERROR: CommandStatus.AUTH_ERROR,
    CaptureStatus.AUTHORIZATION_ERROR: CommandStatus.AUTHORIZATION_ERROR,
    CaptureStatus.PRIVILEGE_ERROR: CommandStatus.AUTHORIZATION_ERROR,
    CaptureStatus.COMMAND_NOT_SUPPORTED: CommandStatus.UNSUPPORTED,
    CaptureStatus.UNSUPPORTED: CommandStatus.UNSUPPORTED,
    CaptureStatus.TIMEOUT: CommandStatus.TIMEOUT,
    CaptureStatus.PARSE_ERROR: CommandStatus.PARSE_ERROR,
    CaptureStatus.COMMAND_ERROR: CommandStatus.COMMAND_ERROR,
    CaptureStatus.EMPTY_OUTPUT: CommandStatus.COMMAND_ERROR,
    CaptureStatus.INCOMPLETE_OUTPUT: CommandStatus.COMMAND_ERROR,
    CaptureStatus.MISSING_DATA: CommandStatus.COMMAND_ERROR,
}


def command_status(status: CaptureStatus) -> CommandStatus:
    """The :class:`CommandStatus` of a command whose capture status is ``status``."""
    return _FROM_CAPTURE.get(status, CommandStatus.COMMAND_ERROR)


class ParseStatus(str, Enum):
    #: a parser produced data that passed its schema
    PARSED = "PARSED"
    #: data was produced but part of the output was not understood
    PARTIALLY_PARSED = "PARTIALLY_PARSED"
    #: no parser candidate exists for this platform and command
    NO_PARSER = "NO_PARSER"
    #: a parser exists but failed, or returned nothing for an output with data
    PARSE_ERROR = "PARSE_ERROR"
    #: kept as RAW evidence on purpose (logs, configuration, sensitive output)
    RAW_ONLY = "RAW_ONLY"
    #: the output legitimately has no entries (e.g. no neighbors) and the parser agrees
    VALID_EMPTY = "VALID_EMPTY"
    #: 0.3.2: the device rejected the command (``% Invalid input``...): not a parser problem
    UNSUPPORTED = "UNSUPPORTED"

    @property
    def has_data(self) -> bool:
        return self in (ParseStatus.PARSED, ParseStatus.PARTIALLY_PARSED,
                        ParseStatus.VALID_EMPTY)

    def __str__(self) -> str:
        return self.value


__all__ = ["CommandStatus", "ParseStatus", "command_status"]

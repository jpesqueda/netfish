"""Cisco IOS / IOS-XE: ``show processes cpu`` / ``show processes cpu sorted``.

Only the utilization summary line is parsed (the per-process table is not)::

    CPU utilization for five seconds: 3%/0%; one minute: 2%; five minutes: 2%

Keys follow the Genie schema of ``ShowProcessesCpuSorted``.
"""

from __future__ import annotations

import re
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict

from ...base import BaseParser


class ShowProcessesCpuSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    five_sec_cpu_total: int
    five_sec_cpu_interrupts: int
    one_min_cpu: int
    five_min_cpu: int


class ShowProcessesCpu(BaseParser):
    os: ClassVar[tuple[str, ...]] = ("iosxe", "ios")
    commands: ClassVar[tuple[str, ...]] = ("show processes cpu", "show processes cpu sorted")
    schema = ShowProcessesCpuSchema

    _LINE = re.compile(
        r"CPU utilization for five seconds:\s*(?P<total>\d+)%/(?P<intr>\d+)%;\s*"
        r"one minute:\s*(?P<one>\d+)%;\s*five minutes:\s*(?P<five>\d+)%", re.IGNORECASE)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        m = self._LINE.search(output)
        if m is None:
            return {}
        return {"five_sec_cpu_total": int(m["total"]), "five_sec_cpu_interrupts": int(m["intr"]),
                "one_min_cpu": int(m["one"]), "five_min_cpu": int(m["five"])}

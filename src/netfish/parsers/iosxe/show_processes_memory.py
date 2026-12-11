"""Cisco IOS / IOS-XE: ``show processes memory`` / ``show processes memory sorted``.

Only the pool summary lines are parsed (the per-process table is not)::

    Processor Pool Total: 1863665848 Used:  417396976 Free: 1446268872
          I/O Pool Total:   33554432 Used:   12869296 Free:   20685136
    reserve P Pool Total:     102404 Used:         88 Free:     102316
     lsmpi_io Pool Total:    6295128 Used:    6294296 Free:        832

Pool names are normalized to ``processor_pool``, ``io_pool``, ``reserve_p_pool`` and
``lsmpi_io_pool``. Values are bytes.
"""

from __future__ import annotations

import re
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict

from ...base import BaseParser


class MemoryPool(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total: int
    used: int
    free: int


class ShowProcessesMemorySchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pools: dict[str, MemoryPool]


class ShowProcessesMemory(BaseParser):
    os: ClassVar[tuple[str, ...]] = ("iosxe", "ios")
    commands: ClassVar[tuple[str, ...]] = ("show processes memory",
                                           "show processes memory sorted")
    schema = ShowProcessesMemorySchema

    _POOL = re.compile(r"^\s*(?P<name>\S.*?)\s+Pool Total:\s*(?P<total>\d+)\s+Used:\s*"
                       r"(?P<used>\d+)\s+Free:\s*(?P<free>\d+)", re.IGNORECASE | re.MULTILINE)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        pools: dict[str, dict[str, int]] = {}
        for m in self._POOL.finditer(output):
            key = re.sub(r"[^a-z0-9]+", "_", m["name"].lower()).strip("_") + "_pool"
            pools[key] = {"total": int(m["total"]), "used": int(m["used"]),
                          "free": int(m["free"])}
        return {"pools": pools} if pools else {}

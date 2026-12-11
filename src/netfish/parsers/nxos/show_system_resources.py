"""Cisco NX-OS: ``show system resources``.

Example::

    Load average:   1 minute: 0.34   5 minutes: 0.39   15 minutes: 0.42
    Processes   :   901 total, 1 running
    CPU states  :   2.19% user,   1.54% kernel,   96.26% idle
            CPU0 states  :   3.00% user,   2.00% kernel,   95.00% idle
    Memory usage:   24633100K total,   7832296K used,   16800804K free
    Current memory status: OK

The per-CPU lines are not parsed. Keys follow the Genie schema of
``ShowSystemResources`` (without the per-CPU section).
"""

from __future__ import annotations

import re
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict

from ...base import BaseParser


class LoadAvg(BaseModel):
    model_config = ConfigDict(extra="forbid")

    load_avg_1min: float
    load_avg_5min: float
    load_avg_15min: float


class Processes(BaseModel):
    model_config = ConfigDict(extra="forbid")

    processes_total: int
    processes_running: int


class CpuState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cpu_state_user: float
    cpu_state_kernel: float
    cpu_state_idle: float


class MemoryUsage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    memory_usage_total_kb: int
    memory_usage_used_kb: int
    memory_usage_free_kb: int


class ShowSystemResourcesSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    load_avg: LoadAvg | None = None
    processes: Processes | None = None
    cpu_state: CpuState | None = None
    memory_usage: MemoryUsage | None = None
    current_memory_status: str | None = None


class ShowSystemResources(BaseParser):
    os: ClassVar[tuple[str, ...]] = ("nxos",)
    commands: ClassVar[tuple[str, ...]] = ("show system resources",)
    schema = ShowSystemResourcesSchema

    _LOAD = re.compile(r"^Load average:\s*1 minute:\s*([\d.]+)\s+5 minutes:\s*([\d.]+)\s+"
                       r"15 minutes:\s*([\d.]+)", re.MULTILINE)
    _PROC = re.compile(r"^Processes\s*:\s*(\d+) total,\s*(\d+) running", re.MULTILINE)
    _CPU = re.compile(r"^CPU states\s*:\s*([\d.]+)% user,\s*([\d.]+)% kernel,\s*([\d.]+)% idle",
                      re.MULTILINE)
    _MEM = re.compile(r"^Memory usage:\s*(\d+)K total,\s*(\d+)K used,\s*(\d+)K free",
                      re.MULTILINE)
    _STATUS = re.compile(r"^Current memory status:\s*(\S+)", re.MULTILINE)

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if m := self._LOAD.search(output):
            out["load_avg"] = {"load_avg_1min": float(m[1]), "load_avg_5min": float(m[2]),
                               "load_avg_15min": float(m[3])}
        if m := self._PROC.search(output):
            out["processes"] = {"processes_total": int(m[1]), "processes_running": int(m[2])}
        if m := self._CPU.search(output):
            out["cpu_state"] = {"cpu_state_user": float(m[1]), "cpu_state_kernel": float(m[2]),
                                "cpu_state_idle": float(m[3])}
        if m := self._MEM.search(output):
            out["memory_usage"] = {"memory_usage_total_kb": int(m[1]),
                                   "memory_usage_used_kb": int(m[2]),
                                   "memory_usage_free_kb": int(m[3])}
        if m := self._STATUS.search(output):
            out["current_memory_status"] = m[1]
        return out

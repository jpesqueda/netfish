"""F5 BIG-IP: ``tmsh show ltm pool`` usando una plantilla TTP declarativa.

La plantilla vive en ``templates/tmsh_show_ltm_pool.ttp``; este módulo solo
define el esquema y un ``transform()`` mínimo.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, field_validator

from ...base import TemplateParser

_SUFFIX = {"K": 10**3, "M": 10**6, "G": 10**9, "T": 10**12}


def f5_counter(value: Any) -> int:
    """Convierte contadores abreviados de tmsh ('15.2K', '1.5M', '0') a int."""
    if isinstance(value, int):
        return value
    text = str(value).strip().upper()
    if text and text[-1] in _SUFFIX:
        return round(float(text[:-1]) * _SUFFIX[text[-1]])
    return int(float(text))


class PoolTraffic(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bits_in: int = 0
    bits_out: int = 0
    packets_in: int = 0
    packets_out: int = 0
    current_connections: int = 0
    maximum_connections: int = 0
    total_connections: int = 0

    @field_validator("*", mode="before")
    @classmethod
    def _counter(cls, v: Any) -> int:
        return f5_counter(v)


class LtmPool(BaseModel):
    model_config = ConfigDict(extra="forbid")

    availability: Literal["available", "offline", "unknown", "unavailable"]
    state: Literal["enabled", "disabled", "disabled-by-parent"]
    reason: str | None = None
    monitor: str | None = None
    minimum_active_members: int = 0
    current_active_members: int = 0
    available_members: int = 0
    total_members: int = 0
    total_requests: int = 0
    current_sessions: int = 0
    serverside: PoolTraffic = PoolTraffic()

    @field_validator("total_requests", mode="before")
    @classmethod
    def _counter(cls, v: Any) -> int:
        return f5_counter(v)


class TmshShowLtmPoolSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pool: dict[str, LtmPool]


_TRAFFIC_KEYS = set(PoolTraffic.model_fields)


class TmshShowLtmPool(TemplateParser):
    os = ("f5", "bigip", "tmsh")
    commands = (
        "tmsh show ltm pool",
        "show ltm pool",
        "tmsh show ltm pool {pool}",
        "show ltm pool {pool}",
    )
    schema = TmshShowLtmPoolSchema
    template_engine = "ttp"
    template = "tmsh_show_ltm_pool.ttp"

    def transform(self, raw: Any, **kwargs: Any) -> dict[str, Any]:
        pools: dict[str, Any] = {}
        for entry in (raw or {}).get("pools", []):
            entry = dict(entry)
            name = entry.pop("name")
            traffic = {k: entry.pop(k) for k in list(entry) if k in _TRAFFIC_KEYS}
            pools[name] = {**entry, "serverside": traffic}
        return {"pool": pools} if pools else {}

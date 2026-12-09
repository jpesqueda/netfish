"""Feature ``pool`` (F5 BIG-IP LTM): disponibilidad y miembros por pool."""

from __future__ import annotations

from typing import Any

from .base import Feature, register_feature


@register_feature
class Pool(Feature):
    name = "pool"
    commands = {"f5": ("tmsh show ltm pool",)}
    diff_exclude = ("*.serverside", "*.total_requests", "*.current_sessions")

    def build_f5(self, parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
        pools = parsed["tmsh show ltm pool"].get("pool", {})
        return {
            name: {
                "availability": p.get("availability"),
                "state": p.get("state"),
                "monitor": p.get("monitor"),
                "active_members": p.get("current_active_members"),
                "total_members": p.get("total_members"),
                "total_requests": p.get("total_requests"),
                "current_sessions": p.get("current_sessions"),
                "serverside": p.get("serverside"),
            }
            for name, p in pools.items()
        }

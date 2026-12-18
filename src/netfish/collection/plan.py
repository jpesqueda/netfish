"""Collection Plan Engine: what will be executed on each device, and why.

A :class:`CollectionPlan` is built per device **before** any command runs. It
merges every request (learn features, profile commands, custom commands, the
configuration backup) into one list of :class:`PlanItem` objects, one per
*distinct* command: requests the registry knows to be equivalent are merged
(deduplicated) and the item remembers every spelling and every requester.

Each item carries a decision:

* ``RUN`` - it will be executed;
* ``NOT_APPLICABLE`` - the platform, model, family or capability rules say it
  does not apply (evidence in ``reason``);
* ``UNSUPPORTED`` - the registry knows the command but not on this platform and
  it was requested by a profile for another platform list (kept for audit);
* ``SKIPPED`` - not executed on purpose (e.g. the device failed to connect).

After execution the item also records its :class:`~.status.CommandStatus`, the
command actually executed (it differs from the requested one when a verified
alternative was used), the number of attempts and a SHA-256 of the output.
The plan is stored in the snapshot manifest (``plans``) for audit.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .registry import CommandRegistry, get_registry
from .status import CommandStatus

DECISIONS = ("RUN", "NOT_APPLICABLE", "UNSUPPORTED", "SKIPPED")


@dataclass
class PlanItem:
    key: str
    command: str
    requested: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    required: bool = True
    decision: str = "RUN"
    reason: str = ""
    spec_id: str | None = None
    learn: list[str] = field(default_factory=list)
    requires: list[str] = field(default_factory=list)
    alternatives: list[str] = field(default_factory=list)
    cost: str = "normal"
    timeout: float | None = None
    #: 0.3.2: where ``timeout`` comes from: "explicit" (profile / command file: wins over
    #: the registry recommendation) or "registry" (recommended, at least the default)
    timeout_source: str | None = None
    sensitive: bool = False
    raw_only: bool = False
    # --- results ------------------------------------------------------------------
    status: CommandStatus | None = None
    executed: str | None = None
    attempts: int = 0
    duration: float = 0.0
    started_at: str | None = None
    checksum: str | None = None
    error: str | None = None

    @property
    def optional(self) -> bool:
        return not self.required

    @property
    def deduplicated(self) -> list[str]:
        """Requests merged into this item that were spelled differently."""
        return [r for r in self.requested if r != self.command]

    def add_request(self, command: str, source: str, *, required: bool) -> None:
        if command not in self.requested:
            self.requested.append(command)
        if source not in self.sources:
            self.sources.append(source)
        self.required = self.required or required

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "key": self.key, "command": self.command, "requested": list(self.requested),
            "sources": list(self.sources), "required": self.required,
            "decision": self.decision, "cost": self.cost, "sensitive": self.sensitive}
        for name in ("reason", "spec_id", "error", "started_at", "checksum", "executed"):
            value = getattr(self, name)
            if value:
                out[name] = value
        for name in ("learn", "requires", "alternatives"):
            value = getattr(self, name)
            if value:
                out[name] = list(value)
        if self.raw_only:
            out["raw_only"] = True
        if self.timeout:
            out["timeout"] = self.timeout
            if self.timeout_source:
                out["timeout_source"] = self.timeout_source
        if self.status is not None:
            out["status"] = self.status.value
            out["attempts"] = self.attempts
            out["duration"] = round(self.duration, 3)
        return out

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> PlanItem:
        item = cls(key=str(data["key"]), command=str(data["command"]),
                   requested=list(data.get("requested") or []),
                   sources=list(data.get("sources") or []),
                   required=bool(data.get("required", True)),
                   decision=str(data.get("decision", "RUN")), reason=data.get("reason", ""),
                   spec_id=data.get("spec_id"), learn=list(data.get("learn") or []),
                   requires=list(data.get("requires") or []),
                   alternatives=list(data.get("alternatives") or []),
                   cost=str(data.get("cost", "normal")), timeout=data.get("timeout"),
                   timeout_source=data.get("timeout_source"),
                   sensitive=bool(data.get("sensitive", False)),
                   raw_only=bool(data.get("raw_only", False)),
                   executed=data.get("executed"), attempts=int(data.get("attempts", 0)),
                   duration=float(data.get("duration", 0.0)),
                   started_at=data.get("started_at"), checksum=data.get("checksum"),
                   error=data.get("error"))
        if data.get("status"):
            item.status = CommandStatus(data["status"])
        return item


@dataclass
class CollectionPlan:
    device: str
    platform: str
    profile: str | None = None
    features: list[str] = field(default_factory=list)
    optional_features: list[str] = field(default_factory=list)
    items: list[PlanItem] = field(default_factory=list)
    #: features or profile entries that were dropped, with the reason
    skipped: list[str] = field(default_factory=list)
    #: True when capabilities were known when the plan was built
    capabilities_known: bool = False

    def item(self, key: str) -> PlanItem | None:
        return next((i for i in self.items if i.key == key), None)

    def to_run(self) -> list[PlanItem]:
        return [i for i in self.items if i.decision == "RUN"]

    def counts(self) -> dict[str, int]:
        out = {"planned": len(self.items), "to_run": len(self.to_run()),
               "requests": sum(len(i.requested) for i in self.items),
               "deduplicated": sum(len(i.requested) - 1 for i in self.items),
               "required": sum(1 for i in self.items if i.required and i.decision == "RUN"),
               "optional": sum(1 for i in self.items if i.optional and i.decision == "RUN")}
        for d in DECISIONS:
            out[d.lower()] = sum(1 for i in self.items if i.decision == d)
        for st in CommandStatus:
            n = sum(1 for i in self.items if i.status is st)
            if n:
                out[f"status_{st.value.lower()}"] = n
        return out

    def to_dict(self) -> dict[str, Any]:
        return {"device": self.device, "platform": self.platform, "profile": self.profile,
                "features": list(self.features),
                "optional_features": list(self.optional_features),
                "capabilities_known": self.capabilities_known,
                "skipped": list(self.skipped), "counts": self.counts(),
                "items": [i.to_dict() for i in self.items]}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> CollectionPlan:
        return cls(device=str(data.get("device", "")), platform=str(data.get("platform", "")),
                   profile=data.get("profile"), features=list(data.get("features") or []),
                   optional_features=list(data.get("optional_features") or []),
                   items=[PlanItem.from_dict(i) for i in data.get("items") or []],
                   skipped=list(data.get("skipped") or []),
                   capabilities_known=bool(data.get("capabilities_known", False)))


class PlanBuilder:
    """Accumulates requests for one device and merges equivalent commands."""

    def __init__(self, device: str, platform: str, *, profile: str | None = None,
                 registry: CommandRegistry | None = None) -> None:
        self.registry = registry or get_registry()
        self.plan = CollectionPlan(device=device, platform=platform, profile=profile)
        self._by_key: dict[str, PlanItem] = {}

    def request(self, command: str, source: str, *, required: bool = True,
                decision: str = "RUN", reason: str = "", timeout: float | None = None,
                sensitive: bool | None = None, cost: str | None = None) -> PlanItem:
        plat = self.plan.platform
        key = self.registry.key(plat, command)
        spec = self.registry.lookup(plat, command)
        item = self._by_key.get(key)
        if item is None:
            item = PlanItem(
                key=key, command=self.registry.canonical(plat, command), required=required,
                decision=decision, reason=reason, spec_id=spec.id if spec else None,
                learn=list(spec.learn) if spec else [],
                requires=list(spec.requires) if spec else [],
                alternatives=list(spec.alternatives) if spec else [],
                cost=spec.cost if spec else "normal",
                timeout=spec.timeout if spec else None,
                timeout_source="registry" if spec and spec.timeout else None,
                sensitive=self.registry.is_sensitive(plat, command),
                raw_only=bool(spec and spec.raw_only))
            self._by_key[key] = item
            self.plan.items.append(item)
        elif decision == "RUN" and item.decision != "RUN":
            # a requester that needs it wins over one that would skip it
            item.decision, item.reason = "RUN", ""
        item.add_request(" ".join(command.split()), source, required=required and
                         decision == "RUN")
        if timeout is not None:  # an explicit timeout replaces the registry recommendation
            item.timeout = timeout if item.timeout_source != "explicit" else max(
                item.timeout or 0, timeout)
            item.timeout_source = "explicit"
        if sensitive:
            item.sensitive = True
        if cost is not None and cost == "high":
            item.cost = "high"
        return item

    def build(self) -> CollectionPlan:
        # an item whose every requester is optional stays optional
        for item in self.plan.items:
            if item.decision != "RUN":
                item.required = False
        return self.plan


def build_plan(device: str, platform: str, *, features: Sequence[str] = (),
               optional_features: Iterable[str] = (), commands: Sequence[str] = (),
               profile: Any = None, backup_command: str | None = None,
               decide: Any = None, registry: CommandRegistry | None = None,
               capabilities_known: bool = False,
               command_timeouts: Mapping[str, float] | None = None) -> CollectionPlan:
    """Build the plan of one device.

    ``features`` are learn features (their commands come from the feature
    classes); ``optional_features`` are tolerated when the device lacks them.
    ``commands`` are custom commands (always required). ``profile`` is a
    :class:`~netfish.profiles.Profile`; its commands for ``platform`` are
    decided with ``decide(item) -> None | "optional: why" | reason`` (see
    :func:`netfish.snapshot.select_command`).
    """
    from ..ops import get_feature

    pb = PlanBuilder(device, platform, profile=getattr(profile, "name", None),
                     registry=registry)
    pb.plan.capabilities_known = capabilities_known
    opt = set(optional_features)
    for feat in features:
        try:
            cmds = get_feature(feat).commands_for(platform)
        except Exception:
            pb.plan.skipped.append(f"feature {feat}: not supported on {platform}")
            continue
        (pb.plan.optional_features if feat in opt else pb.plan.features).append(feat)
        for cmd in cmds:
            pb.request(cmd, f"feature:{feat}", required=feat not in opt)
    for cmd in commands:
        pb.request(cmd, "user", required=True,
                   timeout=(command_timeouts or {}).get(cmd))
    if profile is not None:
        for pc in profile.commands_for(platform):
            decision = decide(pc) if decide is not None else None
            timeout = getattr(pc, "timeout", None)
            sensitive = getattr(pc, "sensitive", False) or None
            cost = getattr(pc, "cost", None)
            src = f"profile:{profile.name}"
            if decision is None:
                pb.request(pc.command, src, required=not pc.optional, timeout=timeout,
                           sensitive=sensitive, cost=cost)
            elif decision.startswith("optional:"):
                pb.request(pc.command, src, required=False,
                           reason=decision.split(":", 1)[1].strip(), timeout=timeout,
                           sensitive=sensitive, cost=cost)
            else:
                pb.request(pc.command, src, required=False, decision="NOT_APPLICABLE",
                           reason=decision, timeout=timeout, sensitive=sensitive, cost=cost)
    if backup_command:
        pb.request(backup_command, "backup", required=True, sensitive=True)
    return pb.build()


__all__ = ["DECISIONS", "CollectionPlan", "PlanBuilder", "PlanItem", "build_plan"]

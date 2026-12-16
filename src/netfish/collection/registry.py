"""Command Intelligence: a declarative registry of read-only commands.

The registry answers, per platform:

* which canonical command a request refers to (``show interface status`` and
  ``show interfaces status`` are the same IOS command), so equivalent requests
  are executed once per collection cycle;
* which learn models (:mod:`netfish.ops` features) use the output;
* which parsers may read it, its cost, timeout and sensitivity;
* which capabilities it depends on and which verified alternatives exist.

Entries come from ``collection/data/commands.yaml`` (shipped with netfish), from
YAML files of third-party packages (entry point group ``netfish.commands``,
pointing to a package that contains ``commands.yaml``) and from
:meth:`CommandRegistry.register`. Commands used by a learn feature but missing
from the YAML are added automatically from the feature classes, so the registry
and the features never disagree about which command feeds which model.

Two requests are treated as the same command **only** when the registry says
so (same entry); unknown commands are only equal when their normalized text is
identical. Nothing is inferred from abbreviations that are not listed.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from importlib import resources
from importlib.metadata import entry_points
from pathlib import Path
from typing import Any

import yaml

from ..exceptions import NetfishError

log = logging.getLogger(__name__)

ENTRY_POINT_GROUP = "netfish.commands"
COSTS = ("low", "normal", "high")
OUTPUT_KINDS = ("table", "blocks", "text")
#: words that make a command sensitive even if the registry does not know it
_SENSITIVE_WORDS = ("running-config", "startup-config", "show configuration", "show run ",
                    "show tech")


class RegistryError(NetfishError, ValueError):
    """Invalid command registry entry."""


def normalize(command: str) -> str:
    """Lower case, collapsed spaces: ``'  Show  IP int '`` -> ``'show ip int'``."""
    return " ".join(command.strip().split()).lower()


@dataclass(frozen=True)
class CommandSpec:
    id: str
    command: str
    platforms: tuple[str, ...]
    aliases: tuple[str, ...] = ()
    alternatives: tuple[str, ...] = ()
    requires: tuple[str, ...] = ()
    learn: tuple[str, ...] = ()
    #: None = every available candidate; () = RAW evidence only
    parsers: tuple[str, ...] | None = None
    cost: str = "normal"
    timeout: float | None = None
    sensitive: bool = False
    output: str = "text"
    models: tuple[str, ...] = ()
    families: tuple[str, ...] = ()
    min_version: str | None = None
    description: str = ""
    #: "builtin", "feature" (synthesized from a learn feature), a plugin name or a path
    source: str = "builtin"

    @property
    def raw_only(self) -> bool:
        return self.parsers == ()

    def spellings(self) -> tuple[str, ...]:
        return (self.command, *self.aliases)

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "command": self.command, "platforms": list(self.platforms),
                "aliases": list(self.aliases), "alternatives": list(self.alternatives),
                "requires": list(self.requires), "learn": list(self.learn),
                "parsers": None if self.parsers is None else list(self.parsers),
                "cost": self.cost, "timeout": self.timeout, "sensitive": self.sensitive,
                "output": self.output, "min_version": self.min_version,
                "source": self.source}


def _spec(data: Mapping[str, Any], source: str) -> CommandSpec:
    known = {"id", "command", "platforms", "aliases", "alternatives", "requires", "learn",
             "parsers", "cost", "timeout", "sensitive", "output", "models", "families",
             "min_version", "description"}
    extra = set(data) - known
    if extra:
        raise RegistryError(f"{source}: unknown key(s) {sorted(extra)} in {dict(data)!r}")
    try:
        cid, command = str(data["id"]), str(data["command"])
    except KeyError as exc:
        raise RegistryError(f"{source}: entry without {exc.args[0]!r}: {dict(data)!r}") from exc
    plats = tuple(str(p).lower() for p in data.get("platforms") or ())
    if not plats:
        raise RegistryError(f"{source}: {cid}: 'platforms' is required")
    cost = str(data.get("cost", "normal"))
    if cost not in COSTS:
        raise RegistryError(f"{source}: {cid}: cost must be one of {COSTS}")
    output = str(data.get("output", "text"))
    if output not in OUTPUT_KINDS:
        raise RegistryError(f"{source}: {cid}: output must be one of {OUTPUT_KINDS}")
    from ..cli_activity import is_read_only

    for cmd in (command, *(data.get("aliases") or ()), *(data.get("alternatives") or ())):
        if not is_read_only(str(cmd)):
            raise RegistryError(f"{source}: {cid}: command is not read-only: {cmd!r}")
    parsers = data.get("parsers")
    timeout = data.get("timeout")
    return CommandSpec(
        id=cid, command=" ".join(command.split()), platforms=plats,
        aliases=tuple(" ".join(str(a).split()) for a in data.get("aliases") or ()),
        alternatives=tuple(" ".join(str(a).split()) for a in data.get("alternatives") or ()),
        requires=tuple(str(r) for r in data.get("requires") or ()),
        learn=tuple(str(x) for x in data.get("learn") or ()),
        parsers=None if parsers is None else tuple(str(p) for p in parsers),
        cost=cost, timeout=float(timeout) if timeout is not None else None,
        sensitive=bool(data.get("sensitive", False)), output=output,
        models=tuple(str(m) for m in data.get("models") or ()),
        families=tuple(str(f) for f in data.get("families") or ()),
        min_version=data.get("min_version"), description=str(data.get("description", "")),
        source=source)


def load_specs(text: str, source: str) -> list[CommandSpec]:
    try:
        data = yaml.safe_load(text) or []
    except yaml.YAMLError as exc:
        raise RegistryError(f"{source}: invalid YAML: {exc}") from exc
    if not isinstance(data, list):
        raise RegistryError(f"{source}: a command registry is a YAML list of entries")
    out = []
    for item in data:
        if not isinstance(item, Mapping):
            raise RegistryError(f"{source}: every entry must be a mapping, got {item!r}")
        out.append(_spec(item, source))
    return out


@dataclass
class CommandRegistry:
    """Platform-aware lookup of :class:`CommandSpec` entries."""

    load_builtin: bool = True
    load_entry_points: bool = True
    include_features: bool = True
    _by_platform: dict[str, dict[str, CommandSpec]] = field(default_factory=dict, init=False,
                                                            repr=False)
    _loaded: bool = field(default=False, init=False, repr=False)
    _lock: threading.RLock = field(default_factory=threading.RLock, init=False, repr=False)

    # ------------------------------------------------------------------ #
    def _ensure(self) -> None:
        if self._loaded:
            return
        with self._lock:
            if self._loaded:
                return
            self._loaded = True
            if self.load_builtin:
                text = resources.files(__package__).joinpath("data/commands.yaml") \
                    .read_text(encoding="utf-8")
                for spec in load_specs(text, "builtin"):
                    self.register(spec)
            if self.load_entry_points:
                for ep in entry_points(group=ENTRY_POINT_GROUP):
                    try:
                        text = resources.files(ep.value).joinpath("commands.yaml") \
                            .read_text(encoding="utf-8")
                        for spec in load_specs(text, f"plugin:{ep.name}"):
                            self.register(spec)
                    except Exception:  # a broken plugin never breaks collection
                        log.exception("command registry plugin %s could not be loaded",
                                      ep.name)
            if self.include_features:
                self._from_features()

    def _from_features(self) -> None:
        from ..ops import _FEATURES, list_features  # type: ignore[attr-defined]

        list_features()  # loads feature entry points
        for name, cls in sorted(_FEATURES.items()):
            for plat, cmds in cls.commands.items():
                plats = (plat,) if plat != "*" else tuple(self._by_platform)
                for p in plats:
                    for cmd in cmds:
                        spec = self.lookup(p, cmd)
                        if spec is None:
                            spec = CommandSpec(id=f"feature.{normalize(cmd).replace(' ', '_')}",
                                               command=" ".join(cmd.split()), platforms=(p,),
                                               source="feature")
                        if name not in spec.learn:
                            spec = replace(spec, learn=(*spec.learn, name))
                        self._index(p, spec)

    def _index(self, platform: str, spec: CommandSpec) -> None:
        table = self._by_platform.setdefault(platform, {})
        for spelling in spec.spellings():
            key = normalize(spelling)
            old = table.get(key)
            if old is not None and old.id != spec.id and old.source != "feature":
                log.debug("registry: %s %r redefined (%s -> %s)", platform, key, old.id,
                          spec.id)
            table[key] = spec

    def register(self, spec: CommandSpec) -> CommandSpec:
        """Add (or replace, per platform) an entry."""
        with self._lock:
            for plat in spec.platforms:
                self._index(plat, spec)
        return spec

    def load_file(self, path: str | Path) -> list[CommandSpec]:
        """Register the entries of a user YAML file."""
        p = Path(path)
        specs = load_specs(p.read_text(encoding="utf-8-sig"), str(p))
        self._ensure()
        for spec in specs:
            self.register(spec)
        return specs

    # ------------------------------------------------------------------ #
    def lookup(self, platform: str | None, command: str) -> CommandSpec | None:
        """The entry for ``command`` on ``platform`` (by canonical name or alias)."""
        if platform is None:
            return None
        if not self._loaded:
            self._ensure()
        return self._by_platform.get(platform.lower(), {}).get(normalize(command))

    def key(self, platform: str | None, command: str) -> str:
        """Equivalence key: two commands are executed once when their keys are equal."""
        spec = self.lookup(platform, command)
        return f"id:{spec.id}" if spec is not None else f"raw:{normalize(command)}"

    def canonical(self, platform: str | None, command: str) -> str:
        """The command to execute for ``command`` (its canonical spelling when known)."""
        spec = self.lookup(platform, command)
        return spec.command if spec is not None else " ".join(command.split())

    def equivalent(self, platform: str | None, a: str, b: str) -> bool:
        return self.key(platform, a) == self.key(platform, b)

    def learn_features(self, platform: str | None, command: str) -> tuple[str, ...]:
        spec = self.lookup(platform, command)
        return spec.learn if spec is not None else ()

    def is_sensitive(self, platform: str | None, command: str) -> bool:
        spec = self.lookup(platform, command)
        if spec is not None and spec.sensitive:
            return True
        text = normalize(command) + " "
        return any(word in text for word in _SENSITIVE_WORDS)

    def specs(self, platform: str | None = None) -> list[CommandSpec]:
        """Unique entries, for one platform or all of them."""
        self._ensure()
        seen: dict[tuple[str, str], CommandSpec] = {}
        for plat, table in sorted(self._by_platform.items()):
            if platform is not None and plat != platform:
                continue
            for spec in table.values():
                seen.setdefault((spec.id, spec.command), spec)
        return sorted(seen.values(), key=lambda s: (s.id, s.command))

    def platforms(self) -> list[str]:
        self._ensure()
        return sorted(self._by_platform)


_default: CommandRegistry | None = None
_default_lock = threading.Lock()


def get_registry() -> CommandRegistry:
    """The shared registry (lazy, thread-safe)."""
    global _default
    if _default is None:
        with _default_lock:
            if _default is None:
                _default = CommandRegistry()
    return _default


def detect_features(platform: str | None, commands: Iterable[str], *,
                    registry: CommandRegistry | None = None) -> dict[str, dict[str, Any]]:
    """Learn models that can be built from the RAW outputs of ``commands``.

    Returns ``feature -> {"complete": bool, "have": [...], "missing": [...]}``
    for every feature with at least one of its commands available. A model built
    with ``complete=False`` is partial and must be reported as such.
    """
    from ..ops import _FEATURES, list_features  # type: ignore[attr-defined]

    if not platform:
        return {}
    reg = registry or get_registry()
    keys = {reg.key(platform, c): c for c in commands}
    out: dict[str, dict[str, Any]] = {}
    list_features()
    for name, cls in sorted(_FEATURES.items()):
        try:
            needed = cls.commands_for(platform)
        except Exception:
            continue
        have = [c for c in needed if reg.key(platform, c) in keys]
        if not have:
            continue
        missing = [c for c in needed if c not in have]
        out[name] = {"complete": not missing, "have": have, "missing": missing}
    return out


__all__ = ["CommandRegistry", "CommandSpec", "RegistryError", "detect_features",
           "get_registry", "load_specs", "normalize"]

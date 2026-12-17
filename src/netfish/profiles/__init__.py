"""Activity profiles: what to collect for a kind of change.

A profile is a YAML file::

    name: upgrade
    description: Software upgrade validation
    platforms: [ios, iosxe, nxos]       # optional, empty = any platform
    features: [interface, platform]     # learned (structured) features
    commands:                           # raw commands, per platform ("*" = all)
      "*":
        - show version
      iosxe:
        - show boot
        - command: show interfaces status
          optional: true                # skipped if this device rejects it
          compare: false                # evidence only (default for profile commands)
    backup: true                        # also save the running configuration
    validation: {}                      # reserved for the validation engine

Built-in profiles ship with netfish (``netfish profiles list``); ``--profile``
also accepts a path to your own YAML. Profiles are validated before any
connection is opened, and only read-only commands are accepted.
"""

from __future__ import annotations

from collections.abc import Mapping
from importlib import resources
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from ..exceptions import NetfishError

_DATA = "data"


class ProfileError(NetfishError, ValueError):
    """Invalid or unknown activity profile."""


class ProfileCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    command: str
    #: skip (instead of fail) when the device rejects the command
    optional: bool = False
    #: diff this command's raw output between PRE and POST. Profile commands are
    #: evidence only by default: raw text of most show commands carries counters,
    #: timers and timestamps that change on every run.
    compare: bool = False
    #: 0.3.0 smart selection: run only when these capabilities are ENABLED.
    #: DISABLED / NOT_CONFIGURED / UNSUPPORTED -> not applicable (skipped);
    #: unknown -> run as optional.
    requires: tuple[str, ...] = ()
    #: run only on these hardware models / families (fnmatch, case-insensitive)
    models: tuple[str, ...] = ()
    families: tuple[str, ...] = ()
    #: 0.3.1 (all optional, default from the command registry):
    #: low | normal | high - output size / CPU cost on the device
    cost: str | None = None
    #: output may contain secrets: stored only as the configuration backup,
    #: never shown in reports
    sensitive: bool | None = None
    #: per-command timeout in seconds (used when larger than the run timeout)
    timeout: float | None = None

    @field_validator("cost")
    @classmethod
    def _cost(cls, value: str | None) -> str | None:
        if value is not None and value not in ("low", "normal", "high"):
            raise ValueError("cost must be low, normal or high")
        return value

    @property
    def classification(self) -> str:
        """Required / Optional / Capability dependent / High cost / Sensitive."""
        if self.sensitive:
            return "Sensitive"
        if self.requires:
            return "Capability dependent"
        if self.cost == "high":
            return "High cost"
        return "Optional" if self.optional else "Required"


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    description: str = ""
    platforms: list[str] = Field(default_factory=list)
    features: list[str] = Field(default_factory=list)
    #: 0.3.0: features whose failure because the device lacks them is a skip
    optional_features: list[str] = Field(default_factory=list)
    commands: dict[str, list[ProfileCommand]] = Field(default_factory=dict)
    backup: bool = False
    validation: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _required_features_alias(cls, data: Any) -> Any:
        """``required_features`` (0.3.0 spelling) is an alias of ``features``."""
        if isinstance(data, Mapping) and "required_features" in data:
            data = dict(data)
            extra = data.pop("required_features") or []
            data["features"] = list(dict.fromkeys([*(data.get("features") or []), *extra]))
        return data

    @field_validator("commands", mode="before")
    @classmethod
    def _normalize_commands(cls, value: Any) -> Any:
        if value is None:
            return {}
        if isinstance(value, list):
            value = {"*": value}
        if not isinstance(value, Mapping):
            raise ValueError("commands must be a list or a mapping of platform -> list")
        out: dict[str, list[Any]] = {}
        for plat, items in value.items():
            if not isinstance(items, list):
                raise ValueError(f"commands for {plat!r} must be a list")
            out[str(plat).lower()] = [
                {"command": i} if isinstance(i, str) else i for i in items]
        return out

    @field_validator("platforms", mode="before")
    @classmethod
    def _lower(cls, value: Any) -> Any:
        return [str(p).lower() for p in value or []]

    # ------------------------------------------------------------------ #
    def commands_for(self, os: str) -> list[ProfileCommand]:
        """Commands for a device OS: the ``"*"`` list plus the OS-specific one."""
        seen: dict[str, ProfileCommand] = {}
        for item in self.commands.get("*", []):
            seen.setdefault(item.command, item)
        for item in self.commands.get(os.lower(), []):
            seen[item.command] = item  # the platform-specific entry wins
        return list(seen.values())

    @property
    def needs_capabilities(self) -> bool:
        return any(c.requires for cmds in self.commands.values() for c in cmds)

    def all_commands(self) -> list[str]:
        return list(dict.fromkeys(c.command for cmds in self.commands.values() for c in cmds))

    def check(self) -> Profile:
        """Semantic checks: known features and platforms, read-only commands."""
        from ..cli_activity import is_read_only
        from ..inventory import PLATFORM_ALIASES
        from ..ops import list_features

        problems: list[str] = []
        known = set(list_features())
        problems += [f"unknown feature {f!r} (available: {', '.join(sorted(known))})"
                     for f in self.features if f not in known]
        plats = set(PLATFORM_ALIASES.values())
        problems += [f"unknown platform {p!r}" for p in self.platforms if p not in plats]
        problems += [f"unknown platform {p!r} in commands" for p in self.commands
                     if p != "*" and p not in plats]
        problems += [f"command is not read-only: {c!r}" for c in self.all_commands()
                     if not is_read_only(c)]
        problems += [f"unknown feature {f!r} in optional_features"
                     for f in self.optional_features if f not in known]
        from ..capabilities import CAPABILITIES
        problems += [f"unknown capability {r!r} in 'requires' of {c.command!r}"
                     for cmds in self.commands.values() for c in cmds for r in c.requires
                     if r not in CAPABILITIES]
        if problems:
            raise ProfileError(f"profile {self.name!r}: " + "; ".join(problems))
        return self


def _builtin_dir() -> Any:
    return resources.files(__package__).joinpath(_DATA)


def list_profiles() -> list[Profile]:
    """Built-in profiles, sorted by name."""
    out = []
    for entry in sorted(_builtin_dir().iterdir(), key=lambda e: e.name):
        if entry.name.endswith(".yaml"):
            out.append(_parse(entry.read_text(encoding="utf-8"), entry.name))
    return out


def _parse(text: str, source: str) -> Profile:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ProfileError(f"{source}: invalid YAML: {exc}") from exc
    if not isinstance(data, Mapping):
        raise ProfileError(f"{source}: a profile must be a YAML mapping")
    try:
        return Profile.model_validate(data).check()
    except ValidationError as exc:
        details = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
        raise ProfileError(f"{source}: {details}") from exc


def load_profile(name_or_path: str | Path) -> Profile:
    """A built-in profile by name, or a profile YAML file by path."""
    text = str(name_or_path)
    path = Path(text)
    if path.suffix.lower() in (".yaml", ".yml") or path.is_file():
        if not path.is_file():
            raise ProfileError(f"profile file not found: {path}")
        return _parse(path.read_text(encoding="utf-8-sig"), path.name)
    entry = _builtin_dir().joinpath(f"{text.lower()}.yaml")
    if not entry.is_file():
        names = ", ".join(p.name for p in list_profiles())
        raise ProfileError(f"unknown profile {text!r}; built-in profiles: {names}")
    return _parse(entry.read_text(encoding="utf-8"), entry.name)


#: Command that prints the running configuration, per platform.
BACKUP_COMMANDS: dict[str, str] = {
    "ios": "show running-config",
    "iosxe": "show running-config",
    "nxos": "show running-config",
    "iosxr": "show running-config",
    "eos": "show running-config",
    "asa": "show running-config",
    "junos": "show configuration | display set",
}

__all__ = ["BACKUP_COMMANDS", "Profile", "ProfileCommand", "ProfileError", "list_profiles",
           "load_profile"]

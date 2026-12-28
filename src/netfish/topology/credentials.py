"""Credential profiles for topology discovery (0.3.3).

::

    credential_profiles:
      corporate:
        username: "%ENV{NET_USER}"
        password: "%KEYRING{corporate:admin}"
      discovery_only:
        connection_allowed: false

    assignments:
      - {category: "Access Point", profile: discovery_only}
      - {scope: 10.10.0.0/16, profile: corporate}

Precedence is deterministic:

1. **any** matching assignment whose profile has ``connection_allowed: false`` wins: a
   prohibition is never overridden by a more specific credential;
2. otherwise the most specific matching assignment: ``device`` > ``hostname`` pattern >
   ``scope`` (longest prefix first) > ``site`` > ``family`` > ``category`` > ``vendor``;
3. between equals, the first one in the file;
4. without a match, the profile called ``default``, if there is one.

An assignment may combine keys (all must match); its most specific key ranks it.

Secrets are markers (``%ENV{}``, ``%KEYRING{}`` - Windows Credential Manager -,
``%ASK{}``), resolved only when a device is about to be contacted and held in
:class:`~pydantic.SecretStr`; plain-text passwords are refused. Another secret store can
be plugged in with :func:`register_secret_provider` (``%NAME{reference}``); netfish ships
no vault integration.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import SecretStr

from ..exceptions import CredentialError, TestbedError
from ..testbed import resolve_value
from .filters import field_matches
from .models import DeviceNode

SecretProvider = Callable[[str], str]
_PROVIDERS: dict[str, SecretProvider] = {}
_ANY_MARKER = re.compile(r"%([A-Z][A-Z0-9_]*)\{([^}]*)\}")
_BUILTIN = ("ENV", "KEYRING", "ASK")
#: assignment key -> rank (higher = more specific)
_RANK = {"device": 7, "hostname": 6, "scope": 5, "site": 4, "family": 3, "category": 2,
         "vendor": 1}
_PROFILE_KEYS = {"username", "password", "enable_password", "connection_allowed", "description"}


def register_secret_provider(name: str, provider: SecretProvider) -> None:
    """Resolve ``%NAME{reference}`` markers with ``provider(reference)``."""
    if not re.fullmatch(r"[A-Z][A-Z0-9_]*", name) or name in _BUILTIN:
        raise ValueError(f"invalid secret provider name {name!r}")
    _PROVIDERS[name] = provider


def _resolve(value: str, where: str) -> str:
    def ext(m: re.Match[str]) -> str:
        kind, ref = m.group(1), m.group(2)
        if kind in _BUILTIN:
            return m.group(0)
        if kind not in _PROVIDERS:
            raise CredentialError(f"{where}: no secret provider is registered for %{kind}{{}}")
        return _PROVIDERS[kind](ref)

    return resolve_value(_ANY_MARKER.sub(ext, value), where=where)


@dataclass
class ResolvedCredential:
    profile: str
    username: str
    password: SecretStr | None = None
    enable_password: SecretStr | None = None


@dataclass
class Assignment:
    profile: str
    match: dict[str, str]
    order: int

    @property
    def rank(self) -> tuple[int, int, int]:
        prefix = ipaddress.ip_network(self.match["scope"], strict=False).prefixlen \
            if "scope" in self.match else 0
        return max(_RANK[k] for k in self.match), prefix, -self.order

    def matches(self, node: DeviceNode, address: str | None) -> bool:
        for k, v in self.match.items():
            if k == "device":
                ok = v in (node.id, node.hostname, address)
            elif k == "scope":
                try:
                    ok = bool(address) and ipaddress.ip_address(str(address)) in \
                        ipaddress.ip_network(v, strict=False)
                except ValueError:
                    ok = False
            else:
                ok = field_matches(node, k, v)
            if not ok:
                return False
        return True


@dataclass
class CredentialProfiles:
    profiles: dict[str, dict[str, Any]] = field(default_factory=dict)
    assignments: list[Assignment] = field(default_factory=list)
    _cache: dict[str, ResolvedCredential] = field(default_factory=dict, repr=False)

    @classmethod
    def load(cls, path: str | Path) -> CredentialProfiles:
        import yaml

        p = Path(path)
        try:
            data = yaml.safe_load(p.read_text(encoding="utf-8-sig")) or {}
        except (OSError, yaml.YAMLError) as exc:
            raise TestbedError(f"{p}: cannot read the credential profiles: {exc}") from exc
        return cls.from_dict(data, str(p))

    @classmethod
    def from_dict(cls, data: Any, where: str = "credential profiles") -> CredentialProfiles:
        if not isinstance(data, Mapping) or set(data) - {"credential_profiles", "assignments"}:
            raise TestbedError(f"{where}: expected 'credential_profiles:' and 'assignments:'")
        out = cls()
        for name, prof in (data.get("credential_profiles") or {}).items():
            if not isinstance(prof, Mapping) or set(prof) - _PROFILE_KEYS:
                raise TestbedError(f"{where}: {name}: only {', '.join(sorted(_PROFILE_KEYS))}")
            if not isinstance(prof.get("connection_allowed", True), bool):
                raise TestbedError(f"{where}: {name}.connection_allowed must be true or false")
            for k in ("password", "enable_password"):
                if prof.get(k) and not _ANY_MARKER.fullmatch(str(prof[k])):
                    raise CredentialError(
                        f"{where}: {name}.{k}: plain-text secret. Use %ENV{{VAR}}, "
                        "%KEYRING{service:user} or %ASK{}")
            if prof.get("connection_allowed", True) and not prof.get("username"):
                raise TestbedError(f"{where}: {name}: needs a username (or "
                                   "connection_allowed: false)")
            out.profiles[str(name)] = dict(prof)
        for i, a in enumerate(data.get("assignments") or []):
            if not isinstance(a, Mapping) or "profile" not in a or set(a) - {"profile", *_RANK} \
                    or len(a) < 2:
                raise TestbedError(f"{where}: assignments[{i}]: needs 'profile' and at least one "
                                   f"of {', '.join(_RANK)}")
            if a["profile"] not in out.profiles:
                raise TestbedError(f"{where}: assignments[{i}]: unknown profile "
                                   f"{a['profile']!r}")
            match = {str(k): str(v) for k, v in a.items() if k != "profile"}
            if "scope" in match:
                try:
                    ipaddress.ip_network(match["scope"], strict=False)
                except ValueError as exc:
                    raise TestbedError(f"{where}: assignments[{i}].scope: {exc}") from exc
            out.assignments.append(Assignment(str(a["profile"]), match, i))
        return out

    # ------------------------------------------------------------------ #
    def allowed(self, profile: str) -> bool:
        return bool(self.profiles[profile].get("connection_allowed", True))

    def profile_for(self, node: DeviceNode, address: str | None = None) -> str | None:
        """Name of the profile that applies to ``node`` (see the module precedence)."""
        found = [a for a in self.assignments
                 if a.matches(node, address or node.management_ip)]
        denied = [a for a in found if not self.allowed(a.profile)]
        best = max(denied or found, key=lambda a: a.rank, default=None)
        if best is not None:
            return best.profile
        return "default" if "default" in self.profiles else None

    def resolve(self, profile: str) -> ResolvedCredential:
        """Read the secrets of ``profile`` (once per run)."""
        if profile not in self._cache:
            p = self.profiles[profile]
            if not self.allowed(profile):
                raise CredentialError(f"profile {profile!r} does not allow connections")
            where = f"credential_profiles.{profile}"

            def secret(key: str) -> SecretStr | None:
                return SecretStr(_resolve(str(p[key]), f"{where}.{key}")) if p.get(key) else None

            self._cache[profile] = ResolvedCredential(
                profile, _resolve(str(p["username"]), f"{where}.username"), secret("password"),
                secret("enable_password"))
        return self._cache[profile]


__all__ = ["Assignment", "CredentialProfiles", "ResolvedCredential", "SecretProvider",
           "register_secret_provider"]

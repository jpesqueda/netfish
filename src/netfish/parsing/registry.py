"""Parser Registry: one view of every parser backend (0.3.2).

Each :class:`ParserInfo` describes one parser for one platform and command:
ID, command, canonical command and verified aliases, vendor, OS, platforms,
tested hardware, backend, parser version, netfish schema, source, license,
priority, supported fields and known limitations.

The registry is *built*, not maintained by hand: it reads the native parser
engine, the Genie-derived parsers, third-party plugins (entry points), the
user-defined parser directories, the NTC Templates index and - only when
installed - Genie. Registering a parser in any of those places makes it appear
here; the netfish core is never modified.

Theoretical availability (a parser exists for that platform and command) is
not proof of compatibility with a real output: ``netfish parser test --raw``
checks a RAW file, and only fixtures in ``tests/fixtures`` count as tested.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from ..engine import normalize_command

#: default priority per backend (lower is tried first); the parser order is configurable
BACKEND_PRIORITY = {"user": 10, "native": 20, "genie_native": 30, "plugin": 40, "ntc": 50,
                    "genie": 60}
VENDOR = {"ios": "cisco", "iosxe": "cisco", "nxos": "cisco", "iosxr": "cisco", "asa": "cisco",
          "eos": "arista", "arista": "arista", "f5": "f5", "bigip": "f5", "tmsh": "f5",
          "junos": "juniper", "panos": "paloalto", "fortios": "fortinet"}
LICENSES = {"native": "Apache-2.0 (netfish)", "genie_native": "Apache-2.0 (genieparser-derived)",
            "ntc": "Apache-2.0 (ntc-templates)", "genie": "Apache-2.0 (genieparser)"}


@dataclass(frozen=True)
class ParserInfo:
    id: str
    command: str
    os: str
    backend: str
    canonical_command: str | None = None
    aliases: tuple[str, ...] = ()
    vendor: str = ""
    platforms: tuple[str, ...] = ()
    hardware: tuple[str, ...] = ()
    os_versions: tuple[str, ...] = ()
    parser_version: str | None = None
    schema: str | None = None
    schema_version: str | None = None
    source: str = ""
    license: str = ""
    priority: int = 50
    fields: tuple[str, ...] = ()
    limitations: tuple[str, ...] = ()
    primary_key: tuple[str, ...] = ()
    tested: tuple[str, ...] = ()
    provenance: dict[str, Any] | None = field(default=None, compare=False, hash=False)

    @property
    def normalization_version(self) -> str | None:
        """Version of the netfish normalization applied to this parser's output."""
        from ..normalize import NORMALIZATION_VERSION

        return str(NORMALIZATION_VERSION) if self.schema else None

    @property
    def evidence_level(self) -> str:
        """What backs this parser: never claims real devices netfish was not tested on.

        ``fixture`` (netfish test fixtures of RAW outputs), ``upstream-fixture``
        (Genie-derived: the upstream genieparser unit tests), ``none``.
        """
        if self.tested:
            return "fixture"
        if self.backend == "genie_native" and self.provenance:
            return "upstream-fixture"
        return "none"

    @property
    def compatibility_status(self) -> str:
        """``verified`` (fixtures pass in the test suite), ``derived`` or ``declared``."""
        if self.tested:
            return "verified"
        if self.backend == "genie_native":
            return "derived"
        return "declared"

    def to_dict(self) -> dict[str, Any]:
        out = {k: getattr(self, k) for k in self.__dataclass_fields__}
        out.update(normalization_version=self.normalization_version,
                   evidence_level=self.evidence_level,
                   compatibility_status=self.compatibility_status)
        for k, v in list(out.items()):
            if isinstance(v, tuple):
                out[k] = list(v)
        return out


def _version(dist: str) -> str | None:
    try:
        from importlib.metadata import version

        return version(dist)
    except Exception:
        return None


def _schema_meta(os_name: str, command: str, backend: str
                 ) -> tuple[str | None, str | None, tuple[str, ...], tuple[str, ...]]:
    from .schemas import get_catalog

    entry = get_catalog().lookup(os_name, command)
    if entry is None or backend not in entry.sources:
        return None, None, (), ()
    m = re.search(r"\.v(\d+)$", entry.schema)
    return entry.schema, m.group(1) if m else None, entry.primary_key, tuple(entry.fields)


def _fixtures() -> dict[tuple[str, str], list[str]]:
    """(os, command) -> fixture names shipped in tests/fixtures (when available)."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[3] / "tests" / "fixtures"
    out: dict[tuple[str, str], list[str]] = {}
    if not root.is_dir():
        return out
    for os_dir in root.iterdir():
        if not os_dir.is_dir():
            continue
        for cmd_dir in os_dir.iterdir():
            if cmd_dir.is_dir():
                out[(os_dir.name, cmd_dir.name.replace("_", " "))] = sorted(
                    p.name for p in cmd_dir.iterdir() if p.is_dir())
    return out


def _registry_spec(os_name: str, command: str) -> Any:
    from ..collection.registry import get_registry

    return get_registry().lookup(os_name, command)


def _engine_entries(engine: Any, backend_of: Any) -> list[ParserInfo]:
    fixtures = _fixtures()
    out: list[ParserInfo] = []
    for os_key, routes in sorted(engine._routes.items()):
        for route in routes:
            cls = route.parser
            backend = backend_of(cls)
            cmd = route.pattern
            spec = _registry_spec(os_key, cmd) if "{" not in cmd else None
            schema, sver, pk, fields = _schema_meta(os_key, cmd, backend)
            schema = schema or getattr(cls, "schema_id", None)
            prov = cls.provenance() if hasattr(cls, "provenance") else None
            ver = _version("netfish") if backend in ("native", "genie_native") else _version(
                cls.__module__.split(".")[0])
            out.append(ParserInfo(
                id=f"{backend}:{cls.__module__}.{cls.__name__}", command=cmd, os=os_key,
                backend=backend, canonical_command=spec.command if spec else None,
                aliases=tuple(a for a in (spec.spellings() if spec else ()) if a != cmd),
                vendor=VENDOR.get(os_key, ""), platforms=tuple(cls.os),
                hardware=tuple(getattr(cls, "tested_on", ()) or ()),
                parser_version=ver, schema=schema, schema_version=sver,
                source=(prov or {}).get("url") or cls.__module__,
                license=getattr(cls, "license", None) or LICENSES.get(backend, "plugin"),
                priority=BACKEND_PRIORITY.get(backend, 50),
                fields=fields or tuple(getattr(getattr(cls, "schema", None), "model_fields", {})
                                       or ()),
                limitations=tuple(getattr(cls, "limitations", ()) or ()), primary_key=pk,
                tested=tuple(fixtures.get((os_key, normalize_command(cmd)), ())),
                provenance=prov))
    return out


class ParserRegistry:
    """Read-only, rebuilt on demand from the backends (cheap; no device access)."""

    def entries(self, *, include_ntc: bool = False, os_name: str | None = None,
                backend: str | None = None) -> list[ParserInfo]:
        from ..engine import get_engine
        from ..genie_derived import get_engine as genie_engine

        out = _engine_entries(get_engine(), lambda c: "native" if c.__module__.startswith(
            "netfish.") else "plugin")
        out += _engine_entries(genie_engine(), lambda c: "genie_native")
        out += self._user_entries()
        if include_ntc or backend == "ntc":
            out += self._ntc_entries(os_name)
        if os_name:
            out = [e for e in out if e.os == os_name or os_name in e.platforms]
        if backend:
            out = [e for e in out if e.backend == backend]
        return sorted(out, key=lambda e: (e.os, normalize_command(e.command), e.priority))

    @staticmethod
    def _user_entries() -> list[ParserInfo]:
        from .user import get_user_parsers

        out = []
        for up in get_user_parsers().load().parsers:
            for plat in up.platforms or ("*",):
                schema, sver, pk, fields = _schema_meta(plat, up.command, "user")
                out.append(ParserInfo(
                    id=up.name, command=up.command, os=plat, backend="user",
                    aliases=up.aliases, vendor=VENDOR.get(plat, ""), platforms=up.platforms,
                    parser_version=up.version, schema=up.schema or schema,
                    schema_version=sver, source=str(up.path), license=up.license,
                    priority=up.priority, primary_key=up.primary_key or pk, fields=fields,
                    limitations=up.limitations))
        return out

    @staticmethod
    def _ntc_entries(os_name: str | None) -> list[ParserInfo]:
        from .selector import NTC_PLATFORMS, _ntc_index, ntc_available

        if not ntc_available():
            return []
        try:
            index = _ntc_index().index
        except Exception:
            return []
        ver = _version("ntc-templates") or _version("ntc_templates")
        wanted = {os_name: NTC_PLATFORMS[os_name]} if os_name in NTC_PLATFORMS else (
            {} if os_name else dict(NTC_PLATFORMS))
        out = []
        for row in list(index.index)[1:]:
            tpl, plat = str(row["Template"]).strip(), str(row["Platform"]).strip()
            for nf_os, ntc_plat in wanted.items():
                if plat != ntc_plat or not tpl.startswith(ntc_plat + "_"):
                    continue
                cmd = tpl[len(ntc_plat) + 1:].rsplit(".", 1)[0].replace("_", " ")
                schema, sver, pk, _f = _schema_meta(nf_os, cmd, "ntc")
                out.append(ParserInfo(
                    id=f"ntc:{tpl}", command=cmd, os=nf_os, backend="ntc",
                    vendor=VENDOR.get(nf_os, ""), platforms=(nf_os,), parser_version=ver,
                    schema=schema, schema_version=sver, source=f"ntc-templates/{tpl}",
                    license=LICENSES["ntc"], priority=BACKEND_PRIORITY["ntc"],
                    primary_key=pk))
        return out

    def find(self, os_name: str, command: str) -> list[ParserInfo]:
        """Every parser that can read ``command`` on ``os_name``, in selection order."""
        from .selector import get_selector

        sel = get_selector()
        spec = _registry_spec(os_name, command)
        spellings = [command, *[s for s in (spec.spellings() if spec else ())
                                if s.lower() != command.lower()]]
        found: list[ParserInfo] = []
        seen: set[str] = set()
        for spelling in spellings:
            for cand in sel.available(os_name, spelling):
                info = self._describe(cand, os_name, spelling, sel)
                if info is not None and info.id not in seen:
                    seen.add(info.id)
                    found.append(info)
        order = {c: i for i, c in enumerate(sel.order)}
        return sorted(found, key=lambda e: (order.get(e.backend, 99), e.priority))

    @staticmethod
    def _describe(cand: str, os_name: str, command: str, sel: Any) -> ParserInfo | None:
        from .selector import NTC_PLATFORMS, _ntc_index

        schema, sver, pk, fields = _schema_meta(os_name, command, cand)
        spec = _registry_spec(os_name, command)
        base: dict[str, Any] = {"command": command, "os": os_name, "backend": cand,
                "canonical_command": spec.command if spec else None,
                "aliases": tuple(a for a in (spec.spellings() if spec else ())
                                 if a != command),
                "vendor": VENDOR.get(os_name, ""), "schema": schema,
                "schema_version": sver, "primary_key": pk, "fields": fields,
                "priority": BACKEND_PRIORITY.get(cand, 50)}
        if cand in ("native", "plugin"):
            route = sel._engine_route(os_name, command)
            if route is None:
                return None
            cls = route[0]
            return ParserInfo(id=f"{cand}:{cls.__module__}.{cls.__name__}",
                              platforms=tuple(cls.os), source=cls.__module__,
                              license=LICENSES.get(cand, "plugin"),
                              parser_version=_version("netfish"), **base)
        if cand == "genie_native":
            cls, _ = sel._genie_native_route(os_name, command)
            prov = cls.provenance()
            return ParserInfo(id=f"genie_native:{cls.__module__}.{cls.__name__}",
                              platforms=tuple(cls.os), source=prov["url"],
                              license=LICENSES["genie_native"],
                              parser_version=_version("netfish"),
                              hardware=tuple(cls.tested_on), limitations=tuple(cls.limitations),
                              provenance=prov, **{**base, "schema": base["schema"] or
                                                  cls.schema_id})
        if cand == "user":
            up = sel._user_parser(os_name, command)
            return ParserInfo(id=up.name, platforms=up.platforms, source=str(up.path),
                              license=up.license, parser_version=up.version,
                              **{**base, "schema": up.schema or base["schema"],
                                 "primary_key": up.primary_key or pk})
        if cand == "ntc":
            idx = _ntc_index()
            row = idx.index.GetRowMatch({"Command": command,
                                         "Platform": NTC_PLATFORMS[os_name]})
            tpl = str(idx.index.index[row]["Template"]).strip() if row else "?"
            return ParserInfo(id=f"ntc:{tpl}", platforms=(os_name,),
                              source=f"ntc-templates/{tpl}", license=LICENSES["ntc"],
                              parser_version=_version("ntc-templates"), **base)
        if cand == "genie":
            return ParserInfo(id="genie:genie.libs.parser", platforms=(os_name,),
                              source="genie.libs.parser (optional backend)",
                              license=LICENSES["genie"],
                              parser_version=_version("genie.libs.parser"), **base)
        return None

    def coverage(self, os_name: str, commands: Iterable[str]) -> list[dict[str, Any]]:
        """Theoretical parser coverage of a command list (no device, no RAW)."""
        from ..cli_activity import is_read_only

        out = []
        for cmd in commands:
            spec = _registry_spec(os_name, cmd)
            row: dict[str, Any] = {"command": cmd, "read_only": is_read_only(cmd),
                                   "canonical": spec.command if spec else None}
            if not row["read_only"]:
                row["classification"] = "REJECTED"
                row["backends"] = []
            elif spec is not None and (spec.sensitive or spec.raw_only):
                row["classification"] = "RAW_ONLY"
                row["backends"] = []
                row["note"] = ("sensitive or declared RAW evidence (registry)" + (
                    "; compared per configuration section" if "running-config" in
                    spec.command else ""))
            elif spec is not None and os_name not in spec.platforms:
                row["classification"] = "UNSUPPORTED_ON_PLATFORM"
                row["backends"] = []
            else:
                found = self.find(os_name, cmd)
                row["backends"] = [f.backend for f in found]
                row["parsers"] = [f.id for f in found]
                row["schema"] = next((f.schema for f in found if f.schema), None)
                row["classification"] = _classify(row["backends"])
            out.append(row)
        return out


def _classify(backends: list[str]) -> str:
    if not backends:
        return "NO_PARSER"  # compared as RAW
    first = backends[0]
    return {"user": "USER_PARSER", "native": "NATIVE", "plugin": "PLUGIN",
            "genie_native": "GENIE_DERIVED", "ntc": "NTC", "genie": "GENIE_OPTIONAL"}.get(
                first, first.upper())


_registry: ParserRegistry | None = None


def get_parser_registry() -> ParserRegistry:
    global _registry
    if _registry is None:
        _registry = ParserRegistry()
    return _registry


__all__ = ["BACKEND_PRIORITY", "ParserInfo", "ParserRegistry", "get_parser_registry"]

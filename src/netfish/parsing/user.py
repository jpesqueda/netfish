"""User-defined parsers (0.3.2), loaded only from directories the user registered.

A parser directory holds YAML definition files (``*.yaml`` / ``*.yml``)::

    parsers:
      - id: acme.custom_stats            # unique id
        command: show custom operational statistics
        aliases: [show custom op stats]  # other spellings the device accepts
        platforms: [iosxe]
        type: regex                      # regex | textfsm | python
        record: '^(?P<name>\\S+)\\s+(?P<value>\\d+)\\s*$'
        types: {value: int}              # int | float | bool | str
        primary_key: [name]
        schema: acme.custom_stats.v1     # optional (comparison across backends)
        version: "1"
        license: Proprietary
      - id: acme.table
        command: show acme table
        platforms: [iosxe]
        type: textfsm                    # needs `pip install textfsm`
        template: acme_table.textfsm     # relative to the YAML file
        primary_key: [port]
      - id: acme.python
        command: show acme detail
        platforms: [iosxe]
        type: python                     # ONLY from a directory registered as trusted
        module: acme_detail.py
        class: ShowAcmeDetail            # .parse(output) -> dict

Directories come from ``netfish parser register DIR`` (stored in
``~/.netfish/parsers.yaml`` or ``$NETFISH_CONFIG_DIR``), ``$NETFISH_PARSER_DIRS``
(``os.pathsep`` separated) and ``--parser-dir``. Nothing is loaded from the
current directory or a snapshot. Python plugins run arbitrary code, so they are
loaded only from directories registered with ``--trust-python``; a ``type:
python`` definition anywhere else is reported and ignored.

Table parsers return ``{"rows": [...]}`` (the NTC Templates shape); the
``primary_key`` identifies a row when comparing.
"""

from __future__ import annotations

import contextlib
import importlib.util
import logging
import os
import re
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from ..exceptions import NetfishError

log = logging.getLogger(__name__)

DIRS_ENV = "NETFISH_PARSER_DIRS"
CONFIG_ENV = "NETFISH_CONFIG_DIR"
TYPES = ("regex", "textfsm", "python")
_CASTS: dict[str, Callable[[str], Any]] = {
    "int": lambda v: int(v.replace(",", "")), "float": float, "str": str,
    "bool": lambda v: v.strip().lower() in ("yes", "true", "up", "enabled", "1")}


class UserParserError(NetfishError, ValueError):
    pass


def _norm(command: str) -> str:
    return " ".join(command.strip().split()).lower()


@dataclass
class UserParser:
    id: str
    command: str
    platforms: tuple[str, ...]
    type: str
    path: Path
    aliases: tuple[str, ...] = ()
    record: re.Pattern[str] | None = None
    types: dict[str, str] = field(default_factory=dict)
    template: Path | None = None
    module: Path | None = None
    class_name: str | None = None
    primary_key: tuple[str, ...] = ()
    schema: str | None = None
    version: str = "1"
    license: str = "user"
    priority: int = 10
    limitations: tuple[str, ...] = ()
    _impl: Any = field(default=None, repr=False)

    @property
    def name(self) -> str:
        return f"user:{self.id}"

    def matches(self, platform: str, command: str) -> bool:
        return (not self.platforms or platform in self.platforms) and _norm(command) in {
            _norm(c) for c in (self.command, *self.aliases)}

    def parse(self, output: str) -> Any:
        if self.type == "regex":
            assert self.record is not None
            rows = []
            for line in output.replace("\r", "").splitlines():
                m = self.record.match(line)
                if m:
                    row = {k: (v.strip() if isinstance(v, str) else v)
                           for k, v in m.groupdict().items()}
                    for k, t in self.types.items():
                        if row.get(k) not in (None, ""):
                            with contextlib.suppress(ValueError):
                                row[k] = _CASTS[t](row[k])
                    rows.append(row)
            return {"rows": rows}
        if self.type == "textfsm":
            try:
                import textfsm
            except ImportError as exc:
                raise UserParserError(f"{self.id}: textfsm is not installed "
                                      "(pip install netfish[textfsm])") from exc
            assert self.template is not None
            with self.template.open(encoding="utf-8") as fh:
                fsm = textfsm.TextFSM(fh)
            header = [h.lower() for h in fsm.header]
            return {"rows": [dict(zip(header, r, strict=False)) for r in fsm.ParseText(output)]}
        if self._impl is None:
            raise UserParserError(f"{self.id}: python parser not loaded")
        return self._impl().parse(output)

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "command": self.command, "aliases": list(self.aliases),
                "platforms": list(self.platforms), "type": self.type, "path": str(self.path),
                "primary_key": list(self.primary_key), "schema": self.schema,
                "version": self.version, "license": self.license}


def config_dir() -> Path:
    env = os.environ.get(CONFIG_ENV)
    return Path(env) if env else Path.home() / ".netfish"


def config_file() -> Path:
    return config_dir() / "parsers.yaml"


def registered_dirs() -> list[dict[str, Any]]:
    """Directories registered with ``netfish parser register``."""
    p = config_file()
    if not p.is_file():
        return []
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        log.warning("%s: unreadable parser configuration: %s", p, exc)
        return []
    out = []
    for d in data.get("directories") or []:
        if isinstance(d, str):
            d = {"path": d}
        if isinstance(d, Mapping) and d.get("path"):
            out.append({"path": str(d["path"]), "trusted_python": bool(d.get("trusted_python"))})
    return out


def register_dir(path: str | Path, *, trusted_python: bool = False) -> Path:
    """Add (or update) a parser directory in the user configuration."""
    d = Path(path).expanduser().resolve()
    if not d.is_dir():
        raise UserParserError(f"{d}: not a directory")
    load_directory(d, trusted_python=trusted_python)  # validate before registering
    dirs = [x for x in registered_dirs() if Path(x["path"]) != d]
    dirs.append({"path": str(d), "trusted_python": trusted_python})
    cfg = config_file()
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(yaml.safe_dump({"directories": dirs}, sort_keys=False), encoding="utf-8")
    reset()
    return cfg


def unregister_dir(path: str | Path) -> bool:
    d = Path(path).expanduser().resolve()
    dirs = registered_dirs()
    keep = [x for x in dirs if Path(x["path"]) != d]
    if len(keep) == len(dirs):
        return False
    config_file().write_text(yaml.safe_dump({"directories": keep}, sort_keys=False),
                             encoding="utf-8")
    reset()
    return True


def _definition(data: Mapping[str, Any], src: Path, trusted_python: bool) -> UserParser:
    where = f"{src}: {data.get('id', '?')}"
    for key in ("id", "command", "type"):
        if not data.get(key):
            raise UserParserError(f"{where}: {key!r} is required")
    kind = str(data["type"])
    if kind not in TYPES:
        raise UserParserError(f"{where}: type must be one of {TYPES}")
    from ..cli_activity import is_read_only

    for cmd in (data["command"], *(data.get("aliases") or ())):
        if not is_read_only(str(cmd)):
            raise UserParserError(f"{where}: {cmd!r} is not a read-only command")
    up = UserParser(
        id=str(data["id"]), command=str(data["command"]),
        platforms=tuple(str(p).lower() for p in data.get("platforms") or ()), type=kind,
        path=src, aliases=tuple(str(a) for a in data.get("aliases") or ()),
        types={str(k): str(v) for k, v in (data.get("types") or {}).items()},
        primary_key=tuple(str(k) for k in data.get("primary_key") or ()),
        schema=data.get("schema"), version=str(data.get("version", "1")),
        license=str(data.get("license", "user")), priority=int(data.get("priority", 10)),
        limitations=tuple(str(x) for x in data.get("limitations") or ()))
    bad = {t for t in up.types.values() if t not in _CASTS}
    if bad:
        raise UserParserError(f"{where}: unknown types {sorted(bad)}")
    if kind == "regex":
        try:
            up.record = re.compile(str(data["record"]))
        except KeyError as exc:
            raise UserParserError(f"{where}: regex parsers need 'record'") from exc
        except re.error as exc:
            raise UserParserError(f"{where}: invalid regex: {exc}") from exc
        if not up.record.groupindex:
            raise UserParserError(f"{where}: the regex needs named groups (?P<name>...)")
    elif kind == "textfsm":
        tpl = (src.parent / str(data.get("template", ""))).resolve()
        if not data.get("template") or not tpl.is_file():
            raise UserParserError(f"{where}: template {data.get('template')!r} not found")
        if src.parent.resolve() not in tpl.parents:
            raise UserParserError(f"{where}: the template must be inside {src.parent}")
        up.template = tpl
    else:
        if not trusted_python:
            raise UserParserError(f"{where}: python parsers are loaded only from directories "
                                  "registered with --trust-python")
        mod = (src.parent / str(data.get("module", ""))).resolve()
        if not data.get("module") or not mod.is_file() or src.parent.resolve() not in mod.parents:
            raise UserParserError(f"{where}: module {data.get('module')!r} not found in "
                                  f"{src.parent}")
        up.module, up.class_name = mod, str(data.get("class") or "")
        spec = importlib.util.spec_from_file_location(f"netfish_user_{up.id.replace('.', '_')}",
                                                      mod)
        if spec is None or spec.loader is None:
            raise UserParserError(f"{where}: cannot import {mod}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        impl = getattr(module, up.class_name, None)
        if impl is None or not hasattr(impl, "parse"):
            raise UserParserError(f"{where}: class {up.class_name!r} with parse() not found")
        up._impl = impl
    return up


def load_directory(path: str | Path, *, trusted_python: bool = False
                   ) -> tuple[list[UserParser], list[str]]:
    """Definitions of one directory; returns ``(parsers, errors)``."""
    d = Path(path)
    parsers: list[UserParser] = []
    errors: list[str] = []
    for f in sorted([*d.glob("*.yaml"), *d.glob("*.yml")]):
        try:
            data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError) as exc:
            errors.append(f"{f}: {exc}")
            continue
        items = data.get("parsers") if isinstance(data, Mapping) else None
        if not isinstance(items, list):
            continue  # not a parser definition file
        for item in items:
            try:
                parsers.append(_definition(item, f, trusted_python))
            except (UserParserError, OSError, SyntaxError, ImportError) as exc:
                errors.append(str(exc))
    return parsers, errors


class UserParsers:
    def __init__(self) -> None:
        self.parsers: list[UserParser] = []
        self.errors: list[str] = []
        self.dirs: list[dict[str, Any]] = []
        self._extra: list[dict[str, Any]] = []
        self._loaded = False
        self._lock = threading.RLock()

    def add_dir(self, path: str | Path, *, trusted_python: bool = False) -> None:
        with self._lock:
            self._extra.append({"path": str(path), "trusted_python": trusted_python})
            self._loaded = False

    def load(self) -> UserParsers:
        with self._lock:
            if self._loaded:
                return self
            dirs = list(registered_dirs())
            dirs += [{"path": p, "trusted_python": False}
                     for p in os.environ.get(DIRS_ENV, "").split(os.pathsep) if p.strip()]
            dirs += self._extra
            self.parsers, self.errors, self.dirs = [], [], dirs
            for d in dirs:
                if not Path(d["path"]).is_dir():
                    self.errors.append(f"{d['path']}: parser directory not found")
                    continue
                ps, errs = load_directory(d["path"], trusted_python=d["trusted_python"])
                self.parsers.extend(ps)
                self.errors.extend(errs)
            for e in self.errors:
                log.warning("user parsers: %s", e)
            self.parsers.sort(key=lambda p: p.priority)
            self._loaded = True
            return self

    def find(self, platform: str, command: str) -> UserParser | None:
        self.load()
        return next((p for p in self.parsers if p.matches(platform, command)), None)


_user: UserParsers | None = None


def get_user_parsers() -> UserParsers:
    global _user
    if _user is None:
        _user = UserParsers()
    return _user


def reset() -> None:
    global _user
    _user = None


__all__ = ["DIRS_ENV", "UserParser", "UserParserError", "UserParsers", "config_file",
           "get_user_parsers", "load_directory", "register_dir", "registered_dirs",
           "reset", "unregister_dir"]

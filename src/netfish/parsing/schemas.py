"""Common data models: one comparable shape for every parser backend (0.3.2).

:func:`normalize_result` turns the output of any backend (a native/Genie
nested dictionary, NTC Templates rows, a user parser) into a
:class:`NormalizedResult`: a flat mapping ``object key -> {field: value}`` with
the schema id, the normalization version and the conversion warnings.

* Commands described in ``parsing/data/schemas.yaml`` (the *catalog*) map each
  backend to a shared netfish schema (``interfaces.status.v1`` ...), so a PRE
  parsed by NTC and a POST parsed by a native parser are comparable.
* Any other parsed result gets a *generic* schema bound to the parser that
  produced it (``generic:<parser>``): it is comparable with a result of the
  same parser only. Netfish never compares two different shapes as if they
  were the same model.

The original backend output is never modified; normalization works on a copy.
"""

from __future__ import annotations

import fnmatch
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any

import yaml

from ..normalize import NORMALIZATION_VERSION, interface_name, normalizer

KINDS = ("state", "neighbor", "table", "counters", "system")
DYNAMIC_POLICIES = ("volatile", "counter", "error_counter", "uptime", "gauge")
KEY_SEP = " | "


class SchemaCatalogError(ValueError):
    pass


@dataclass(frozen=True)
class CommandSchema:
    command: str
    platforms: tuple[str, ...]
    schema: str
    primary_key: tuple[str, ...]
    kind: str = "table"
    fields: dict[str, str] = field(default_factory=dict)
    dynamic: dict[str, str] = field(default_factory=dict)
    critical: tuple[dict[str, Any], ...] = ()
    removed: str | None = None
    sources: dict[str, dict[str, Any]] = field(default_factory=dict)
    origin: str = "builtin"

    def to_dict(self) -> dict[str, Any]:
        return {"command": self.command, "platforms": list(self.platforms),
                "schema": self.schema, "primary_key": list(self.primary_key),
                "kind": self.kind, "fields": dict(self.fields), "dynamic": dict(self.dynamic),
                "critical": [dict(c) for c in self.critical], "removed": self.removed,
                "backends": sorted(self.sources), "origin": self.origin}


def _norm(command: str) -> str:
    return " ".join(command.strip().split()).lower()


def _entry(data: Mapping[str, Any], origin: str) -> CommandSchema:
    try:
        cmd, schema = str(data["command"]), str(data["schema"])
    except KeyError as exc:
        raise SchemaCatalogError(f"{origin}: entry without {exc.args[0]!r}") from exc
    kind = str(data.get("kind", "table"))
    if kind not in KINDS:
        raise SchemaCatalogError(f"{origin}: {cmd}: kind must be one of {KINDS}")
    fields = {str(k): str(v) for k, v in (data.get("fields") or {}).items()}
    for f, n in fields.items():
        try:
            normalizer(n)
        except ValueError as exc:
            raise SchemaCatalogError(f"{origin}: {cmd}: field {f}: {exc}") from exc
    dynamic = {str(k): str(v) for k, v in (data.get("dynamic") or {}).items()}
    bad = {v for v in dynamic.values() if v not in DYNAMIC_POLICIES}
    if bad:
        raise SchemaCatalogError(f"{origin}: {cmd}: unknown dynamic policies {sorted(bad)}")
    pk = tuple(str(k) for k in data.get("primary_key") or ())
    if not pk:
        raise SchemaCatalogError(f"{origin}: {cmd}: primary_key is required")
    return CommandSchema(
        command=cmd, platforms=tuple(str(p).lower() for p in data.get("platforms") or ()),
        schema=schema, primary_key=pk, kind=kind, fields=fields, dynamic=dynamic,
        critical=tuple(dict(c) for c in data.get("critical") or ()),
        removed=data.get("removed"), sources={str(k): dict(v or {}) for k, v in
                                              (data.get("sources") or {}).items()},
        origin=origin)


class SchemaCatalog:
    def __init__(self) -> None:
        self._by_cmd: dict[tuple[str, str], CommandSchema] = {}
        self._lock = threading.RLock()

    def add(self, entry: CommandSchema) -> None:
        with self._lock:
            for plat in entry.platforms or ("*",):
                self._by_cmd[(plat, _norm(entry.command))] = entry

    def load_data(self, items: Any, origin: str) -> None:
        if not isinstance(items, list):
            raise SchemaCatalogError(f"{origin}: a list of entries is expected")
        for item in items:
            self.add(_entry(item, origin))

    def load_file(self, path: str | Path) -> None:
        p = Path(path)
        try:
            data = yaml.safe_load(p.read_text(encoding="utf-8")) or []
        except (OSError, yaml.YAMLError) as exc:
            raise SchemaCatalogError(f"{p}: {exc}") from exc
        if isinstance(data, Mapping):
            data = data.get("schemas") or []
        self.load_data(data, str(p))

    def lookup(self, platform: str, command: str) -> CommandSchema | None:
        from ..collection.registry import get_registry

        cmd = _norm(command)
        with self._lock:
            hit = self._by_cmd.get((platform, cmd)) or self._by_cmd.get(("*", cmd))
            if hit is not None:
                return hit
        # verified aliases only (the command registry), never guessed abbreviations
        spec = get_registry().lookup(platform, command)
        if spec is not None:
            for spelling in spec.spellings():
                with self._lock:
                    hit = self._by_cmd.get((platform, _norm(spelling)))
                if hit is not None:
                    return hit
        return None

    def entries(self) -> list[CommandSchema]:
        with self._lock:
            return sorted({id(e): e for e in self._by_cmd.values()}.values(),
                          key=lambda e: (e.command, e.schema))


_catalog: SchemaCatalog | None = None
_catalog_lock = threading.Lock()


def get_catalog() -> SchemaCatalog:
    global _catalog
    if _catalog is None:
        with _catalog_lock:
            if _catalog is None:
                cat = SchemaCatalog()
                text = resources.files("netfish.parsing").joinpath(
                    "data/schemas.yaml").read_text(encoding="utf-8")
                cat.load_data(yaml.safe_load(text) or [], "builtin")
                _catalog = cat
    return _catalog


# --------------------------------------------------------------------------- #
# Normalization
# --------------------------------------------------------------------------- #
@dataclass
class NormalizedResult:
    schema: str
    parser: str | None
    objects: dict[str, dict[str, Any]]
    primary_key: tuple[str, ...] = ()
    kind: str = "table"
    normalization_version: str = NORMALIZATION_VERSION
    warnings: list[str] = field(default_factory=list)
    catalog: CommandSchema | None = field(default=None, repr=False)

    @property
    def generic(self) -> bool:
        return self.schema.startswith("generic:")

    def to_dict(self) -> dict[str, Any]:
        return {"schema": self.schema, "parser": self.parser,
                "normalization_version": self.normalization_version,
                "primary_key": list(self.primary_key), "kind": self.kind,
                "objects": self.objects, "warnings": list(self.warnings)}


def backend_of(parser: str | None) -> str:
    """``"native:netfish.parsers..."`` -> ``"native"``."""
    return (parser or "").split(":", 1)[0]


def flatten(value: Any, prefix: str = "") -> dict[str, Any]:
    """Nested dicts -> dotted keys; lists of scalars are kept (sorted when unordered)."""
    out: dict[str, Any] = {}
    if isinstance(value, Mapping):
        if not value and prefix:
            out[prefix] = {}
        for k, v in value.items():
            key = f"{prefix}.{k}" if prefix else str(k)
            if isinstance(v, Mapping):
                out.update(flatten(v, key))
            else:
                out[key] = v
    else:
        out[prefix or "value"] = value
    return out


def _walk(data: Any, parts: list[str], captured: dict[str, Any],
          out: list[tuple[dict[str, Any], Any]]) -> None:
    if not parts:
        out.append((dict(captured), data))
        return
    head, rest = parts[0], parts[1:]
    if head.startswith("{") and head.endswith("}"):
        if not isinstance(data, Mapping):
            return
        name = head[1:-1]
        for k, v in data.items():
            _walk(v, rest, {**captured, name: k} if name != "_" else captured, out)
    elif isinstance(data, Mapping) and head in data:
        _walk(data[head], rest, captured, out)


def _apply_fields(obj: dict[str, Any], fields: Mapping[str, str]) -> None:
    for f, n in fields.items():
        if f in obj and obj[f] is not None:
            fn = normalizer(n)
            v = obj[f]
            obj[f] = [fn(x) for x in v] if isinstance(v, list) else fn(v)


def _key(obj: Mapping[str, Any], pk: tuple[str, ...]) -> str | None:
    vals = []
    for k in pk:
        v = obj.get(k)
        if v is None or v == "":
            vals.append("-")
        else:
            vals.append(str(v))
    if all(v == "-" for v in vals):
        return None
    return KEY_SEP.join(vals)


def _sort_lists(obj: dict[str, Any]) -> None:
    for k, v in list(obj.items()):
        if isinstance(v, list) and all(isinstance(x, (str, int, float)) for x in v):
            obj[k] = sorted(v, key=str)


def _catalog_objects(entry: CommandSchema, backend: str, data: Any,
                     warnings: list[str]) -> dict[str, dict[str, Any]] | None:
    src = entry.sources.get(backend)
    if src is None:
        return None
    rename = {str(k): str(v) for k, v in (src.get("map") or {}).items()}
    drop = set(src.get("drop") or ())
    items: list[tuple[dict[str, Any], Any]] = []
    if "path" in src:
        _walk(data, str(src["path"]).split("."), {}, items)
    else:
        rows = data.get("rows") if isinstance(data, Mapping) else data
        items = [({}, r) for r in rows or [] if isinstance(r, Mapping)]
    objects: dict[str, dict[str, Any]] = {}
    for captured, value in items:
        obj = {**captured, **flatten(value)} if isinstance(value, Mapping) else \
            {**captured, "value": value}
        obj = {rename.get(k, k): v for k, v in obj.items() if k not in drop}
        _apply_fields(obj, entry.fields)
        _sort_lists(obj)
        key = _key(obj, entry.primary_key)
        if key is None:
            warnings.append(f"object without {'/'.join(entry.primary_key)} skipped")
            continue
        if key in objects:
            warnings.append(f"duplicate key {key!r}: the last row wins")
        objects[key] = obj
    return objects


def _generic_objects(data: Any, warnings: list[str]) -> tuple[dict[str, dict[str, Any]],
                                                             tuple[str, ...]]:
    """Objects of a result without catalog entry (structure-preserving)."""
    if isinstance(data, Mapping) and set(data) == {"rows"} and isinstance(data["rows"], list):
        rows = [r for r in data["rows"] if isinstance(r, Mapping)]
        if not rows:
            return {}, ()
        first = next(iter(rows[0]))
        keys = [str(r.get(first)) for r in rows]
        objects: dict[str, dict[str, Any]] = {}
        if len(set(keys)) == len(keys) and all(k not in ("", "None") for k in keys):
            for k, r in zip(keys, rows, strict=True):
                o = dict(r)
                _sort_lists(o)
                objects[k] = o
            return objects, (first,)
        warnings.append(f"rows are not unique by {first!r}: compared as a set of rows")
        for r in rows:
            o = dict(r)
            _sort_lists(o)
            objects[KEY_SEP.join(f"{k}={v}" for k, v in sorted(o.items()) if
                                 not isinstance(v, list))] = o
        return objects, ("*",)
    if isinstance(data, Mapping):
        # the first level whose values are all dictionaries holds the objects
        node: Any = data
        path: list[str] = []
        while isinstance(node, Mapping) and len(node) == 1:
            (k, v), = node.items()
            if not isinstance(v, Mapping):
                break
            if v and all(isinstance(x, Mapping) for x in v.values()):
                node, path = v, [*path, str(k)]
                break
            node, path = v, [*path, str(k)]
        if isinstance(node, Mapping) and node and all(isinstance(x, Mapping)
                                                      for x in node.values()):
            objects = {}
            for k, v in node.items():
                o = flatten(v)
                _sort_lists(o)
                objects[str(k)] = o
            extra = {k: v for k, v in data.items() if path and k != path[0]}
            if extra:
                objects["_summary"] = flatten(extra)
            return objects, (".".join(path) or "key",)
        o = flatten(data)
        _sort_lists(o)
        return {"_": o}, ()
    return {"_": {"value": data}}, ()


def normalize_result(platform: str, command: str, parser: str | None, data: Any
                     ) -> NormalizedResult:
    """Normalize the ``data`` produced by ``parser`` for ``platform``/``command``."""
    warnings: list[str] = []
    backend = backend_of(parser)
    entry = get_catalog().lookup(platform, command)
    if entry is not None and backend in entry.sources:
        objects = _catalog_objects(entry, backend, data, warnings) or {}
        return NormalizedResult(schema=entry.schema, parser=parser, objects=objects,
                                primary_key=entry.primary_key, kind=entry.kind,
                                warnings=warnings, catalog=entry)
    if entry is not None:
        warnings.append(f"backend {backend or '?'} has no mapping to {entry.schema}: "
                        "generic model bound to this parser")
    objects, pk = _generic_objects(data, warnings)
    # keys that look like interfaces are normalized so Gi1/0/1 == GigabitEthernet1/0/1
    objects = {interface_name(k) if isinstance(k, str) else k: v for k, v in objects.items()}
    return NormalizedResult(schema=f"generic:{parser or 'unknown'}", parser=parser,
                            objects=objects, primary_key=pk,
                            kind=entry.kind if entry is not None else "table",
                            warnings=warnings, catalog=entry)


def compatible(a: NormalizedResult, b: NormalizedResult) -> tuple[bool, str | None]:
    """Whether two normalized results can be compared, and why not."""
    if a.schema != b.schema:
        return False, f"incompatible schemas: PRE {a.schema} / POST {b.schema}"
    if a.normalization_version != b.normalization_version:
        return False, (f"normalization versions differ ({a.normalization_version} / "
                       f"{b.normalization_version}): re-parse both snapshots offline")
    return True, None


def field_policy(entry: CommandSchema | None, name: str, *, command: str = "") -> str | None:
    """Comparison policy of a (flattened) field: catalog first, then name heuristics."""
    leaf = name.rsplit(".", 1)[-1]
    if entry is not None:
        for pat, pol in entry.dynamic.items():
            if fnmatch.fnmatchcase(name, pat) or fnmatch.fnmatchcase(leaf, pat):
                return pol
    if entry is not None and entry.schema.startswith(("cisco.", "eos.")):
        return None  # undeclared fields in these native models are operational state
    low = leaf.lower()
    cmd = _norm(command)
    # Command-aware policies precede ambiguous name heuristics (e.g. in_*).
    if cmd in {"show etherchannel detail", "show ip protocols", "show spanning-tree blockedports"}:
        return None  # only explicitly declared telemetry; all other fields are state
    if cmd == "show interfaces" and name.lower() in {
            "rates.in_pps", "rates.out_pps", "rates.in_bps", "rates.out_bps"}:
        return "gauge"
    if cmd == "show ip route" and low == "updated" and "next_hop" in name.lower().split("."):
        return "volatile"
    if cmd == "show ip ospf database" and low in {"link_count", "sequence", "checksum",
                                                "maxage", "tag", "route_tag"}:
        return None
    if any(fnmatch.fnmatchcase(low, p) for p in _ERROR_COUNTERS):
        return "error_counter"
    if any(fnmatch.fnmatchcase(low, p) for p in _COUNTERS):
        return "counter"
    if any(fnmatch.fnmatchcase(low, p) for p in _UPTIME):
        return "uptime"
    if any(fnmatch.fnmatchcase(low, p) for p in _VOLATILE):
        return "volatile"
    if any(fnmatch.fnmatchcase(low, p) for p in _GAUGES):
        return "gauge"
    return None


_ERROR_COUNTERS = ("*error*", "*err", "crc*", "*crc", "*discard*", "*drop*", "*collision*",
                   "runts", "giants", "*_runts", "*_giants", "align_err", "fcs*", "xmit_err",
                   "rcv_err", "undersize", "*overrun*", "*ignored*", "late_col", "excess_col",
                   "multi_col", "single_col", "deferred*", "carri*", "out_discard*",
                   "*_resets", "interface_resets", "link_changes*")
_COUNTERS = ("*octets", "*pkts", "*packets", "*bytes", "*_in", "*_out", "in_*", "out_*",
             "*input*", "*output*", "*broadcast*", "*multicast*", "*unicast*", "*_count",
             "*counter*", "seq", "*sent", "*rcvd", "*received", "msg_*")
_UPTIME = ("uptime", "up_time", "*_uptime", "system_uptime*", "up_for")
_VOLATILE = ("age", "*_age", "*aging*", "holdtime", "hold", "hold_time", "*expire*",
             "lease*", "*_lease", "time_left", "time_remaining", "last_input", "last_output",
             "last_output_hang", "*last_clear*", "*last_change*", "time", "clock", "*_time",
             "*timestamp*", "duration", "*duration*", "when", "reach", "poll",
             "*_sec", "*_ms", "rate*", "*_rate", "*_rate_*", "load*", "txload", "rxload",
             "reliability", "*_bps", "*_pps", "session_id", "*free*", "*used*",
             "*_util*", "five_sec*", "one_min*", "five_min*", "cpu*", "*cpu*", "runtime*",
             "invoked", "usecs", "*_buffers*", "temperature*", "*_c", "voltage*", "current*",
             "tx_power*", "rx_power*", "*_dbm", "*_mw", "*_ma")
_GAUGES: tuple[str, ...] = ()


__all__ = ["CommandSchema", "NormalizedResult", "SchemaCatalog", "SchemaCatalogError",
           "backend_of", "compatible", "field_policy", "flatten", "get_catalog",
           "normalize_result"]

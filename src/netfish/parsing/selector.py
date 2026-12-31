"""Automatic parser selection.

For a (platform, command, output) the selector tries parser candidates in a
configurable order and returns a :class:`ParseOutcome` that says *what*
happened, not only the data:

0. ``user``    - user-defined parsers from registered directories (0.3.2,
   :mod:`netfish.parsing.user`): an explicit override;
1. ``native``  - parsers shipped with netfish (:mod:`netfish.parsers`);
2. ``genie_native`` - Genie-derived parsers adapted to run stand-alone
   (0.3.2, :mod:`netfish.genie_derived`, Apache 2.0);
3. ``plugin``  - parsers registered by third-party packages (entry point
   ``netfish.parsers``) for that platform and command;
4. ``ntc``     - NTC Templates / TextFSM, when ``ntc-templates`` is installed;
5. ``genie``   - Cisco Genie parsers, when ``genie.libs.parser`` is installed;
6. RAW fallback - no parser: the output is kept as evidence only.

The default order is ``user, native, genie_native, plugin, ntc, genie``. Every
candidate reads the same RAW output: a command is never executed again to try
another parser. When no candidate knows the requested spelling, the verified
aliases of the command registry are tried (never guessed abbreviations). It can be changed with
``ParserSelector(order=...)`` or the ``NETFISH_PARSER_ORDER`` environment
variable (comma separated). Learn features use only the schema-compatible
candidates (``native``, ``plugin``, ``genie``); NTC output has a different shape.

An empty result is never taken as success on its own: when the parser found
nothing in an output that has data lines, the outcome is ``PARSE_ERROR`` (or
``PARTIALLY_PARSED`` when the parser recognized the structure but returned no
entries for a large output). ``VALID_EMPTY`` needs both an output without data
and a parser that recognized it. For table outputs a line coverage heuristic
(first token of every row found in the parsed data) flags partial parses.
"""

from __future__ import annotations

import os
import re
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from ..collection.registry import CommandRegistry, get_registry
from ..collection.status import ParseStatus
from ..exceptions import EmptyOutputError, ParserNotFoundError

CANDIDATES = ("user", "native", "genie_native", "plugin", "ntc", "genie")

#: answers that mean "the feature/process is not configured" rather than a
#: rejected command or a parser problem. Only short outputs are considered.
FEATURE_NOT_ENABLED = re.compile(
    r"^\s*%?\s*(?:"
    r"BGP not active|BGP instance .* not found|"
    r"OSPF:? (?:No router process|not running|Router process .* not running)|"
    r"(?:IP-)?EIGRP.*(?:not running|No (?:EIGRP|router) process)|"
    r"(?:LLDP|CDP) is not (?:enabled|running)|"
    r"Spanning tree instance\(s\) for .* (?:does|do) not exist|"
    r"(?:HSRP|VRRP) is not (?:configured|enabled)|"
    r"No (?:spanning tree instances|VRFs?) (?:exist|configured)|"
    r"(?:Power over Ethernet|PoE) (?:is )?not supported|"
    r"Device-tracking is not enabled|DHCP Snooping is disabled"
    r")", re.IGNORECASE | re.MULTILINE)


def feature_not_enabled(output: str) -> bool:
    """True for a short answer saying the feature is not configured/running."""
    text = (output or "").strip()
    return bool(text) and len(text.splitlines()) <= 3 and bool(FEATURE_NOT_ENABLED.search(text))
FEATURE_CANDIDATES = frozenset({"native", "plugin", "genie"})
DEFAULT_ORDER = ("user", "native", "genie_native", "plugin", "ntc", "genie")
ORDER_ENV = "NETFISH_PARSER_ORDER"
#: netfish platform -> ntc-templates platform name
NTC_PLATFORMS = {"ios": "cisco_ios", "iosxe": "cisco_ios", "nxos": "cisco_nxos",
                 "iosxr": "cisco_xr", "asa": "cisco_asa", "eos": "arista_eos",
                 "junos": "juniper_junos", "fortios": "fortinet", "panos": "paloalto_panos",
                 "f5": "f5_tmsh"}
#: coverage below this (with enough rows) makes a table parse PARTIALLY_PARSED
MIN_TABLE_COVERAGE = 0.6
MIN_ROWS_FOR_COVERAGE = 4
_SEPARATOR = re.compile(r"^[\s\-=+*_|]+$")
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9/.:_-]*")


@dataclass
class ParseOutcome:
    command: str
    platform: str
    status: ParseStatus
    parser: str | None = None
    parser_version: str | None = None
    duration: float = 0.0
    coverage: float | None = None
    schema_valid: bool | None = None
    warnings: list[str] = field(default_factory=list)
    error: str | None = None
    #: candidates tried, in order, with their result
    tried: list[str] = field(default_factory=list)
    data: Any = field(default=None, repr=False)
    #: 0.3.2: netfish schema the result normalizes to, and the spelling actually parsed
    schema: str | None = None
    normalization_version: str | None = None
    parsed_as: str | None = None
    provenance: dict[str, Any] | None = None
    #: the last exception raised by a candidate (not serialized)
    exception: BaseException | None = field(default=None, repr=False, compare=False)

    @property
    def ok(self) -> bool:
        return self.status.has_data

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"command": self.command, "platform": self.platform,
                               "status": self.status.value, "parser": self.parser,
                               "parser_version": self.parser_version,
                               "duration": round(self.duration, 4)}
        if self.coverage is not None:
            out["coverage"] = round(self.coverage, 3)
        if self.schema_valid is not None:
            out["schema_valid"] = self.schema_valid
        if self.warnings:
            out["warnings"] = list(self.warnings)
        if self.error:
            out["error"] = self.error
        if self.tried:
            out["tried"] = list(self.tried)
        if self.schema:
            out["schema"] = self.schema
            out["normalization_version"] = self.normalization_version
        if self.parsed_as and self.parsed_as != self.command:
            out["parsed_as"] = self.parsed_as
        if self.provenance:
            out["provenance"] = self.provenance
        return out

    @property
    def backend(self) -> str | None:
        return self.parser.split(":", 1)[0] if self.parser else None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ParseOutcome:
        return cls(command=data.get("command", ""), platform=data.get("platform", ""),
                   status=ParseStatus(data.get("status", "NO_PARSER")),
                   parser=data.get("parser"), parser_version=data.get("parser_version"),
                   duration=float(data.get("duration", 0.0)), coverage=data.get("coverage"),
                   schema_valid=data.get("schema_valid"),
                   warnings=list(data.get("warnings") or []), error=data.get("error"),
                   tried=list(data.get("tried") or []), schema=data.get("schema"),
                   normalization_version=data.get("normalization_version"),
                   parsed_as=data.get("parsed_as"), provenance=data.get("provenance"))


# --------------------------------------------------------------------------- #
# Output helpers
# --------------------------------------------------------------------------- #
_HEADER = re.compile(r"^\s*\S+(?:\s\S+)*(?:\s{2,}\S+(?:\s\S+)*)+\s*$")
_EMPTY_SENTENCE = re.compile(
    r"(?i)\b(?:total\b.*\b0\b|no\s+\S+(?:\s+\S+)?\s+(?:found|entries|configured|"
    r"exist|present|available)|0\s+(?:entries|neighbors|sessions|bindings|routes|ports)|"
    r"not\s+(?:enabled|configured|running|found))")


def looks_like_empty_table(output: str) -> bool:
    """True when every data line is a header, legend, separator or "nothing here" line.

    Used before accepting an *empty* parser result as ``VALID_EMPTY``: a table
    header without rows, ``Total ... 0`` or ``No ... found`` qualify; arbitrary
    text does not.
    """
    lines = data_lines(output)
    if not lines:
        return True
    if any(re.fullmatch(r"\s*Number of blocked ports \(segments\) in the system\s*:\s*0\s*",
                        ln) for ln in lines):
        return True
    if any(_EMPTY_SENTENCE.search(ln) for ln in lines):
        return True
    _cov, rows = table_coverage(output, {})
    if rows:
        return False
    return any(_HEADER.match(ln) for ln in lines) or any(
        ln.strip().endswith(":") or " - " in ln for ln in lines)


def data_lines(output: str) -> list[str]:
    """Non-empty lines that are not separators."""
    return [ln for ln in output.replace("\r", "").splitlines()
            if ln.strip() and not _SEPARATOR.match(ln)]


def is_empty_result(value: Any) -> bool:
    """True when every leaf is empty, zero, False or None."""
    if isinstance(value, dict):
        return all(is_empty_result(v) for v in value.values())
    if isinstance(value, (list, tuple, set)):
        return all(is_empty_result(v) for v in value)
    return value in (None, "", 0, False)


def _strings(value: Any, out: set[str]) -> None:
    if isinstance(value, dict):
        for k, v in value.items():
            out.add(str(k).lower())
            _strings(v, out)
    elif isinstance(value, (list, tuple, set)):
        for v in value:
            _strings(v, out)
    elif value is not None:
        out.add(str(value).lower())


_ENTITY = re.compile(
    r"^(?:[A-Za-z][A-Za-z_-]*\d+(?:[/:.]\d+)*"            # interfaces, VLAN0010, Po1
    r"|\d{1,3}(?:\.\d{1,3}){3}(?:/\d+)?"                  # IPv4 address / prefix
    r"|[0-9a-fA-F]{4}\.[0-9a-fA-F]{4}\.[0-9a-fA-F]{4}"     # Cisco MAC
    r"|(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}"                # MAC
    r"|\d+)$")                                             # VLAN / group / index


def _norm_tok(tok: str) -> str:
    return tok.strip(",;()*").lower().rstrip(":")


def table_coverage(output: str, data: Any) -> tuple[float | None, int]:
    """Fraction of data rows the parsed result accounts for (heuristic).

    Candidate rows are lines, after the last separator line (``----``) or the first
    line, that do not start with white space and whose first token looks like an
    entity (interface, IP, MAC, number...). Headers, legends and footers are not
    rows. A row is accounted for when any of its tokens appears in ``data``.
    Returns ``(None, 0)`` when the output has no candidate rows.
    """
    lines = output.replace("\r", "").splitlines()
    start = 0
    for i, ln in enumerate(lines):
        if ln.strip() and _SEPARATOR.match(ln) and "-" in ln:
            start = i + 1
    if start == 0:
        start = 1
    rows = []
    for ln in lines[start:]:
        if not ln.strip() or ln[0].isspace() or _SEPARATOR.match(ln):
            continue
        first = _norm_tok(ln.split()[0])
        if _ENTITY.match(first):
            rows.append(ln)
    if not rows:
        return None, 0
    found: set[str] = set()
    _strings(data, found)
    hit = 0
    for row in rows:
        toks = [_norm_tok(t) for t in row.split()]
        if any(t and t in found for t in toks):
            hit += 1
            continue
        tok = toks[0]
        if any(s == tok or s.startswith(tok + " ") for s in found):
            hit += 1
            continue
        suffix = re.search(r"\d[\d/.:]*$", tok)
        if suffix and any(s.endswith(suffix.group(0)) and (s[:1] == tok[:1] or tok.isdigit())
                          for s in found):
            hit += 1
    return hit / len(rows), len(rows)


def _version(dist: str) -> str | None:
    try:
        from importlib.metadata import version

        return version(dist)
    except Exception:
        return None


_NTC_INDEX: Any = None


def _ntc_index() -> Any:
    global _NTC_INDEX
    if _NTC_INDEX is None:
        import textfsm.clitable as clitable
        from ntc_templates.parse import _get_template_dir

        _NTC_INDEX = clitable.CliTable("index", _get_template_dir())
    return _NTC_INDEX


def ntc_available() -> bool:
    import importlib.util

    try:
        return importlib.util.find_spec("ntc_templates") is not None
    except (ImportError, ValueError):
        return False


# --------------------------------------------------------------------------- #
# Selector
# --------------------------------------------------------------------------- #
class ParserSelector:
    def __init__(self, order: Sequence[str] | None = None, *,
                 registry: CommandRegistry | None = None) -> None:
        if order is None:
            env = os.environ.get(ORDER_ENV, "")
            order = [o.strip() for o in env.split(",") if o.strip()] or list(DEFAULT_ORDER)
        bad = [o for o in order if o not in CANDIDATES]
        if bad:
            raise ValueError(f"unknown parser candidate(s) {bad}; use {', '.join(CANDIDATES)}")
        self.order = tuple(order)
        self.registry = registry or get_registry()

    # -- candidates ---------------------------------------------------------- #
    def _engine_route(self, platform: str, command: str) -> tuple[type, str] | None:
        from ..engine import get_engine

        try:
            cls, _ = get_engine().lookup(platform, command)
        except ParserNotFoundError:
            return None
        kind = "native" if cls.__module__.startswith("netfish.") else "plugin"
        return cls, kind

    def available(self, platform: str, command: str,
                  candidates: Iterable[str] | None = None) -> list[str]:
        """Candidates that have a parser for this platform and command."""
        allowed = [c for c in self.order if candidates is None or c in set(candidates)]
        out: list[str] = []
        route = self._engine_route(platform, command)
        for cand in allowed:
            if cand in ("native", "plugin"):
                if route is not None and route[1] == cand:
                    out.append(cand)
            elif cand == "user":
                if self._user_parser(platform, command) is not None:
                    out.append(cand)
            elif cand == "genie_native":
                if self._genie_native_route(platform, command) is not None:
                    out.append(cand)
            elif cand == "ntc":
                if self._ntc_template(platform, command):
                    out.append(cand)
            elif cand == "genie" and self._genie_has(platform, command):
                out.append(cand)
        return out

    @staticmethod
    def _user_parser(platform: str, command: str) -> Any:
        from .user import get_user_parsers

        try:
            return get_user_parsers().find(platform, command)
        except Exception:  # a broken user directory must not stop the collection
            return None

    @staticmethod
    def _genie_native_route(platform: str, command: str) -> Any:
        from ..genie_derived import get_engine as genie_engine

        try:
            return genie_engine().lookup(platform, command)
        except ParserNotFoundError:
            return None

    @staticmethod
    def _genie_has(platform: str, command: str) -> bool:
        from ..genie_compat import find_genie_parser, genie_available

        if not genie_available():
            return False
        try:
            return find_genie_parser(platform, command) is not None
        except Exception:
            return False

    @staticmethod
    def _ntc_template(platform: str, command: str) -> bool:
        if not ntc_available() or platform not in NTC_PLATFORMS:
            return False
        try:
            return bool(_ntc_index().index.GetRowMatch(
                {"Command": command, "Platform": NTC_PLATFORMS[platform]}))
        except Exception:
            return False

    def _run(self, cand: str, platform: str, command: str,
             output: str) -> tuple[Any, str, str | None]:
        if cand == "user":
            up = self._user_parser(platform, command)
            return up.parse(output), up.name, up.version
        if cand == "genie_native":
            cls, kwargs = self._genie_native_route(platform, command)
            data = cls().parse(output, **kwargs)
            return data, f"genie_native:{cls.__module__}.{cls.__name__}", _version("netfish")
        if cand in ("native", "plugin"):
            from ..engine import get_engine

            cls, kwargs = get_engine().lookup(platform, command)
            data = cls().parse(output, **kwargs)
            name = f"{cand}:{cls.__module__}.{cls.__name__}"
            ver = _version("netfish") if cand == "native" else _version(
                cls.__module__.split(".")[0])
            return data, name, ver
        if cand == "ntc":
            from ntc_templates.parse import parse_output

            rows = parse_output(platform=NTC_PLATFORMS[platform], command=command, data=output)
            return {"rows": rows}, "ntc:ntc_templates", _version("ntc-templates") or _version(
                "ntc_templates")
        if cand == "genie":
            from ..genie_compat import genie_parse

            return genie_parse(platform, command, output), "genie:genie.libs.parser", \
                _version("genie.libs.parser") or _version("genie")
        raise ValueError(cand)

    # -- public -------------------------------------------------------------- #
    def parse(self, platform: str, command: str, output: str, *,
              candidates: Iterable[str] | None = None) -> ParseOutcome:
        """Parse ``output`` with the first candidate that succeeds."""
        t0 = time.perf_counter()
        spec = self.registry.lookup(platform, command)
        out = ParseOutcome(command=command, platform=platform, status=ParseStatus.NO_PARSER)
        if spec is not None and (spec.raw_only or spec.sensitive):
            out.status = ParseStatus.RAW_ONLY
            out.warnings.append("kept as RAW evidence only (registry)")
            return out
        allowed = set(candidates) if candidates is not None else set(CANDIDATES)
        if spec is not None and spec.parsers is not None:
            allowed &= set(spec.parsers)
        if feature_not_enabled(output):
            out.status = ParseStatus.VALID_EMPTY
            out.warnings.append("feature not enabled on the device")
            out.duration = time.perf_counter() - t0
            return out
        from ..status import classify_cli_error

        if classify_cli_error(output or "") is not None:
            out.status = ParseStatus.UNSUPPORTED
            out.warnings.append("the device rejected the command (CLI error reply)")
            out.duration = time.perf_counter() - t0
            return out
        avail = self.available(platform, command, allowed)
        parse_cmd = command
        if not avail and spec is not None:
            for spelling in spec.spellings():
                if spelling.lower() != command.lower():
                    avail = self.available(platform, spelling, allowed)
                    if avail:
                        parse_cmd = spelling
                        out.warnings.append(f"parsed as the registry alias {spelling!r}")
                        break
        out.parsed_as = parse_cmd
        rows_needed = data_lines(output)
        last_error: str | None = None
        for cand in avail:
            try:
                data, name, ver = self._run(cand, platform, parse_cmd, output)
            except EmptyOutputError as exc:
                out.tried.append(f"{cand}: no data")
                last_error, out.exception = f"{cand}: {exc}", exc
                continue
            except Exception as exc:
                out.tried.append(f"{cand}: {type(exc).__name__}")
                last_error, out.exception = f"{cand}: {type(exc).__name__}: {exc}", exc
                continue
            out.parser, out.parser_version, out.data = name, ver, data
            out.schema_valid = True
            if is_empty_result(data):
                if not data:  # nothing recognized at all
                    out.tried.append(f"{cand}: empty result")
                    last_error = f"{cand}: the parser returned no data"
                    out.exception = EmptyOutputError(f"{name}: the output produced no data")
                    out.parser = out.parser_version = None
                    out.data = None
                    continue
                if len(rows_needed) <= 5 and not looks_like_empty_table(output):
                    # 0.3.2: an empty structure for an output that is neither an empty
                    # table nor a "nothing configured" answer is not a valid empty result
                    out.tried.append(f"{cand}: empty result for unrecognized text")
                    last_error = (f"{cand}: the parser returned an empty structure and the "
                                  "output does not look like an empty table")
                    out.parser = out.parser_version = None
                    out.data = None
                    continue
                if len(rows_needed) <= 5:
                    out.status = ParseStatus.VALID_EMPTY
                else:
                    out.status = ParseStatus.PARTIALLY_PARSED
                    out.warnings.append(f"the parser found no entries in an output with "
                                        f"{len(rows_needed)} lines")
                break
            out.status = ParseStatus.PARSED
            if spec is not None and spec.output == "table":
                cov, nrows = table_coverage(output, data)
                out.coverage = cov
                if cov is not None and nrows >= MIN_ROWS_FOR_COVERAGE and \
                        cov < MIN_TABLE_COVERAGE:
                    out.status = ParseStatus.PARTIALLY_PARSED
                    out.warnings.append(f"only {cov:.0%} of the {nrows} table rows were "
                                        "found in the parsed data (heuristic)")
            break
        else:
            if not avail:
                out.status = ParseStatus.NO_PARSER
            elif not rows_needed:
                out.status = ParseStatus.VALID_EMPTY
                out.warnings.append("empty output")
            else:
                out.status = ParseStatus.PARSE_ERROR
                out.error = last_error
        if out.data is not None and out.status.has_data:
            self._annotate(out, platform, parse_cmd)
        out.duration = time.perf_counter() - t0
        return out

    @staticmethod
    def _annotate(out: ParseOutcome, platform: str, command: str) -> None:
        """Record the netfish schema and provenance of a successful parse."""
        from .schemas import normalize_result

        try:
            norm = normalize_result(platform, command, out.parser, out.data)
        except Exception as exc:  # normalization never hides the parsed data
            out.warnings.append(f"normalization failed: {type(exc).__name__}: {exc}")
            return
        out.schema = norm.schema
        out.normalization_version = norm.normalization_version
        if out.backend == "genie_native":
            from ..genie_derived import get_engine as genie_engine

            try:
                cls, _ = genie_engine().lookup(platform, command)
                out.provenance = cls.provenance()
            except ParserNotFoundError:
                pass


_default: ParserSelector | None = None


def get_selector() -> ParserSelector:
    global _default
    if _default is None:
        _default = ParserSelector()
    return _default


def set_parser_order(order: Sequence[str] | None) -> ParserSelector:
    """Replace the shared selector (``None`` = default / environment order)."""
    global _default
    _default = ParserSelector(order)
    return _default


__all__ = ["CANDIDATES", "DEFAULT_ORDER", "FEATURE_CANDIDATES", "ParseOutcome",
           "ParserSelector", "data_lines", "get_selector", "is_empty_result",
           "ntc_available", "set_parser_order", "table_coverage"]

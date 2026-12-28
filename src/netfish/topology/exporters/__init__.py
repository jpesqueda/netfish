"""Topology exporters (0.3.2).

All formats are written from the same :class:`~netfish.topology.models.NetworkTopology`
(devices are never queried again per format). HTML, VSDX, Draw.io, JSON, GraphML
and SVG need only the standard library; ``xlsx`` needs ``netfish[excel]`` and
``png`` needs the optional ``cairosvg`` (otherwise a clear error is raised).
"""

from __future__ import annotations

import copy
import dataclasses
import importlib.util
import re
from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ...exceptions import NetfishError
from ..models import NetworkTopology
from .common import DiagramOptions

if TYPE_CHECKING:
    from ..workspace import Workspace

FORMATS = ("html", "vsdx", "drawio", "json", "graphml", "svg", "xlsx", "png")
EXTENSIONS = {"html": ".html", "vsdx": ".vsdx", "drawio": ".drawio", "json": ".json",
              "graphml": ".graphml", "svg": ".svg", "xlsx": ".xlsx", "png": ".png"}
ALIASES = {"visio": "vsdx", "draw.io": "drawio", "diagrams.net": "drawio", "excel": "xlsx",
           "htm": "html"}


class ExportError(NetfishError):
    """An export format could not be written."""


def parse_formats(value: str | Iterable[str] | None, *, workbook: bool = False) -> list[str]:
    """``workbook``: ``all`` also means Excel, when openpyxl is installed."""
    skip = {"png"} if workbook and importlib.util.find_spec("openpyxl") else {"png", "xlsx"}
    items = value.split(",") if isinstance(value, str) else list(value or ["html"])
    out: list[str] = []
    for raw in items:
        f = ALIASES.get(raw.strip().lower(), raw.strip().lower())
        if not f:
            continue
        if f == "all":
            out += [x for x in FORMATS if x not in skip and x not in out]
            continue
        if f not in FORMATS:
            raise ExportError(f"unknown diagram format {raw!r}; use {', '.join(FORMATS)}")
        if f not in out:
            out.append(f)
    return out or ["html"]


_IPV4 = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?:/\d{1,2})?(?![\d.])")
_IPV6 = re.compile(r"(?<![0-9A-Fa-f:])(?:[0-9A-Fa-f]{1,4}:){2,7}[0-9A-Fa-f]{0,4}(?:/\d{1,3})?")


def redacted(topo: NetworkTopology) -> NetworkTopology:
    """A copy for sharing: no management/interface addresses, serials or descriptions.

    Every IPv4/IPv6 address anywhere in the document (node names of devices only
    known by an address included) becomes ``ip-N`` consistently, serial numbers
    become ``serial-N``, interface descriptions are removed. The original is untouched.
    """
    data = copy.deepcopy(topo.to_dict())
    for n in data["nodes"]:
        n["management_ip"] = None
        n["addresses"] = []
        for d in (n.get("interfaces") or {}).values():
            d.pop("description", None)
    for lk in data["links"]:
        for end in ("a", "b"):
            lk[end]["description"] = None
    serials = {str(n.get("serial")) for n in data["nodes"] if n.get("serial")}
    serials |= {str(m.get("serial")) for n in data["nodes"] for m in n.get("stack_members") or []
                if m.get("serial")}
    tokens: dict[str, str] = {}

    def token(prefix: str, value: str) -> str:
        key = f"{prefix}:{value}"
        if key not in tokens:
            tokens[key] = f"{prefix}-{sum(1 for k in tokens if k.startswith(prefix)) + 1}"
        return tokens[key]

    def text(value: str) -> str:
        for serial in serials:
            if serial and serial in value:
                value = value.replace(serial, token("serial", serial))
        value = _IPV4.sub(lambda m: token("ip", m.group(0).split("/")[0]), value)
        return _IPV6.sub(lambda m: token("ip", m.group(0).split("/")[0])
                         if m.group(0).count(":") >= 2 else m.group(0), value)

    def scrub(obj: Any) -> Any:
        if isinstance(obj, str):
            return text(obj)
        if isinstance(obj, dict):
            return {scrub(k) if isinstance(k, str) else k: scrub(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [scrub(v) for v in obj]
        return obj

    clean = scrub(data)
    clean["source"] = {k: v for k, v in (data.get("source") or {}).items()
                       if k in ("kind", "profile", "snapshot_taken_at")}
    out = NetworkTopology.from_dict(clean)
    out.assurance = clean.get("assurance")
    return out


def export(topo: NetworkTopology, formats: Iterable[str], outdir: str | Path,
           name: str = "topology", opts: DiagramOptions | None = None, *,
           redact: bool = False) -> dict[str, Path]:
    """Write every requested format to ``outdir/name.<ext>``; returns format -> path."""
    check_name(name)
    opts = opts or DiagramOptions()
    out = Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    src = redacted(topo) if redact else topo
    if redact:
        opts = dataclasses.replace(opts, hide_mgmt_ip=True)
    written: dict[str, Path] = {}
    for fmt in parse_formats(list(formats)):
        path = out / f"{name}{EXTENSIONS[fmt]}"
        if fmt == "json":
            src.save(path)
        elif fmt == "html":
            from . import html
            html.export(src, path, opts)
        elif fmt == "vsdx":
            from . import visio
            visio.export(src, path, opts)
        elif fmt == "drawio":
            from . import drawio
            drawio.export(src, path, opts)
        elif fmt == "graphml":
            from . import graphml
            graphml.export(src, path, opts)
        elif fmt == "svg":
            from . import svg
            svg.export(src, path, opts)
        elif fmt == "xlsx":
            from . import xlsx
            xlsx.export(src, path, opts)
        elif fmt == "png":
            try:
                import cairosvg  # type: ignore[import-not-found,unused-ignore]
            except ImportError as exc:
                raise ExportError("PNG export needs the optional cairosvg package "
                                  "(pip install cairosvg); use svg, html or vsdx instead"
                                  ) from exc
            from . import svg
            cairosvg.svg2png(bytestring=svg.render(src, opts).encode("utf-8"),
                             write_to=str(path), scale=2)
        written[fmt] = path
    return written


def check_name(name: str) -> str:
    """A plain file name: nothing is written outside the output folder."""
    if not name.strip() or name in (".", "..") or any(c in name for c in '/\\:*?"<>|\0\n'):
        raise ExportError(f"invalid output name {name!r}: give a file name without folders")
    return name


def export_workspace(ws: Workspace, formats: Iterable[str], outdir: str | Path,
                     name: str = "Network_Topology", opts: DiagramOptions | None = None, *,
                     scope: str = "visible", redact: bool = False, **selection: Any
                     ) -> tuple[dict[str, Path], dict[str, NetworkTopology]]:
    """Export the edited topology: (format -> file, format -> what the file contains).

    ``selection`` goes to :meth:`Workspace.export_topology` (``view``, ``selected``,
    ``include``, ``exclude``, ``include_excluded``). Each format is computed on its own,
    because devices can be excluded from single formats.
    """
    check_name(name)
    opts = dataclasses.replace(opts or DiagramOptions(title=ws.data["title"]), all_devices=True)
    written: dict[str, Path] = {}
    topos: dict[str, NetworkTopology] = {}
    for fmt in parse_formats(list(formats)):
        topo = ws.export_topology(scope, fmt=fmt, **selection)
        topo.layouts = {}  # positions of the workspace, not of an earlier layout
        used = opts
        if opts.group_by is None and topo.groups():
            used = dataclasses.replace(opts, group_by="group")
        if fmt == "xlsx" and not redact:  # audit sheets would defeat the redaction
            from . import xlsx

            path = Path(outdir) / f"{name}{EXTENSIONS[fmt]}"
            path.parent.mkdir(parents=True, exist_ok=True)
            written[fmt] = xlsx.export(topo, path, used, ws, scope)
        else:
            written |= export(topo, [fmt], outdir, name, used, redact=redact)
        if fmt == "vsdx":
            from .visio import validate_vsdx

            check = validate_vsdx(written[fmt])
            if not check["ok"]:
                raise ExportError("VSDX structural check failed: " + "; ".join(check["errors"]))
        topos[fmt] = topo
    return written, topos


__all__ = ["ALIASES", "EXTENSIONS", "FORMATS", "DiagramOptions", "ExportError", "export",
           "export_workspace", "parse_formats", "redacted"]

"""``netfish topology edit | update | export | views | bulk | credentials`` (0.3.3).

A project folder holds one topology::

    <project>/
        Topology_Checks/   collected evidence (snapshots)
        Discovery/         Inventory.csv, Discovery.json, Access_Status.json, plan
        Topology/          the topology of the last discovery and its -F formats
        Workspace/         original, workspace, final topology, history
        Editor/            Topology_Editor.html
        Exports/           Network_Topology.vsdx, .drawio, .xlsx, ...
        Logs/              discovery.log, export.log

Folders are only created when there is something to write in them.
"""

from __future__ import annotations

import argparse
import logging
import webbrowser
from pathlib import Path
from typing import Any

from .exceptions import TestbedError
from .logging_setup import activity_log
from .status import ExitCode

log = logging.getLogger("netfish.topology.workspace")

COMMANDS = ("edit", "update", "export", "views", "bulk", "credentials")
EDITOR = "Topology_Editor.html"


def add_parsers(tsub: Any) -> None:
    from .cli_topology import FILTER_FIELDS, GROUP_BY, _diagram_args, filter_args
    from .topology.workspace import ACTIONS, EXPORT_FORMATS, SCOPES

    def workspace(p: argparse.ArgumentParser, required: bool = True) -> None:
        p.add_argument("--workspace", "-W", type=Path, metavar="DIR", required=required,
                       help="Workspace folder, project folder, or a workspace file saved by "
                            "the editor")

    e = tsub.add_parser("edit", help="Create a workspace and open the topology editor",
                        description="Write the offline HTML editor of a topology and open it.")
    workspace(e, required=False)
    e.add_argument("--topology", type=Path, metavar="JSON", help="Topology JSON to edit")
    e.add_argument("--snapshot", "-s", type=Path, action="append", default=[], metavar="DIR",
                   help="Build the topology from a snapshot (repeatable: combined)")
    e.add_argument("--roles", type=Path, metavar="YAML", help="Role / site / group overrides")
    e.add_argument("--classification", type=Path, metavar="YAML",
                   help="Your own classification rules")
    e.add_argument("--rules", type=Path, metavar="YAML", help="Cross-device assurance rules")
    e.add_argument("--dest", type=Path, metavar="DIR",
                   help="Project folder (default: the folder of the topology or snapshot)")
    e.add_argument("--title", help="Diagram title")
    e.add_argument("--no-open", action="store_true", help="Do not open the browser")

    u = tsub.add_parser("update", help="Add a new discovery to a workspace, keeping the edits",
                        description="Give a source (-ho/-hf/-t, --snapshot or --topology), or "
                                    "none to collect the recorded seeds again (needs -u or "
                                    "--credential-profiles).")
    workspace(u)
    _diagram_args(u, formats_default="")

    x = tsub.add_parser("export", help="Export the edited topology of a workspace",
                        description="VSDX, Draw.io, Excel, JSON, SVG, GraphML and HTML of the "
                                    "edited topology. Hidden and removed devices are left out "
                                    "of the diagrams; Excel lists them in audit sheets.")
    workspace(x)
    x.add_argument("-F", "--format", default="all",
                   help="Comma-separated: html, vsdx, drawio, json, graphml, svg, xlsx, png, "
                        "all (default: all; xlsx needs netfish[excel], png needs cairosvg)")
    x.add_argument("--scope", choices=SCOPES, default=None,
                   help="visible (default): what the editor shows; selected: --select; "
                        "complete: hidden devices too; original: only the evidence; view: the "
                        "network view of --view")
    x.add_argument("--select", action="append", default=[], metavar="NAME",
                   help="Devices of --scope selected (repeatable, comma-separated)")
    x.add_argument("--view", metavar="VIEW", help="physical, logical or both, and/or a built-in "
                                                  "or saved network view")
    x.add_argument("--include-excluded", action="store_true",
                   help="Also export the devices marked 'exclude from export'")
    x.add_argument("--dest", type=Path, metavar="DIR", help="Default: <project>/Exports")
    x.add_argument("--name", default="Network_Topology", help="Base file name")
    x.add_argument("--title", help="Diagram title")
    x.add_argument("--group-by", choices=GROUP_BY, help="Group devices (containers/groups)")
    x.add_argument("--collapse-port-channels", action="store_true",
                   help="Draw one line per port-channel instead of its members")
    x.add_argument("--hide-interfaces", action="store_true", help="No interface labels")
    x.add_argument("--hide-mgmt-ip", action="store_true", help="No management IPs")
    x.add_argument("--redact", action="store_true",
                   help="Leave out addresses, serials and descriptions (for sharing)")
    filter_args(x)

    v = tsub.add_parser("views", help="List, save, activate or delete network views")
    workspace(v)
    act = v.add_mutually_exclusive_group()
    act.add_argument("--save", metavar="NAME", help="Save the --include/--exclude filters")
    act.add_argument("--use", metavar="NAME", help="Make this the active view")
    act.add_argument("--delete", metavar="NAME", help="Delete a saved view")
    filter_args(v)

    b = tsub.add_parser("bulk", help="Hide, remove, exclude or restore devices by filter",
                        description="Choose devices with filters or --device. restore without "
                                    "any restores every device and deletes the lasting rules.")
    workspace(b)
    b.add_argument("action", choices=[*ACTIONS, "restore"])
    for f in (*FILTER_FIELDS, "model", "site", "group", "hostname", "subnet", "depth"):
        b.add_argument(f"--{f}", action="append", default=[], metavar="VALUE",
                       help=f"Match by {f} (several filters: all must match)")
    b.add_argument("--device", action="append", default=[], metavar="ID",
                   help="These devices (instead of filters)")
    b.add_argument("--persistent", action="store_true",
                   help="Also apply to matching devices found by later discoveries")
    b.add_argument("--formats", metavar="LIST",
                   help=f"With exclude: only these formats ({', '.join(EXPORT_FORMATS)})")
    b.add_argument("--reason", help="Stored in the change history")
    b.add_argument("--dry-run", action="store_true", help="Only show what would change")

    c = tsub.add_parser("credentials", help="Check a credential profiles file (no secrets shown)")
    c.add_argument("--credential-profiles", type=Path, metavar="YAML", required=True)
    c.add_argument("--topology", type=Path, metavar="JSON",
                   help="Show the profile of every device of this topology")
    workspace(c, required=False)


# --------------------------------------------------------------------------- #
def load_workspace(path: Path) -> Any:
    from .topology.workspace import Workspace, WorkspaceError

    try:
        return Workspace.load(path)
    except WorkspaceError as exc:
        raise TestbedError(str(exc)) from exc


def project_of(path: Path) -> Path:
    """The project folder of a workspace folder or file."""
    p = path.resolve()
    if not p.is_dir():
        p = p.parent
    return p.parent if p.name in ("Workspace", "Topology", "Editor", "Discovery") else p


def write_editor(ws: Any, project: Path) -> Path:
    from .topology.exporters import editor

    out = project / "Editor"
    out.mkdir(parents=True, exist_ok=True)
    page: Path = editor.export(ws, out / EDITOR)
    return page


def write_project(args: argparse.Namespace, topo: Any, folder: Path) -> dict[str, Path]:
    """Discovery, Workspace and Editor folders after ``topology discover``."""
    from .cli_topology import view_options
    from .topology.discovery import write_files
    from .topology.workspace import WORKSPACE, Workspace

    project = args.dest.resolve() if args.dest else folder.parent
    found = write_files(topo, project / "Discovery", getattr(args, "_run", None))
    target = project / "Workspace"
    if (target / WORKSPACE).is_file():
        ws = load_workspace(target)
        print("The workspace already exists: its edits are kept")
        _print_update(ws.update(topo, reason="topology discover"))
    else:
        ws = Workspace.create(topo, title=args.title or "Network Topology", source="cli")
        network = view_options(args)[1]
        if network not in (None, "complete"):
            ws.use_view(network)
    files = ws.save(target)
    page = write_editor(ws, project)
    print(f"  inventory {found['Inventory.csv']}")
    print(f"  workspace {files['workspace']}")
    print(f"  editor    {page}")
    return {**found, **files, "editor": page}


def _print_update(report: dict[str, Any]) -> None:
    print(f"Update: {len(report['added'])} new device(s), "
          f"{len(report['not_observed'])} not observed this time (kept), "
          f"{len(report['conflicts'])} conflict(s)")
    for c in report["conflicts"][:10]:
        print(f"  conflict: {c['message']}")


def _print_counts(ws: Any) -> None:
    c = ws.counts()
    print(f"Devices: {c['total_devices']} total, {c['visible_devices']} visible, "
          f"{c['hidden_devices']} hidden, {c['removed_devices']} removed; "
          f"links: {c['visible_links']} of {c['total_links']} visible")


# --------------------------------------------------------------------------- #
def dispatch(args: argparse.Namespace) -> int:
    from .topology.workspace import WorkspaceError

    try:
        return int({"edit": _edit, "update": _update, "export": _export, "views": _views,
                    "bulk": _bulk, "credentials": _credentials}[args.topology_cmd](args))
    except WorkspaceError as exc:
        raise TestbedError(str(exc)) from exc


def _edit(args: argparse.Namespace) -> int:
    from .cli_topology import build
    from .topology.workspace import WORKSPACE, Workspace

    if sum(map(bool, (args.workspace, args.topology, args.snapshot))) != 1:
        raise TestbedError("give one of --topology FILE, --snapshot DIR or --workspace DIR")
    if args.workspace:
        ws = load_workspace(args.workspace)
        project = args.dest.resolve() if args.dest else project_of(args.workspace)
    else:
        args.layout, args.positions, args.no_validate = "automatic", None, False
        args.host, args.host_file, args.testbed = [], None, None
        topo, folder = build(args)
        project = args.dest.resolve() if args.dest else (
            folder.parent if args.snapshot else project_of(folder))
        ws = None
        if (project / "Workspace" / WORKSPACE).is_file():
            ws = load_workspace(project / "Workspace")
            if ws.original.fingerprint() != topo.fingerprint():
                raise TestbedError(
                    f"{project / 'Workspace'} belongs to other evidence: use 'netfish topology "
                    "update --workspace ... --topology ...' to add it, or --dest for a new "
                    "project")
            print("Opening the existing workspace (its edits are kept)")
        if ws is None:
            ws = Workspace.create(topo, title=args.title or "Network Topology", source="cli")
    ws.save(project / "Workspace")
    page = write_editor(ws, project)
    _print_counts(ws)
    print(f"  workspace {project / 'Workspace'}")
    print(f"  editor    {page}")
    if not args.no_open and not webbrowser.open(page.as_uri()):
        print("  no browser could be opened: open the file above")
    return int(ExitCode.OK)


def _update(args: argparse.Namespace) -> int:
    from .cli_topology import _export as export_formats
    from .cli_topology import _Stop, build
    from .topology.discovery import write_files

    ws = load_workspace(args.workspace)
    project = project_of(args.workspace)
    if not (args.host or args.host_file or args.testbed or args.snapshot or args.topology):
        _recorded_source(args, ws)
    live = bool(args.host or args.host_file or args.testbed)
    if live and str(args.output) == "." and not args.change:
        args.output = project
        args.timestamp = not args.overwrite  # older evidence is kept
    try:
        with activity_log(project / "Logs" / "discovery.log"):
            topo, _ = build(args)
            report = ws.update(topo, reason="topology update")
            log.info("update: added=%s not_observed=%s conflicts=%s", report["added"],
                     report["not_observed"], report["conflicts"])
    except _Stop as stop:
        return stop.code
    _print_update(report)
    ws.save(project / "Workspace")
    page = write_editor(ws, project)
    write_files(ws.original, project / "Discovery", getattr(args, "_run", None))
    _print_counts(ws)
    print(f"  editor    {page}")
    if args.format:
        export_formats(args, ws.export_topology("visible"), project / "Exports")
    return int(ExitCode.OK)


def _recorded_source(args: argparse.Namespace, ws: Any) -> None:
    """The seeds and limits of the last live discovery."""
    src = ws.original.source
    if src.get("kind") != "live" or not src.get("seeds"):
        raise TestbedError("this workspace has no recorded seeds: give -ho/-hf/-t, --snapshot "
                           "or --topology")
    args.host = list(src["seeds"])
    policy = src.get("policy") or {}
    if not (args.recursive or args.selective or args.seed_only):
        args.recursive = src.get("mode") == "recursive"
        args.selective = src.get("mode") == "selective"
        if args.recursive and not args.scope and not args.allow:
            args.scope, args.allow = policy.get("scope") or [], policy.get("allow") or []
            args.max_depth = policy.get("max_depth") or args.max_depth
            args.max_devices = policy.get("max_devices") or args.max_devices
        args.deny = [*args.deny, *(policy.get("exclude") or [])]
        for f, values in (policy.get("no_ssh") or {}).items():
            name = f"no_ssh_{f}"
            setattr(args, name, [*(getattr(args, name, None) or []), *values])
    print(f"Collecting the recorded seeds again: {', '.join(args.host)} "
          f"({src.get('mode') or 'seed-only'}"
          + (f", scope {', '.join(args.scope)}" if args.scope else "") + ")")


def _export(args: argparse.Namespace) -> int:
    from .cli_topology import _conditions, _split, report_files, view_options
    from .topology.exporters import DiagramOptions, ExportError, export_workspace, parse_formats

    ws = load_workspace(args.workspace)
    layer, network = view_options(args, ws.data["views"])
    if not args.view:
        layer = ws.data["layer"]
    selected = _split(args.select)
    scope = args.scope or ("selected" if selected else "view" if network else "visible")
    if (scope == "selected") != bool(selected):
        raise TestbedError("--scope selected and --select go together")
    if (scope == "view") != bool(network):
        raise TestbedError("--scope view and a network view in --view go together")
    try:
        formats = parse_formats(args.format, workbook=True)
    except ExportError as exc:
        raise TestbedError(str(exc)) from exc
    project = project_of(args.workspace)
    dest = args.dest or project / "Exports"
    opts = DiagramOptions(
        view=layer, hide_interfaces=args.hide_interfaces, hide_mgmt_ip=args.hide_mgmt_ip,
        collapse_port_channels=args.collapse_port_channels, group_by=args.group_by,
        title=args.title or ws.data["title"])
    with activity_log(project / "Logs" / "export.log"):
        written, topos = export_workspace(
            ws, formats, dest, args.name, opts, scope=scope, view=network, selected=selected,
            include=_conditions(args, "include"), exclude=_conditions(args, "exclude"),
            include_excluded=args.include_excluded, redact=args.redact)
        for fmt, path in written.items():
            log.info("export %s scope=%s devices=%d links=%d -> %s", fmt, scope,
                     len(topos[fmt].nodes), len(topos[fmt].links), path)
    _print_counts(ws)
    sizes = {(len(t.nodes), len(t.links)) for t in topos.values()}
    for devices, links in sorted(sizes, reverse=True):
        fmts = [f for f, t in topos.items() if (len(t.nodes), len(t.links)) == (devices, links)]
        print(f"Exported ({scope}): {devices} devices, {links} links: {', '.join(fmts)}")
    report_files(written)
    return int(ExitCode.OK)


def _views(args: argparse.Namespace) -> int:
    from .cli import _table
    from .cli_topology import _conditions
    from .topology.filters import PRESETS

    ws = load_workspace(args.workspace)
    include, exclude = _conditions(args, "include"), _conditions(args, "exclude")
    if bool(include or exclude) != bool(args.save):
        raise TestbedError("--save NAME and at least one --include-... or --exclude-... go "
                           "together")
    if args.save:
        ws.save_view(args.save, {k: v for k, v in (("include", include), ("exclude", exclude))
                                 if v})
    elif args.use:
        ws.use_view(args.use)
    elif args.delete:
        ws.delete_view(args.delete)
    if args.save or args.use or args.delete:
        _save(ws, args.workspace)
    rows = []
    for name in [*PRESETS, *ws.data["views"]]:
        ids = ws.visible_ids(name)
        rows.append(("*" if name == ws.data["active_view"] else "", name,
                     "built-in" if name in PRESETS else "saved", str(len(ids))))
    _table(("Active", "View", "Kind", "Devices"), rows)
    return int(ExitCode.OK)


def _save(ws: Any, source: Path) -> None:
    project = project_of(source)
    ws.save(project / "Workspace")
    write_editor(ws, project)


def _bulk(args: argparse.Namespace) -> int:
    from .cli_topology import FILTER_FIELDS, _split
    from .topology.filters import check_conditions, matches

    ws = load_workspace(args.workspace)
    fields = (*FILTER_FIELDS, "model", "site", "group", "hostname", "subnet", "depth")
    try:
        cond = check_conditions({f: v for f in fields if (v := _split(getattr(args, f)))})
    except ValueError as exc:
        raise TestbedError(str(exc)) from exc
    names = _split(args.device)
    everything = args.action == "restore" and not cond and not names
    if bool(cond) == bool(names) and not everything:
        raise TestbedError("give either --device or at least one filter (--category, ...)")
    if args.formats and args.action != "exclude":
        raise TestbedError("--formats only works with exclude")
    topo = ws.topology()
    ids = names or sorted(i for i, n in topo.nodes.items() if everything or matches(n, cond))
    missing = [i for i in ids if i not in topo.nodes]
    if missing:
        raise TestbedError("unknown device(s): " + ", ".join(missing))
    links = [lk for lk in ws.final().links if set(lk.devices) & set(ids)]
    print(f"{args.action}: {len(ids)} device(s), {len(links)} link(s) affected. "
          "Original evidence will be preserved.")
    if args.dry_run or not ids:
        for i in ids[:50]:
            print(f"  {i}")
        return int(ExitCode.OK)
    target: Any = names or cond
    if args.action == "restore":
        ws.restore(None if everything else target, reason=args.reason)
    elif args.action == "exclude":
        ws.exclude(target, _split([args.formats]) if args.formats else None,
                   persistent=args.persistent, reason=args.reason)
    else:
        getattr(ws, args.action)(target, persistent=args.persistent, reason=args.reason)
    _save(ws, args.workspace)
    _print_counts(ws)
    return int(ExitCode.OK)


def _credentials(args: argparse.Namespace) -> int:
    from .cli import _table
    from .topology.credentials import CredentialProfiles
    from .topology.models import NetworkTopology

    profiles = CredentialProfiles.load(args.credential_profiles)

    def marker(value: Any) -> str:
        return str(value).partition("{")[0] + "{...}" if value else "-"

    _table(("Profile", "Connections", "User name", "Password", "Enable"),
           [(name, "allowed" if profiles.allowed(name) else "forbidden",
             "-" if not p.get("username") else marker(p["username"])
             if str(p["username"]).startswith("%") else str(p["username"]),
             marker(p.get("password")), marker(p.get("enable_password")))
            for name, p in profiles.profiles.items()])
    if args.topology or args.workspace:
        try:
            topo = NetworkTopology.load(args.topology) if args.topology else load_workspace(
                args.workspace).topology()
        except ValueError as exc:
            raise TestbedError(str(exc)) from exc
        print()
        _table(("Device", "Category", "Address", "Profile"),
               [(n.id, n.category, n.management_ip or "-", profiles.profile_for(n) or "-")
                for n in sorted(topo.nodes.values(), key=lambda n: n.id)])
    return int(ExitCode.OK)


__all__ = ["COMMANDS", "add_parsers", "dispatch", "load_workspace", "project_of",
           "write_editor", "write_project"]

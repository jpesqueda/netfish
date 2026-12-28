"""``netfish diagram`` and ``netfish topology`` (0.3.2, hybrid discovery in 0.3.3).

Sources (one of):

* ``--snapshot DIR`` (repeatable: several snapshots are combined) - offline;
* ``--topology FILE`` - a topology JSON written before (offline, no rebuild);
* ``-ho/-hf/-t`` - live, read-only collection with the ``topology`` profile
  (saved as ``<CHANGE>/Topology_Checks`` evidence, then built offline).

Discovery modes: ``--seed-only`` (default) collects only the given devices,
``--selective`` asks which neighbors to collect, ``--recursive`` collects the neighbors
inside ``--scope`` CIDRs, up to ``--max-depth`` rounds and ``--max-devices`` devices in
total: netfish never connects to every neighbor it discovers. The commands that work on
a workspace (``edit``, ``update``, ``export``, ``views``) are in :mod:`.cli_workspace`.
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import json
import logging
import sys
from pathlib import Path
from typing import Any

from .exceptions import NetfishError, TestbedError
from .status import ExitCode

log = logging.getLogger("netfish.topology.cli")

VIEWS = ("physical", "logical", "both")
#: fields of --include-X / --exclude-X / --no-ssh-X
FILTER_FIELDS = ("category", "family", "vendor", "role")
GROUP_BY = ("site", "role", "vendor", "family", "group")


def _diagram_args(p: argparse.ArgumentParser, *, formats_default: str) -> None:
    from .cli_activity import _collection_args
    from .topology.layout import LAYOUTS

    off = p.add_argument_group("offline sources")
    off.add_argument("--snapshot", "-s", type=Path, action="append", default=[],
                     metavar="DIR", help="Build from a saved snapshot (repeatable: combined)")
    off.add_argument("--topology", type=Path, metavar="JSON",
                     help="Use a topology JSON written by netfish (no rebuild)")
    _collection_args(p)
    out = p.add_argument_group("diagram")
    out.add_argument("-F", "--format", default=formats_default,
                     help="Comma-separated: html, vsdx, drawio, json, graphml, svg, xlsx, png, "
                          f"all (default: {formats_default})")
    out.add_argument("--dest", type=Path, metavar="DIR",
                     help="Output directory (default: <CHANGE>/Topology for a live collection, "
                          "next to the snapshot or topology file otherwise)")
    out.add_argument("--name", default="topology", help="Base file name (default: topology)")
    out.add_argument("--title", help="Diagram title")
    out.add_argument("--layout", choices=LAYOUTS, default="automatic",
                     help="Layout (default: automatic)")
    out.add_argument("--view", default="physical", metavar="VIEW",
                     help="physical, logical or both (overview page) and/or a network view: "
                          "complete, infrastructure-only, campus, data-center, routing-only, "
                          "wireless, endpoints-only, no-endpoints; comma-separated")
    out.add_argument("--group-by", choices=GROUP_BY, help="Group devices (containers/groups)")
    out.add_argument("--collapse-port-channels", action="store_true",
                     help="Draw one line per port-channel instead of its members")
    out.add_argument("--hide-interfaces", action="store_true", help="No interface labels")
    out.add_argument("--hide-mgmt-ip", action="store_true", help="No management IPs")
    out.add_argument("--positions", type=Path, metavar="JSON",
                     help="Saved node positions (the HTML viewer's 'Save positions')")
    out.add_argument("--save-positions", type=Path, metavar="JSON",
                     help="Write the computed positions here (to reuse them later)")
    out.add_argument("--roles", type=Path, metavar="YAML",
                     help="Role / site / group overrides (docs/topology-discovery.md)")
    out.add_argument("--classification", type=Path, metavar="YAML",
                     help="Your own classification rules (docs/device-classification.md)")
    out.add_argument("--rules", type=Path, metavar="YAML",
                     help="Cross-device assurance rules (docs/cross-device-assurance.md)")
    out.add_argument("--no-validate", action="store_true",
                     help="Do not run the cross-device assurance (links keep their "
                          "operational colour only)")
    out.add_argument("--redact", action="store_true",
                     help="Leave out management IPs, addresses, serials, interface IPs and "
                          "descriptions (for sharing)")
    filter_args(p)
    discovery_args(p)


def filter_args(p: argparse.ArgumentParser) -> None:
    g = p.add_argument_group("filters (what is drawn; the evidence is not changed)")
    for f in FILTER_FIELDS:
        plural = {"category": "categories", "family": "families"}.get(f, f"{f}s")
        g.add_argument(f"--include-{f}", action="append", default=[], metavar="NAME",
                       help=f"Only these {plural} (repeatable, comma-separated)")
        g.add_argument(f"--exclude-{f}", action="append", default=[], metavar="NAME",
                       help=f"Leave these {plural} out")


def discovery_args(p: argparse.ArgumentParser) -> None:
    rec = p.add_argument_group("discovery mode (live only)")
    mode = rec.add_mutually_exclusive_group()
    mode.add_argument("--seed-only", action="store_true",
                      help="Collect only the given devices (default); neighbors are drawn "
                           "from CDP/LLDP without connecting to them")
    mode.add_argument("--selective", action="store_true",
                      help="Choose which discovered neighbors to collect")
    mode.add_argument("--recursive", action="store_true",
                      help="Also collect discovered neighbors inside --scope")
    rec.add_argument("--scope", action="append", default=[], metavar="CIDR",
                     help="Authorized address range (repeatable; required with --recursive)")
    rec.add_argument("--allow", action="append", default=[], metavar="ITEM",
                     help="Also authorized: address, CIDR or hostname pattern")
    rec.add_argument("--deny", action="append", default=[], metavar="ITEM",
                     help="Never contacted: address, CIDR or hostname pattern")
    for f in ("category", "family", "vendor"):
        rec.add_argument(f"--no-ssh-{f}", action="append", default=[], metavar="NAME",
                         help=f"Never log in to discovered devices of this {f}")
    rec.add_argument("--max-depth", type=int, default=1, metavar="N",
                     help="Expansion rounds of --recursive (default: 1, max 5)")
    rec.add_argument("--max-devices", type=int, default=50, metavar="N",
                     help="Maximum devices in total (default: 50)")
    rec.add_argument("--select", action="append", default=[], metavar="NAME",
                     help="With --selective: these neighbors (name, address or pattern)")
    rec.add_argument("--select-category", action="append", default=[], metavar="NAME",
                     help="With --selective: every authorized neighbor of a category")
    rec.add_argument("--select-family", action="append", default=[], metavar="NAME",
                     help="With --selective: every authorized neighbor of a family")
    rec.add_argument("--select-all", action="store_true",
                     help="With --selective: every authorized neighbor")
    rec.add_argument("--credential-profiles", type=Path, metavar="YAML",
                     help="Credentials by category, family, scope, ... "
                          "(docs/credential-profiles.md)")


def add_parsers(sub: Any) -> None:
    from .topology.validation import AREAS

    d = sub.add_parser("diagram", help="Network diagram (HTML, Visio, Draw.io, ...) from a "
                                       "snapshot, a topology file or a live collection",
                       description="Discover the topology (read-only) and draw it.")
    _diagram_args(d, formats_default="html")
    t = sub.add_parser("topology", help="Topology discovery and cross-device assurance")
    tsub = t.add_subparsers(dest="topology_cmd", required=True)
    disc = tsub.add_parser("discover", help="Discover the topology and save it as JSON "
                                            "(plus any -F format)")
    _diagram_args(disc, formats_default="json,html")
    disc.add_argument("--no-workspace", action="store_true",
                      help="Do not write the Discovery, Workspace and Editor folders")
    val = tsub.add_parser("validate", help="Cross-device assurance: both ends of every link, "
                                           "redundancy and possible single points of failure")
    _diagram_args(val, formats_default="json,html")
    val.add_argument("--only", choices=AREAS, default="all",
                     help="Report (and set the exit code from) one area only: physical, l2, l3, "
                          "etherchannel, redundancy or risks (default: all)")
    val.add_argument("--json", type=Path, dest="json_out", metavar="FILE",
                     help="Also write the assurance result as JSON here")
    show = tsub.add_parser("show", help="Print the devices and links of a topology")
    show.add_argument("--topology", type=Path, metavar="JSON")
    show.add_argument("--snapshot", "-s", type=Path, action="append", default=[], metavar="DIR")
    show.add_argument("--roles", type=Path, metavar="YAML")
    show.add_argument("--workspace", type=Path, metavar="DIR",
                      help="Show the edited topology of a workspace")
    show.add_argument("--json", action="store_true", help="Print the topology JSON")
    from . import cli_workspace

    cli_workspace.add_parsers(tsub)


# --------------------------------------------------------------------------- #
class _Stop(Exception):
    """Live collection ended without a snapshot to draw (dry run or failure)."""

    def __init__(self, code: int) -> None:
        super().__init__(code)
        self.code = code


def _split(values: Any) -> list[str]:
    """``["a,b", "c"]`` -> ``["a", "b", "c"]`` (repeatable, comma-separated options)."""
    return [x.strip() for v in values or [] for x in str(v).split(",") if x.strip()]


def _conditions(args: argparse.Namespace, prefix: str) -> dict[str, list[str]]:
    """``--include-category`` ... -> ``{"category": [...]}``, checked."""
    from .topology.filters import check_conditions

    cond = {f: v for f in FILTER_FIELDS
            if (v := _split(getattr(args, f"{prefix}_{f}", None)))}
    try:
        return check_conditions(cond, f"--{prefix.replace('_', '-')}-...")
    except ValueError as exc:
        raise TestbedError(str(exc)) from exc


def _policy(args: argparse.Namespace) -> Any:
    """The discovery policy of the options (validated before connecting)."""
    from .topology.credentials import CredentialProfiles
    from .topology.discovery import DiscoveryPolicy

    selective = bool(getattr(args, "selective", False))
    if args.recursive:
        if not args.scope and not getattr(args, "allow", None):
            raise TestbedError("--recursive needs at least one --scope CIDR (authorized "
                               "range): netfish never connects to every neighbor")
        if not 1 <= args.max_depth <= 5:
            raise TestbedError("--max-depth must be 1..5 and --max-devices >= 1")
    if args.max_devices < 1:
        raise TestbedError("--max-depth must be 1..5 and --max-devices >= 1")
    path = getattr(args, "credential_profiles", None)
    profiles = CredentialProfiles.load(path) if path else None
    if (args.recursive or selective) and args.testbed and profiles is None:
        raise TestbedError("--recursive and --selective need credentials for the discovered "
                           "devices: use -ho/-hf with -u, or add --credential-profiles (a "
                           "testbed only has the credentials of its own devices)")
    try:
        return DiscoveryPolicy(
            mode="recursive" if args.recursive else "selective" if selective else "seed-only",
            scopes=_split(args.scope), allow=_split(getattr(args, "allow", None)),
            exclude=_split(getattr(args, "deny", None)), no_ssh=_conditions(args, "no_ssh"),
            max_depth=args.max_depth, max_devices=args.max_devices, credentials=profiles,
            default_credentials=bool(getattr(args, "username", None)) or profiles is None)
    except ValueError as exc:
        raise TestbedError(f"--scope: {exc}") from exc


def _selector(args: argparse.Namespace) -> Any:
    """How ``--selective`` chooses: options, or the menu on a terminal."""
    from .topology import picker

    if not getattr(args, "selective", False):
        return None
    names, cats, fams = (_split(getattr(args, k, None)) for k in (
        "select", "select_category", "select_family"))
    if names or cats or fams or getattr(args, "select_all", False):
        return picker.from_options(names, cats, fams, bool(getattr(args, "select_all", False)))
    ask = getattr(args, "_ask", None)  # the interactive mode has its own input
    if ask is None and not sys.stdin.isatty():
        raise TestbedError("--selective needs a terminal, or one of --select, "
                           "--select-category, --select-family, --select-all")
    return lambda topo, dec: picker.pick(topo, dec, **({"ask": ask} if ask else {}))


def _seed_credentials(policy: Any) -> Any:
    """Credentials of a device before it is known: by name and address."""
    from .topology.models import DeviceNode

    def lookup(record: Any, resolve: bool) -> dict[str, Any] | None:
        node = DeviceNode(id=record.name, hostname=record.name, management_ip=record.address)
        name = policy.credentials.profile_for(node, record.address)
        return _profile_credentials(policy, name, record.name) if name and resolve else \
            {"username": "profile"} if name else None

    return lookup


def _profile_credentials(policy: Any, name: str, device: str) -> dict[str, Any]:
    if not policy.credentials.allowed(name):
        raise TestbedError(f"{device}: credential profile {name!r} does not allow connections")
    cred = policy.credentials.resolve(name)
    return {"username": cred.username, "password": cred.password,
            "enable_password": cred.enable_password}


def _live(args: argparse.Namespace) -> list[Path]:
    """Collect (read-only) with the topology profile; returns the snapshot paths.

    The discovery engine decides which neighbors are collected; its result (topology,
    plan, access status) is left in ``args._run``.
    """
    from .assurance.activity import Activity
    from .cli_activity import _collect
    from .snapshot import Snapshot
    from .topology.build import inputs_from_snapshot
    from .topology.discovery import HybridDiscovery
    from .topology.picker import Cancelled

    policy, select = _policy(args), _selector(args)
    if not args.profile and not args.features and not args.commands \
            and not args.command_file:
        args.profile = "topology"
    args._password_cache = {}  # one prompt for every round
    if policy.credentials is not None and not args.testbed:
        args._credentials_for = _seed_credentials(policy)
    command = args.cmd
    args.cmd = "topology"  # the collection phase: <CHANGE>/Topology_Checks
    try:
        code = _collect(args)
    finally:
        args.cmd = command
    if args.dry_run or code in (int(ExitCode.INVALID_INPUT), int(ExitCode.COLLECTION_FAILED)):
        raise _Stop(code)
    activity = Activity.create(args.output, args.change)
    paths = [activity.latest("topology")]

    def collect(targets: Any, depth: int) -> list[Any]:
        ns = copy.copy(args)  # a round: other devices, same options
        ns.host, ns.host_file, ns.testbed, ns.devices = [], None, None, []
        ns._reuse_records = [t.record() for t in targets]
        ns.timestamp, ns.overwrite, ns.cmd = True, False, "topology"
        ns.resume, ns.retry_failed, ns.platform = False, None, None
        by_name = {t.name: t.profile for t in targets}
        ns._credentials_for = lambda rec, resolve: _profile_credentials(
            policy, by_name[rec.name], rec.name) if by_name.get(rec.name) else None
        _collect(ns)
        path = activity.latest("topology")
        paths.append(path)
        return inputs_from_snapshot(Snapshot.load(path))

    engine = HybridDiscovery(collect, policy, select=select, say=_say,
                             overrides=getattr(args, "_overrides", None))
    try:
        args._run = engine.run(inputs_from_snapshot(Snapshot.load(paths[0])))
    except Cancelled:
        print(f"Cancelled: the collected evidence stays in {paths[0]}")
        raise _Stop(int(ExitCode.OK)) from None
    args._run.topology.source["policy"] = {
        k: v for k, v in {"scope": policy.scopes, "allow": policy.allow,
                          "exclude": policy.exclude, "no_ssh": policy.no_ssh,
                          "max_depth": policy.max_depth, "max_devices": policy.max_devices,
                          }.items() if v}
    return paths


def _say(text: str) -> None:
    log.info("%s", text)
    print(text)


def build(args: argparse.Namespace) -> tuple[Any, Path]:
    """The topology (built, roles applied, validated, laid out) and its default folder."""
    from .snapshot import Snapshot
    from .topology import layout
    from .topology.build import build_topology, inputs_from_snapshot
    from .topology.models import NetworkTopology
    from .topology.roles import apply_roles, load_overrides
    from .topology.validation import RulesError, TopologyRules, validate

    sources = sum(bool(x) for x in (args.snapshot, args.topology,
                                    getattr(args, "host", None) or getattr(args, "host_file",
                                                                           None)
                                    or getattr(args, "testbed", None)))
    if sources != 1:
        raise TestbedError("give one source: --snapshot DIR, --topology FILE or -ho/-hf/-t "
                           "(live collection)")
    if getattr(args, "layout", None) is not None:
        view_options(args)  # an unknown view: error before connecting
        for prefix in ("include", "exclude"):
            _conditions(args, prefix)
    try:
        overrides = load_overrides(args.roles)
        if getattr(args, "classification", None):
            from .topology.classify import load_rules

            overrides["classification"] = load_rules(args.classification)
    except ValueError as exc:
        raise TestbedError(str(exc)) from exc
    args._overrides = overrides
    if args.topology:
        try:
            topo = NetworkTopology.load(args.topology)
        except ValueError as exc:
            raise TestbedError(str(exc)) from exc
        if overrides.get("classification"):
            from .topology.build import apply_classification

            apply_classification(topo, overrides["classification"])
        if overrides:
            apply_roles(topo, overrides)
        folder = args.topology.resolve().parent
        paths: list[Path] = []
    else:
        paths = list(args.snapshot) if args.snapshot else _live(args)
        inputs: list[Any] = []
        names: set[str] = set()
        for p in paths:
            snap = Snapshot.load(p)
            for i in inputs_from_snapshot(snap):
                if i.name in names:  # a later snapshot of the same device wins
                    inputs = [x for x in inputs if x.name != i.name]
                names.add(i.name)
                inputs.append(i)
        if len(paths) == 1:
            topo = build_topology(Snapshot.load(paths[0]), overrides=overrides)
        else:
            topo = build_topology(inputs, overrides=overrides)
        run = getattr(args, "_run", None)
        if run is not None:  # the engine knows why each device was not collected
            run.topology.source = {**topo.source, **run.topology.source}
            run.topology.collected_at = topo.collected_at
            topo = run.topology
        topo.source.update({"kind": "snapshot" if args.snapshot else "live",
                            "path": ", ".join(str(p) for p in paths)})
        folder = Path(paths[-1]).resolve().parent / "Topology"
    if not getattr(args, "no_validate", False) or getattr(args, "topology_cmd", None) == \
            "validate":
        try:
            rules = TopologyRules.load(args.rules)
        except RulesError as exc:
            raise TestbedError(f"--rules: {exc}") from exc
        validate(topo, rules)
    positions = layout.load_positions(getattr(args, "positions", None))
    layout.compute(topo, getattr(args, "layout", "automatic"), positions=positions)
    return topo, folder


def _print_summary(topo: Any) -> None:
    s = topo.summary()
    print(f"Topology {topo.topology_id or topo.fingerprint()}: {s['devices']} devices "
          f"({s['collected_devices']} collected, {s['discovered_devices']} discovered), "
          f"{s['physical_links']} physical links, {s['logical_links']} logical links")
    if s["links_by_status"]:
        print("  links: " + ", ".join(f"{k} {v}" for k, v in s["links_by_status"].items()))
    print("  roles: " + ", ".join(f"{k} {v}" for k, v in s["roles"].items()))
    for w in topo.warnings[:10]:
        print(f"  warning: {w}")
    if len(topo.warnings) > 10:
        print(f"  ... {len(topo.warnings) - 10} more warnings (see the report)")


def _print_assurance(result: dict[str, Any]) -> None:
    area = f" ({result['area']})" if result.get("area") not in (None, "all") else ""
    print(f"Cross-device assurance{area}: {result['status']} "
          + " ".join(f"{k}={v}" for k, v in result["counts"].items()))
    for f in result["findings"][:25]:
        print(f"  [{f['status']}] {f['message']}")
    if len(result["findings"]) > 25:
        print(f"  ... {len(result['findings']) - 25} more findings (see the report)")
    for r in result["redundancy"]:
        if r["status"] != "PASS":
            print(f"  [{r['status']}] redundancy {r['device']}: {r['message']}")
    for r in result["risks"]:
        print(f"  [{r['status']}] possible risk: {r['message']}")


def view_options(args: argparse.Namespace, saved: Any = ()) -> tuple[str, str | None]:
    """``--view`` -> (layer, network view or ``None``)."""
    from .topology.filters import PRESETS, preset_name

    layer, network = None, None
    for name in _split([getattr(args, "view", None) or ""]):
        if name.lower() in VIEWS:
            layer = name.lower()
        elif name in saved or preset_name(name):
            network = name if name in saved else preset_name(name)
        else:
            raise TestbedError(f"--view: unknown view {name!r}; use "
                               + ", ".join([*VIEWS, *PRESETS, *saved]))
    if layer is None:
        kinds = network in PRESETS and PRESETS[network].get("link_kinds")
        layer = "logical" if kinds else "physical"
    return layer, network


def filtered(args: argparse.Namespace, topo: Any) -> Any:
    """The part of ``topo`` that ``--view`` and the filters keep."""
    from .topology.filters import PRESETS, excluded_by, matches, subset, view_ids, view_link_ok

    _, network = view_options(args)
    include, exclude = _conditions(args, "include"), _conditions(args, "exclude")
    if network in (None, "complete") and not include and not exclude:
        return topo
    view = PRESETS[network or "complete"]
    ids = {i for i in view_ids(topo, view)
           if (not include or matches(topo.nodes[i], include))
           and not (exclude and excluded_by(topo.nodes[i], exclude))}
    print(f"Filters: {len(ids)} of {len(topo.nodes)} devices are exported")
    return subset(topo, ids, lambda lk: view_link_ok(lk.kind, view))


def _export(args: argparse.Namespace, topo: Any, folder: Path) -> dict[str, Path]:
    from .topology import layout
    from .topology.exporters import DiagramOptions, ExportError, export, parse_formats

    try:
        formats = parse_formats(args.format)
    except ExportError as exc:
        raise TestbedError(str(exc)) from exc
    topo = filtered(args, topo)
    opts = DiagramOptions(view=view_options(args)[0], hide_interfaces=args.hide_interfaces,
                          hide_mgmt_ip=args.hide_mgmt_ip,
                          collapse_port_channels=args.collapse_port_channels,
                          group_by=args.group_by, title=args.title or "Network Topology")
    dest = args.dest or folder
    written = export(topo, formats, dest, args.name, opts, redact=args.redact)
    if args.save_positions:
        layout.save_positions(topo, args.save_positions)
        written["positions"] = args.save_positions
    report_files(written)
    return written


def report_files(written: dict[str, Path]) -> None:
    for fmt, path in written.items():
        print(f"  {fmt:8} {path}")
    if "vsdx" in written:
        from .topology.exporters.visio import validate_vsdx

        check = validate_vsdx(written["vsdx"])
        if not check["ok"]:
            raise NetfishError("VSDX structural check failed: " + "; ".join(check["errors"]))
        print("  vsdx structural check: OK (open it in Visio for the visual check)")


def _discovery_log(args: argparse.Namespace) -> Any:
    """``<project>/Logs/discovery.log`` for ``topology discover`` on live devices."""
    from .assurance.activity import Activity
    from .logging_setup import activity_log

    if getattr(args, "topology_cmd", None) != "discover" or args.dry_run or not (
            args.host or args.host_file or args.testbed):
        return contextlib.nullcontext()
    return activity_log(Activity.create(args.output, args.change).logs / "discovery.log")


def dispatch(args: argparse.Namespace) -> int:
    from . import cli_workspace

    if getattr(args, "topology_cmd", None) == "show":
        return _show(args)
    if getattr(args, "topology_cmd", None) in cli_workspace.COMMANDS:
        return cli_workspace.dispatch(args)
    try:
        with _discovery_log(args):
            topo, folder = build(args)
    except _Stop as stop:
        return stop.code
    print()
    _print_summary(topo)
    code = int(ExitCode.OK)
    validating = getattr(args, "topology_cmd", None) == "validate"
    result = topo.assurance
    if validating and result is not None:
        from .topology.validation import focus

        result = focus(result, args.only)
    if result is not None:
        _print_assurance(result)
    if validating:
        from .topology.validation import exit_code

        assert result is not None
        code = exit_code(result)
        if args.json_out:
            args.json_out.parent.mkdir(parents=True, exist_ok=True)
            args.json_out.write_text(json.dumps(result, indent=2, default=str),
                                     encoding="utf-8")
            print(f"  json     {args.json_out}")
    print()
    _export(args, topo, folder)
    if getattr(args, "topology_cmd", None) == "discover" and not args.no_workspace:
        if args.redact:
            print("  no workspace was written: --redact is for sharing, a workspace keeps the "
                  "evidence")
        else:
            cli_workspace.write_project(args, topo, folder)
    return code


def _show(args: argparse.Namespace) -> int:
    if args.workspace:
        from .cli_workspace import load_workspace

        topo = load_workspace(args.workspace).final()
        return _show_topology(args, topo)
    if not args.topology and not args.snapshot:
        raise TestbedError("give --topology FILE, --snapshot DIR or --workspace DIR")
    args.layout, args.positions, args.no_validate, args.rules = "automatic", None, True, None
    args.host, args.host_file, args.testbed = [], None, None
    topo, _ = build(args)
    return _show_topology(args, topo)


def _show_topology(args: argparse.Namespace, topo: Any) -> int:
    from .cli import _table

    if args.json:
        print(json.dumps(topo.to_dict(), indent=2, default=str))
        return 0
    _print_summary(topo)
    print()
    _table(("Device", "Role", "Type", "Model", "Mgmt IP", "Discovery", "Category", "Family",
            "Access"),
           [(n.id, n.role, n.device_type, n.model or "-", n.management_ip or "-",
             n.reachability, n.category, n.family or "-", n.access_status)
            for n in sorted(topo.nodes.values(), key=lambda n: n.id)])
    print()
    _table(("A", "Interface", "B", "Interface", "Kind", "Discovery"),
           [(lk.a.device, lk.a.interface or "-", lk.b.device, lk.b.interface or "-", lk.kind,
             lk.status.value) for lk in topo.links])
    return 0


__all__ = ["add_parsers", "build", "dispatch"]

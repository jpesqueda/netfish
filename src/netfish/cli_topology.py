"""``netfish diagram`` and ``netfish topology`` (0.3.2).

Sources (one of):

* ``--snapshot DIR`` (repeatable: several snapshots are combined) - offline;
* ``--topology FILE`` - a topology JSON written before (offline, no rebuild);
* ``-ho/-hf/-t`` - live, read-only collection with the ``topology`` profile
  (saved as ``<CHANGE>/Topology_Checks`` evidence, then built offline).

``--recursive`` expands the collection to discovered neighbors, but only to
addresses inside ``--scope`` CIDRs, up to ``--max-depth`` rounds and
``--max-devices`` devices in total: netfish never connects to every neighbor it
discovers.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
from pathlib import Path
from typing import Any

from .exceptions import NetfishError, TestbedError
from .status import ExitCode

VIEWS = ("physical", "logical", "both")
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
    out.add_argument("--view", choices=VIEWS, default="physical",
                     help="Overview page: physical, logical or both (other pages always "
                          "exist in VSDX/Draw.io; the HTML viewer switches live)")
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
    out.add_argument("--rules", type=Path, metavar="YAML",
                     help="Cross-device assurance rules (docs/cross-device-assurance.md)")
    out.add_argument("--no-validate", action="store_true",
                     help="Do not run the cross-device assurance (links keep their "
                          "operational colour only)")
    out.add_argument("--redact", action="store_true",
                     help="Leave out management IPs, addresses, serials, interface IPs and "
                          "descriptions (for sharing)")
    rec = p.add_argument_group("recursive discovery (live only, opt-in)")
    rec.add_argument("--recursive", action="store_true",
                     help="Also collect discovered neighbors inside --scope")
    rec.add_argument("--scope", action="append", default=[], metavar="CIDR",
                     help="Authorized address range (repeatable; required with --recursive)")
    rec.add_argument("--max-depth", type=int, default=1, metavar="N",
                     help="Expansion rounds (default: 1, max 5)")
    rec.add_argument("--max-devices", type=int, default=50, metavar="N",
                     help="Maximum devices in total (default: 50)")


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
    show.add_argument("--json", action="store_true", help="Print the topology JSON")


# --------------------------------------------------------------------------- #
class _Stop(Exception):
    """Live collection ended without a snapshot to draw (dry run or failure)."""

    def __init__(self, code: int) -> None:
        super().__init__(code)
        self.code = code


def _in_scope(address: str | None, scope: list[Any]) -> bool:
    if not address:
        return False
    try:
        ip = ipaddress.ip_address(address.split("/")[0])
    except ValueError:
        return False
    return any(ip in net for net in scope)


def _live(args: argparse.Namespace) -> list[Path]:
    """Collect (read-only) with the topology profile; returns the snapshot paths."""
    from .assurance.activity import Activity
    from .cli_activity import _collect
    from .snapshot import Snapshot
    from .topology.build import build_topology, inputs_from_snapshot

    if args.recursive:
        if not args.scope:
            raise TestbedError("--recursive needs at least one --scope CIDR (authorized "
                               "range): netfish never connects to every neighbor")
        if args.testbed:
            raise TestbedError("--recursive works with -ho/-hf and -u (the testbed has no "
                               "credentials for discovered devices)")
        if not 1 <= args.max_depth <= 5 or args.max_devices < 1:
            raise TestbedError("--max-depth must be 1..5 and --max-devices >= 1")
    try:
        scope = [ipaddress.ip_network(c, strict=False) for c in args.scope]
    except ValueError as exc:
        raise TestbedError(f"--scope: {exc}") from exc
    if not args.profile and not args.features and not args.commands \
            and not args.command_file:
        args.profile = "topology"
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
    if not args.recursive:
        return paths
    seen_inputs = inputs_from_snapshot(Snapshot.load(paths[0]))
    for depth in range(1, args.max_depth + 1):
        topo = build_topology(seen_inputs)
        known = {i.name for i in seen_inputs}
        budget = args.max_devices - len(known)
        new: list[dict[str, Any]] = []
        for n in sorted(topo.nodes.values(), key=lambda n: n.id):
            if n.in_inventory or n.id in known or n.device_type in (
                    "phone", "access-point", "server", "unknown"):
                continue
            addr = next((a for a in [n.management_ip, *n.addresses] if _in_scope(a, scope)),
                        None)
            if addr:
                new.append({"name": n.id, "address": addr, "platform": None})
        if not new:
            print(f"Recursive discovery: nothing new in scope after round {depth - 1}")
            break
        if budget <= 0:
            print(f"Recursive discovery: --max-devices {args.max_devices} reached; "
                  f"not collected: {', '.join(str(r['name']) for r in new)}")
            break
        if len(new) > budget:
            print(f"Recursive discovery: --max-devices {args.max_devices}: collecting "
                  f"{budget} of {len(new)} new devices")
            new = new[:budget]
        print(f"\nRecursive discovery round {depth}: {', '.join(str(r['name']) for r in new)}")
        args.host, args.host_file, args.devices = [], None, []
        args._reuse_records = new
        args.timestamp, args.overwrite = True, False
        args.cmd = "topology"
        try:
            _collect(args)
        finally:
            args.cmd = command
        path = activity.latest("topology")
        paths.append(path)
        seen_inputs += inputs_from_snapshot(Snapshot.load(path))
    return paths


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
    try:
        overrides = load_overrides(args.roles)
    except ValueError as exc:
        raise TestbedError(str(exc)) from exc
    if args.topology:
        try:
            topo = NetworkTopology.load(args.topology)
        except ValueError as exc:
            raise TestbedError(str(exc)) from exc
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


def _export(args: argparse.Namespace, topo: Any, folder: Path) -> dict[str, Path]:
    from .topology import layout
    from .topology.exporters import DiagramOptions, ExportError, export, parse_formats

    try:
        formats = parse_formats(args.format)
    except ExportError as exc:
        raise TestbedError(str(exc)) from exc
    opts = DiagramOptions(view=args.view, hide_interfaces=args.hide_interfaces,
                          hide_mgmt_ip=args.hide_mgmt_ip,
                          collapse_port_channels=args.collapse_port_channels,
                          group_by=args.group_by, title=args.title or "Network Topology")
    dest = args.dest or folder
    written = export(topo, formats, dest, args.name, opts, redact=args.redact)
    if args.save_positions:
        layout.save_positions(topo, args.save_positions)
        written["positions"] = args.save_positions
    for fmt, path in written.items():
        print(f"  {fmt:8} {path}")
    if "vsdx" in written:
        from .topology.exporters.visio import validate_vsdx

        check = validate_vsdx(written["vsdx"])
        if not check["ok"]:
            raise NetfishError("VSDX structural check failed: " + "; ".join(check["errors"]))
        print("  vsdx structural check: OK (open it in Visio for the visual check)")
    return written


def dispatch(args: argparse.Namespace) -> int:
    if getattr(args, "topology_cmd", None) == "show":
        return _show(args)
    try:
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
    return code


def _show(args: argparse.Namespace) -> int:
    from .cli import _table

    if not args.topology and not args.snapshot:
        raise TestbedError("give --topology FILE or --snapshot DIR")
    args.layout, args.positions, args.no_validate, args.rules = "automatic", None, True, None
    args.host, args.host_file, args.testbed = [], None, None
    topo, _ = build(args)
    if args.json:
        print(json.dumps(topo.to_dict(), indent=2, default=str))
        return 0
    _print_summary(topo)
    print()
    _table(("Device", "Role", "Type", "Model", "Mgmt IP", "Discovery"),
           [(n.id, n.role, n.device_type, n.model or "-", n.management_ip or "-",
             n.reachability) for n in sorted(topo.nodes.values(), key=lambda n: n.id)])
    print()
    _table(("A", "Interface", "B", "Interface", "Kind", "Discovery"),
           [(lk.a.device, lk.a.interface or "-", lk.b.device, lk.b.interface or "-", lk.kind,
             lk.status.value) for lk in topo.links])
    return 0


__all__ = ["add_parsers", "build", "dispatch"]

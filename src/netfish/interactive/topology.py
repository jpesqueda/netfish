"""Topology discovery, offline editing and export."""

from __future__ import annotations

from pathlib import Path

from .common import run_cli, snapshot_path, source_args
from .ui import UI, Back

TITLE = "NETWORK DIAGRAMS & TOPOLOGY"


def create_topology(ui: UI) -> None:
    source = ui.menu("CREATE TOPOLOGY DIAGRAM", [
        ("1", "Discover from Seed IP"), ("2", "Discover from Host File"),
        ("3", "From Existing Snapshots (Offline)")], subtitle="Select source")
    if source == "3":
        paths = ui.ask("Snapshot directories (comma-separated)", required=True)
        argv = [x for p in paths.split(",") if p.strip()
                for x in ("--snapshot", str(snapshot_path(p.strip())))]
        project = ui.ask("Project folder", "Topology_Project")
        run_cli(ui, ["topology", "discover", *argv, "-o", project,
                     "--dest", str(Path(project)), "-F", "html,json"])
        return
    argv = source_args(ui, source)
    username = ui.ask("Username", required=True)
    password = ui.secret()
    project = ui.ask("Project folder", "Topology_Project")
    # Seed-only is intentional: neighbors are discovered without extra SSH access.
    run_cli(ui, ["topology", "discover", *argv, "-u", username, "-o", project,
                 "--seed-only", "--timestamp"], password)


def topology_menu(ui: UI) -> None:
    while True:
        action = ui.menu(TITLE, [("1", "Create Topology Diagram"),
                         ("2", "Open / Edit Existing Topology"), ("3", "Export Diagram")])
        try:
            if action == "1":
                create_topology(ui)
            elif action == "2":
                path = ui.path("Topology JSON, workspace file or project folder")
                flag = "--workspace" if path.is_dir() or path.name.startswith(
                    "topology_workspace") else "--topology"
                run_cli(ui, ["topology", "edit", flag, str(path)])
            else:
                path = ui.path("Project folder or workspace file")
                formats = ui.ask("Formats (vsdx, drawio, xlsx, json, svg, graphml, html)",
                                 "vsdx,drawio,xlsx,html")
                dest = ui.path("Output directory (default: project/Exports)",
                               must_exist=False, required=False)
                argv = ["topology", "export", "--workspace", str(path), "-F", formats]
                if dest:
                    argv += ["--dest", str(dest)]
                run_cli(ui, argv)
        except Back:
            continue

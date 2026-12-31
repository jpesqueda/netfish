"""Offline parser tools; no collector or network access."""

from __future__ import annotations

from .common import run_cli, snapshot_path
from .ui import UI, Back


def parser_menu(ui: UI) -> None:
    while True:
        action = ui.menu("PARSER TOOLS", [
            ("1", "List Parsers"), ("2", "Find Parser"), ("3", "Test Parser"),
            ("4", "Analyze Command Coverage"), ("5", "Re-parse Snapshot")])
        try:
            if action == "5":
                snap = snapshot_path(ui.ask("Snapshot (file or directory)", required=True))
                output = ui.path("New snapshot directory (optional)", must_exist=False,
                                 required=False)
                argv = ["reparse", "--snapshot", str(snap)]
                if output:
                    argv += ["--output", str(output)]
            else:
                platform = ui.ask("Platform", "iosxe")
                if action == "1":
                    argv = ["parser", "list", "--os", platform]
                elif action == "4":
                    path = ui.path("Command file")
                    argv = ["parser", "coverage", "--os", platform, "-cf", str(path)]
                else:
                    command = ui.ask("Command", "show version")
                    argv = ["parser", "find", "--os", platform, "--command", command]
                    if action == "3":
                        path = ui.path("RAW output file")
                        argv = ["parser", "test", "--os", platform, "-c", command,
                                "--raw", str(path)]
            run_cli(ui, argv)
        except Back:
            continue

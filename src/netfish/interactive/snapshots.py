"""Single snapshot workflow: labels, not separate activity menus."""

from __future__ import annotations

from ..assurance.activity import validate_change_id
from ..cli_activity import read_command_file
from .common import run_cli, source_args
from .ui import UI, Back

TITLE = "CREATE SNAPSHOT"


def create_snapshot(ui: UI) -> None:
    workers = 50
    while True:
        choice = ui.menu(TITLE, [("1", "Single Host"), ("2", "Host File")],
                         subtitle="Device source")
        try:
            if _collect_options(ui, workers, choice):
                return
            workers = ui.integer("Workers", workers, 1)
        except Back:
            continue


def _collect_options(ui: UI, workers: int, choice: str) -> bool:
    source = source_args(ui, choice)
    username = ui.ask("Username", required=True)
    password = ui.secret()
    try:
        while True:
            mode = ui.menu(TITLE, [
                ("1", "Custom Commands (only the commands of a file)"),
                ("2", "Default mode (interface and platform models)")],
                subtitle="Collection mode")
            command_file = ui.path("Command file (one show command per line)",
                                   required=mode == "1")
            if command_file is not None and not command_file.is_file():
                raise ValueError("Command file must be a file")
            if command_file is not None and not read_command_file(command_file):
                raise ValueError("Command file is empty")
            backup = ui.confirm("Configuration backup")
            change = ui.ask("Change ID (optional)")
            if change:
                validate_change_id(change)
            output = ui.path("Output directory", ".", must_exist=False)
            raw = ui.ask("Snapshot label [1=PRE, 2=POST, 3=GOLDEN, CUSTOM]", "timestamp")
            label = {"1": "PRE", "2": "POST", "3": "GOLDEN"}.get(raw, raw)
            if label.upper() in ("PRE", "POST", "GOLDEN"):
                label = label.upper()
            if label.upper() == "CUSTOM":
                label = ui.ask("Custom label", required=True)
            validate_change_id(label)
            ui.header(TITLE, "EXECUTION PLAN")
            ui.kv([("Inventory", ("Host " if choice == "1" else "Host file ") + source[1]),
                   ("Platform", "Automatic Detection"),
                   ("Collection mode", "Custom Commands" if mode == "1" else "Default mode"),
                   ("Commands file", command_file or "-"),
                   ("Configuration backup", "Enable" if backup else "Disable"),
                   ("Change ID", change or "-"), ("Output", output),
                   ("Workers", workers), ("Label", label)])
            try:
                action = ui.menu(TITLE, [("1", "Execute"), ("2", "Modify Options")],
                                 subtitle="Confirm & Run")
            except Back:
                continue
            if action == "2":
                return False
            argv = ["snapshot", *source, "-u", username, "-o", str(output),
                    "--label", label, "-w", str(workers)]
            if change:
                argv += ["--change", change]
            argv += ["--no-auto-learn"] if mode == "1" else ["-f", "interface", "platform"]
            if command_file is not None:
                argv += ["-cf", str(command_file)]
            if backup:
                argv.append("-b")
            run_cli(ui, argv, password)
            return True
    finally:
        password = None

"""Four operations, one iterative menu. The CLI remains script-compatible."""

from __future__ import annotations

from ..exceptions import NetfishError
from .comparison import compare_snapshots
from .parsers import parser_menu
from .snapshots import create_snapshot
from .topology import topology_menu
from .ui import UI, Back, Quit

MAIN_MENU = [("1", "Create Snapshot"), ("2", "Compare Snapshots"),
             ("3", "Network Diagrams & Topology"), ("4", "Parser Tools")]
HANDLERS = {"1": create_snapshot, "2": compare_snapshots,
            "3": topology_menu, "4": parser_menu}


def run(ui: UI | None = None) -> int:
    ui = ui or UI()
    try:
        while True:
            try:
                choice = ui.menu("NETFISH - NETWORK ASSURANCE", MAIN_MENU, back=False)
                HANDLERS[choice](ui)
            except Back:
                continue
            except KeyboardInterrupt:
                ui.warn("operation cancelled")
            except (NetfishError, ValueError, OSError) as exc:
                ui.error(str(exc))
    except (Quit, EOFError):
        ui.line()
    return 0

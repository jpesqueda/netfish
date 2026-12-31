"""Terminal input/output for the interactive mode.

Plain ``input()``/``print()`` so it works the same in PowerShell, CMD and Linux
terminals. When `Rich <https://github.com/Textualize/rich>`_ is installed
(``pip install "netfish[interactive]"``) it is used for colours and tables; it is
never required.
"""

from __future__ import annotations

import getpass
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, TextIO

RULE = "=" * 68


class Quit(Exception):
    """The user chose Q."""


class Back(Exception):
    """The user chose B."""


def _rich_console(out: TextIO) -> Any:
    try:
        from rich.console import Console
    except ImportError:
        return None
    return Console(file=out, highlight=False, soft_wrap=True)


class UI:
    def __init__(self, input_fn: Callable[[str], str] = input,
                 secret_fn: Callable[[str], str] = getpass.getpass,
                 out: TextIO | None = None, use_rich: bool = True) -> None:
        self._input = input_fn
        self._secret = secret_fn
        self.out = out or sys.stdout
        self.console = _rich_console(self.out) if use_rich else None

    # ------------------------------------------------------------------ output
    def line(self, text: str = "", style: str | None = None) -> None:
        if self.console is not None and style:
            from rich.text import Text

            self.console.print(Text(text, style=style))
        else:
            print(text, file=self.out)

    def ok(self, text: str) -> None:
        self.line(f" [+] {text}", "green")

    def warn(self, text: str) -> None:
        self.line(f" [!] {text}", "yellow")

    def error(self, text: str) -> None:
        self.line(f" [x] {text}", "red")

    def header(self, title: str, subtitle: str | None = None) -> None:
        self.line()
        self.line(RULE, "cyan")
        self.line(title.center(68).rstrip(), "bold")
        if subtitle:
            self.line(subtitle.center(68).rstrip())
        self.line(RULE, "cyan")
        self.line()

    def kv(self, rows: Sequence[tuple[str, Any]]) -> None:
        for key, value in rows:
            self.line(f" {key:<22}: {value}")

    def table(self, header: Sequence[str], rows: Sequence[Sequence[Any]]) -> None:
        if self.console is not None:
            from rich.table import Table

            t = Table(*header, show_lines=False, header_style="bold", box=None)
            for r in rows:
                t.add_row(*(str(c) for c in r))
            self.console.print(t)
            return
        cells = [[str(c) for c in header], *[[str(c) for c in r] for r in rows]]
        widths = [max(len(r[i]) for r in cells) for i in range(len(header))]
        for i, r in enumerate(cells):
            print("  ".join(c.ljust(w) for c, w in zip(r, widths, strict=True)).rstrip(),
                  file=self.out)
            if i == 0:
                print("  ".join("-" * w for w in widths), file=self.out)

    # ------------------------------------------------------------------- input
    def _read(self, prompt: str) -> str:
        return self._input(prompt).strip()

    def menu(self, title: str, options: Sequence[tuple[str, str]], *, back: bool = True,
             subtitle: str | None = None, q_returns: bool = False) -> str:
        """Show a menu until a valid key is chosen. B raises Back, Q raises Quit.

        ``q_returns``: Q goes back to the previous menu instead of leaving netfish.
        """
        keys = {k.upper() for k, _ in options}
        while True:
            self.header(title, subtitle)
            for key, label in options:
                self.line(f" [{key}] {label}")
            self.line()
            if back and not q_returns:
                self.line(" [B] Back")
            self.line(" [Q] Return" if q_returns else " [Q] Quit")
            self.line()
            choice = self._read(" Select option: ").upper()
            if choice == "Q":
                raise Back if q_returns else Quit
            if choice == "B" and back:
                raise Back
            if choice in keys:
                return choice
            self.warn(f"invalid option {choice!r}")

    def ask(self, label: str, default: str | None = None, *, required: bool = False) -> str:
        """Free text. Enter accepts the default; ``-`` clears an optional value."""
        hint = f" [{default}]" if default else (" [optional]" if not required else "")
        while True:
            value = self._read(f" {label}{hint}: ")
            if value == "-" and not required:
                return ""
            if value:
                return value
            if default:
                return default
            if not required:
                return ""
            self.warn(f"{label} is required")

    def secret(self, label: str = "Password") -> str:
        while True:
            value = self._secret(f" {label}: ")
            if value:
                return value
            self.warn(f"{label} is required")

    def confirm(self, label: str, default: bool = False) -> bool:
        hint = "[Y/n]" if default else "[y/N]"
        while True:
            value = self._read(f" {label} {hint}: ").lower()
            if not value:
                return default
            if value in ("y", "yes", "s", "si", "sí"):
                return True
            if value in ("n", "no"):
                return False
            self.warn("answer y or n")

    def integer(self, label: str, default: int, minimum: int = 0) -> int:
        while True:
            value = self.ask(label, str(default))
            try:
                number = int(value)
            except ValueError:
                number = minimum - 1
            if number >= minimum:
                return number
            self.warn(f"{label} must be an integer >= {minimum}")

    def path(self, label: str, default: str | None = None, *, must_exist: bool = True,
             required: bool = True) -> Path | None:
        while True:
            value = self.ask(label, default, required=required)
            if not value:
                return None
            path = Path(value.strip('"')).expanduser()
            if not must_exist or path.exists():
                return path
            self.warn(f"{path} does not exist")

    def pick(self, label: str, items: Sequence[str], default: int | None = None) -> int:
        """Choose one of ``items`` by number; returns its index."""
        for i, item in enumerate(items, 1):
            self.line(f" [{i}] {item}")
        while True:
            value = self.ask(label, str(default + 1) if default is not None else None,
                             required=True)
            if value.upper() == "B":
                raise Back
            if value.isdigit() and 1 <= int(value) <= len(items):
                return int(value) - 1
            self.warn(f"choose 1-{len(items)}")

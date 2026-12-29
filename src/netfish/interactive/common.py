"""Shared terminal adapters; never store passwords in session state."""
from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from ..status import ExitCode
from .ui import UI

PASSWORD_ENV = "NETFISH_PASSWORD"


@contextmanager
def password_env(password: str | None) -> Iterator[None]:
    previous = os.environ.get(PASSWORD_ENV)
    if password is not None:
        os.environ[PASSWORD_ENV] = password
    try:
        yield
    finally:
        if password is not None:
            if previous is None:
                os.environ.pop(PASSWORD_ENV, None)
            else:
                os.environ[PASSWORD_ENV] = previous


def run_cli(ui: UI, argv: list[str], password: str | None = None) -> int:
    from ..cli import main

    try:
        with password_env(password):
            code = main(argv)
    except SystemExit as exc:
        code = int(exc.code) if isinstance(exc.code, int) else int(ExitCode.INVALID_INPUT)
    (ui.ok if code == 0 else ui.warn)(f"finished with exit code {code}")
    return code


def source_args(ui: UI, choice: str) -> list[str]:
    if choice == "1":
        return ["-ho", ui.ask("Host", required=True)]
    path = ui.path("Host file")
    if path is None or not path.is_file():
        raise ValueError("Host file must be a file")
    return ["-hf", str(path)]


def snapshot_path(value: str | Path) -> Path:
    path = Path(str(value).strip('"')).expanduser()
    if (path / "golden.json").is_file() and (path / "snapshot" / "manifest.json").is_file():
        path = path / "snapshot"
    if path.is_file() and path.name == "manifest.json":
        path = path.parent
    if not (path / "manifest.json").is_file():
        raise ValueError(f"{path}: no manifest.json; not a netfish snapshot")
    return path

"""Tests 'golden' estilo Genie.

Estructura::

    tests/fixtures/<os>/<comando_con_guiones_bajos>/<caso>/
        input.txt       salida CLI cruda
        expected.json   resultado esperado
        command.txt     (opcional) comando exacto, p.ej. con argumentos

Para añadir un caso nuevo basta con crear la carpeta; no hay que tocar código.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from netfish import ParserEngine, TemplateParser

from .conftest import FIXTURES_DIR


def _collect_cases() -> list[pytest.param]:
    cases = []
    for input_file in sorted(FIXTURES_DIR.glob("*/*/*/input.txt")):
        case_dir = input_file.parent
        cmd_dir = case_dir.parent
        os_name = cmd_dir.parent.name
        cmd_file = case_dir / "command.txt"
        command = (
            cmd_file.read_text(encoding="utf-8").strip()
            if cmd_file.exists()
            else cmd_dir.name.replace("_", " ")
        )
        case_id = f"{os_name}/{cmd_dir.name}/{case_dir.name}"
        cases.append(pytest.param(os_name, command, case_dir, id=case_id))
    return cases


@pytest.mark.parametrize(("os_name", "command", "case_dir"), _collect_cases())
def test_golden(engine: ParserEngine, os_name: str, command: str, case_dir: Path) -> None:
    parser_cls, _ = engine.lookup(os_name, command)
    if issubclass(parser_cls, TemplateParser) and importlib.util.find_spec(
        parser_cls.template_engine
    ) is None:
        pytest.skip(f"motor '{parser_cls.template_engine}' no instalado")

    # newline="" preserva CRLF para probar que el parser lo normaliza.
    with (case_dir / "input.txt").open(encoding="utf-8", newline="") as fh:
        raw = fh.read()
    expected = json.loads((case_dir / "expected.json").read_text(encoding="utf-8"))

    result = engine.parse(os_name, command, raw)

    assert result == expected
    # La salida debe ser serializable a JSON tal cual.
    assert json.loads(json.dumps(result)) == expected

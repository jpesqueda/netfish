from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path

from netfish.runner import (
    Result,
    Runner,
    render_text,
    run,
    write_html,
    write_json,
    write_junit,
)

from .conftest import EXAMPLES_DIR

SCRIPT = '''
import logging
from netfish.runner import (CommonSetup, CommonCleanup, Testcase, setup, test, cleanup,
                                  loop, skip_if)

log = logging.getLogger("demo")
ORDER = []

class Setup(CommonSetup):
    @setup
    def prepara(self, umbral=0):
        ORDER.append("setup")
        self.parameters["compartido"] = umbral * 2

class PasaYFalla(Testcase):
    @test
    def pasa(self, compartido):
        ORDER.append("pasa")
        log.info("compartido=%s", compartido)
        assert compartido == 10

    @test
    def falla(self):
        self.failed("motivo de fallo")

    @test
    def error(self):
        raise RuntimeError("boom")

    @test
    @skip_if(lambda umbral: umbral > 1, "umbral alto")
    def saltado(self):
        raise AssertionError("no debería correr")

@loop(dev=["R1", "R2"])
class Iterado(Testcase):
    @test
    def por_dispositivo(self, dev, steps):
        with steps.start("paso ok"):
            pass
        with steps.start("paso malo", continue_=True) as s:
            if dev == "R2":
                s.failed("R2 mal")
        ORDER.append(dev)

class SetupRoto(Testcase):
    @setup
    def roto(self):
        assert False, "setup roto"

    @test
    def nunca(self):
        ORDER.append("nunca")

    @cleanup
    def limpia(self):
        ORDER.append("limpia")

class Fin(CommonCleanup):
    @cleanup
    def fin(self):
        ORDER.append("fin")
'''


def _script(tmp_path: Path, body: str = SCRIPT) -> Path:
    p = tmp_path / "demo_script.py"
    p.write_text(body, encoding="utf-8")
    return p


def _find(root, name):  # type: ignore[no-untyped-def]
    return next(s for s in root.walk() if s.name == name)


def test_runner_results(tmp_path: Path) -> None:
    root = Runner(parameters={"umbral": 5}).run(_script(tmp_path))
    assert root.result is Result.ERRORED
    assert _find(root, "Setup").result is Result.PASSED
    assert _find(root, "pasa").result is Result.PASSED
    assert any("compartido=10" in line for line in _find(root, "pasa").logs)
    falla = _find(root, "falla")
    assert falla.result is Result.FAILED and falla.reason == "motivo de fallo"
    assert _find(root, "error").result is Result.ERRORED
    assert _find(root, "saltado").result is Result.SKIPPED
    assert _find(root, "Iterado[dev=R1]").result is Result.PASSED
    r2 = _find(root, "Iterado[dev=R2]")
    assert r2.result is Result.FAILED and "R2 mal" in r2.reason
    assert _find(root, "nunca").result is Result.BLOCKED
    assert _find(root, "limpia").result is Result.PASSED  # cleanup corre igual
    assert _find(root, "Fin").result is Result.PASSED
    s = root.summary()
    assert (s["total"], s["passed"], s["failed"], s["errored"]) == (6, 3, 2, 1)


def test_common_setup_failure_blocks_testcases(tmp_path: Path) -> None:
    body = SCRIPT.replace('ORDER.append("setup")', 'self.failed("sin acceso")')
    root = run(_script(tmp_path, body))
    assert _find(root, "PasaYFalla").result is Result.BLOCKED
    assert "sin acceso" in _find(root, "PasaYFalla").reason
    assert _find(root, "Fin").result is Result.PASSED


def test_include_exclude(tmp_path: Path) -> None:
    root = Runner(parameters={"umbral": 5}, include=["Iterado*"], exclude=["*R2*"]).run(
        _script(tmp_path))
    names = [c.name for c in root.children]
    assert names == ["Setup", "Iterado[dev=R1]", "Fin"]
    assert root.result is Result.PASSED


def test_reports(tmp_path: Path) -> None:
    root = Runner(parameters={"umbral": 5}).run(_script(tmp_path))
    text = render_text(root)
    assert "Resumen: total=6" in text and "ERRORED" in text
    data = json.loads(write_json(root, tmp_path / "r.json").read_text(encoding="utf-8"))
    assert data["result"] == "errored" and data["summary"]["failed"] == 2
    suite = ET.parse(write_junit(root, tmp_path / "r.xml")).getroot()
    assert suite.tag == "testsuite"
    assert int(suite.get("failures")) >= 2 and int(suite.get("errors")) >= 2
    html = write_html(root, tmp_path / "r.html").read_text(encoding="utf-8")
    assert "<!DOCTYPE html>" in html and "motivo de fallo" in html


def test_example_script_against_mock_lab(lab_testbed) -> None:  # type: ignore[no-untyped-def]
    root = run(EXAMPLES_DIR / "test_interfaces.py", testbed=lab_testbed)
    # El laboratorio de ejemplo tiene GigabitEthernet3 up/down a propósito.
    assert _find(root, "GigabitEthernet3").result is Result.FAILED
    assert _find(root, "GigabitEthernet2").result is Result.SKIPPED
    assert _find(root, "version_minima").result is Result.PASSED
    assert root.result is Result.FAILED

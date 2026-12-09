"""Runner de pruebas tipo aetest, nativo en Windows.

Ver :mod:`netfish.runner.script` para escribir scripts y
``netfish run`` para ejecutarlos desde la consola.
"""

from .engine import Runner, load_script, run
from .reporters import print_report, render_text, write_html, write_json, write_junit
from .results import Result, SectionResult
from .script import (
    CommonCleanup,
    CommonSetup,
    Step,
    Steps,
    Testcase,
    cleanup,
    loop,
    setup,
    skip_if,
    test,
)

__all__ = [
    "CommonCleanup",
    "CommonSetup",
    "Result",
    "Runner",
    "SectionResult",
    "Step",
    "Steps",
    "Testcase",
    "cleanup",
    "load_script",
    "loop",
    "print_report",
    "render_text",
    "run",
    "setup",
    "skip_if",
    "test",
    "write_html",
    "write_json",
    "write_junit",
]

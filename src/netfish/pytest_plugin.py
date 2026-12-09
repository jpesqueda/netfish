"""Plugin de pytest (se registra solo al instalar netfish).

::

    pytest --testbed testbed.yaml --junitxml=reporte.xml

Fixtures:

* ``testbed``: el testbed cargado (sesión). Salta los tests si no se pasó ``--testbed``.
* ``connect``: fábrica ``connect("R1")`` -> Device conectado; se desconecta al final.
* ``nf_device``: parametrizable con ``@pytest.mark.nf_devices("R1", "R2")``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("netfish")
    group.addoption("--testbed", action="store", default=None, help="Testbed YAML de netfish")
    group.addoption(
        "--testbed-allow-plaintext", action="store_true", default=False,
        help="Permite contraseñas en texto plano en el testbed (sólo laboratorio)",
    )


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", "nf_devices(*names): ejecuta el test una vez por dispositivo del testbed"
    )


def pytest_generate_tests(metafunc: pytest.Metafunc) -> None:
    marker = metafunc.definition.get_closest_marker("nf_devices")
    if marker and "nf_device" in metafunc.fixturenames:
        metafunc.parametrize("nf_device", list(marker.args), indirect=True, ids=list(marker.args))


@pytest.fixture(scope="session")
def testbed(pytestconfig: pytest.Config) -> Any:
    path = pytestconfig.getoption("--testbed")
    if not path:
        pytest.skip("no se indicó --testbed")
    from .testbed import load

    tb = load(path, allow_plaintext=pytestconfig.getoption("--testbed-allow-plaintext"))
    yield tb
    tb.disconnect()


@pytest.fixture
def connect(testbed: Any) -> Iterator[Callable[..., Any]]:
    opened: list[Any] = []

    def _connect(name: str, **kwargs: Any) -> Any:
        dev = testbed[name]
        if not dev.connected:
            dev.connect(**kwargs)
            opened.append(dev)
        return dev

    yield _connect
    for dev in opened:
        dev.disconnect()


@pytest.fixture
def nf_device(request: pytest.FixtureRequest, connect: Callable[..., Any]) -> Any:
    return connect(request.param)

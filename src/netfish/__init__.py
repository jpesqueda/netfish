"""netfish: framework de automatización de red tipo pyATS/Genie, nativo en Windows.

* Parsers CLI -> JSON tipado (:func:`parse`, :class:`ParserEngine`).
* Testbed YAML con credenciales seguras (:func:`load_testbed`).
* Dispositivos: connect / execute / configure / parse / learn (:class:`Device`).
* Snapshots y diff (:mod:`netfish.snapshot`, :func:`diff`).
* Runner de pruebas con reportes (:mod:`netfish.runner`) y plugin de pytest.
* Adaptador opcional para parsers de Genie (:mod:`netfish.genie_compat`).
"""

from .base import BaseParser, TemplateParser
from .device import Device
from .diff import DiffResult, diff
from .engine import ParserEngine, get_engine, parse
from .exceptions import (
    CredentialError,
    DeviceConnectionError,
    EmptyOutputError,
    FeatureNotSupportedError,
    NetfishError,
    NotConnectedError,
    ParserNotFoundError,
    SchemaValidationError,
    TemplateEngineNotInstalledError,
    TestbedError,
)
from .snapshot import Snapshot, compare, take_snapshot
from .testbed import Testbed
from .testbed import load as load_testbed

__version__ = "0.2.0"

__all__ = [
    "BaseParser",
    "CredentialError",
    "Device",
    "DeviceConnectionError",
    "DiffResult",
    "EmptyOutputError",
    "FeatureNotSupportedError",
    "NotConnectedError",
    "ParserEngine",
    "ParserNotFoundError",
    "SchemaValidationError",
    "Snapshot",
    "TemplateEngineNotInstalledError",
    "TemplateParser",
    "Testbed",
    "TestbedError",
    "NetfishError",
    "__version__",
    "compare",
    "diff",
    "get_engine",
    "load_testbed",
    "parse",
    "take_snapshot",
]

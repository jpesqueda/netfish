"""Device: conectar, ejecutar, configurar, parsear y aprender (learn) features."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from .connectors.base import Backend, get_backend
from .engine import ParserEngine, get_engine
from .exceptions import DeviceConnectionError, NotConnectedError, ParserNotFoundError
from .testbed import Connection, DeviceSpec

if TYPE_CHECKING:
    from .ops.base import Feature
    from .testbed import Testbed

log = logging.getLogger(__name__)


class Device:
    """Un equipo del testbed.

    ::

        dev = tb.devices["R1"]
        dev.connect()
        out = dev.execute("show clock")
        data = dev.parse("show ip interface brief")
        intf = dev.learn("interface")
        dev.configure(["interface Lo99", "description creado por script"])
        dev.disconnect()
    """

    def __init__(self, name: str, spec: DeviceSpec, testbed: Testbed | None = None) -> None:
        self.name = name
        self.spec = spec
        self.testbed = testbed
        self.os = spec.os.lower()
        self.type = spec.type
        self.platform = spec.platform
        self.alias = spec.alias
        self.custom = spec.custom
        self.connections = spec.connections
        self.backend: Backend | None = None
        self.via: str | None = None
        self.engine: ParserEngine | None = None  # None -> motor global
        #: default keyword arguments for every ``execute()`` (e.g. a command timeout)
        self.command_kwargs: dict[str, Any] = {}

    def __repr__(self) -> str:
        state = "connected" if self.connected else "disconnected"
        return f"<Device {self.name} os={self.os} {state}>"

    # ------------------------------------------------------------------ #
    # Conexión
    # ------------------------------------------------------------------ #
    def _pick_connection(self, via: str | None) -> tuple[str, Connection]:
        if not self.connections:
            raise DeviceConnectionError(f"{self.name}: no tiene 'connections' en el testbed")
        if via:
            if via not in self.connections:
                raise DeviceConnectionError(
                    f"{self.name}: conexión {via!r} no existe ({', '.join(self.connections)})"
                )
            return via, self.connections[via]
        for preferred in ("cli", "default", "ssh"):
            if preferred in self.connections:
                return preferred, self.connections[preferred]
        first = next(iter(self.connections))
        return first, self.connections[first]

    def _credentials(self, name: str) -> dict[str, Any]:
        cred = self.spec.credentials.get(name)
        if cred is None and self.testbed is not None:
            cred = self.testbed.credentials.get(name)
        return cred.resolved() if cred is not None else {}

    def connect(
        self,
        via: str | None = None,
        *,
        backend: str | None = None,
        credential: str = "default",
        **settings: Any,
    ) -> Device:
        """Abre la sesión. ``backend`` sobreescribe al definido en el testbed."""
        if self.connected:
            return self
        via, conn = self._pick_connection(via)
        name = backend or conn.backend or ("mock" if conn.protocol == "mock" else None)
        if name is None and self.testbed is not None:
            name = self.testbed.custom.get("default_backend")
        name = name or "netmiko"
        merged = {**conn.settings, **settings}
        if self.testbed is not None and self.testbed.source is not None:
            merged.setdefault("_base_dir", str(self.testbed.source.parent))
        if name in ("netmiko", "scrapli"):
            merged.pop("_base_dir", None)
            extras = conn.model_extra or {}
            # Claves comunes de Genie dentro de la conexión (timeout, etc.).
            for key in ("timeout", "conn_timeout", "transport"):
                if key in extras:
                    merged.setdefault(key, extras[key])
        factory = get_backend(name)
        self.backend = factory(
            os=self.os,
            host=conn.address,
            port=conn.port,
            credentials=self._credentials(credential) if name != "mock" else {},
            settings=merged,
        )
        log.info("%s: conectando vía %s (%s) a %s", self.name, via, name, conn.address)
        self.backend.connect()
        self.via = via
        return self

    def disconnect(self) -> None:
        if self.backend is not None:
            self.backend.disconnect()
            log.info("%s: desconectado", self.name)

    @property
    def connected(self) -> bool:
        return self.backend is not None and self.backend.connected

    is_connected = connected

    def __enter__(self) -> Device:
        return self.connect()

    def __exit__(self, *exc: object) -> None:
        self.disconnect()

    def _require(self) -> Backend:
        if self.backend is None or not self.backend.connected:
            raise NotConnectedError(f"{self.name}: no conectado; llama a connect()")
        return self.backend

    # ------------------------------------------------------------------ #
    # Comandos
    # ------------------------------------------------------------------ #
    def execute(self, command: str | Sequence[str], **kwargs: Any) -> Any:
        """Ejecuta uno o varios comandos. Lista -> ``{comando: salida}``."""
        backend = self._require()
        kwargs = {**self.command_kwargs, **kwargs}
        if isinstance(command, str):
            return backend.send_command(command, **kwargs)
        return {c: backend.send_command(c, **kwargs) for c in command}

    def configure(self, config: str | Sequence[str], **kwargs: Any) -> str:
        """Aplica configuración (texto multilínea o lista de líneas)."""
        if isinstance(config, str):
            import textwrap

            lines = textwrap.dedent(config).splitlines()  # conserva la sangría relativa
        else:
            lines = list(config)
        lines = [ln for ln in (x.rstrip() for x in lines) if ln.strip()]
        return self._require().send_config(lines, **kwargs)

    # ------------------------------------------------------------------ #
    # Parseo
    # ------------------------------------------------------------------ #
    def parse(
        self,
        command: str,
        output: str | None = None,
        *,
        fallback: str | None = "auto",
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Ejecuta (si no se da ``output``) y parsea ``command``.

        ``fallback="auto"`` usa los parsers de ``genie.libs.parser`` (si están
        instalados) cuando no hay parser nativo. ``fallback=None`` lo desactiva.
        """
        engine = self.engine or get_engine()
        try:
            parser_cls, _ = engine.lookup(self.os, command)
        except ParserNotFoundError:
            if fallback in ("auto", "genie"):
                from .genie_compat import genie_available, genie_parse

                if genie_available():
                    raw = output if output is not None else self.execute(command)
                    return genie_parse(self.os, command, raw, **kwargs)
                if fallback == "genie":
                    raise
            raise
        raw = output if output is not None else self.execute(command)
        return engine.parse(self.os, command, raw, device=self, **kwargs)

    # ------------------------------------------------------------------ #
    # Learn
    # ------------------------------------------------------------------ #
    def learn(self, feature: str, **kwargs: Any) -> Feature:
        """Aprende un feature (``interface``, ``platform``, ...) en un objeto estructurado."""
        from .ops import learn

        return learn(self, feature, **kwargs)

"""Device: conectar, ejecutar, configurar, parsear y aprender (learn) features."""

from __future__ import annotations

import logging
import time
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from .connectors.base import Backend, get_backend
from .engine import ParserEngine, get_engine
from .exceptions import (
    DeviceConnectionError,
    NotConnectedError,
    ParserNotFoundError,
    StateTransitionError,
)
from .testbed import Connection, DeviceSpec

if TYPE_CHECKING:
    from .ops.base import Feature
    from .session import Dialog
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

    Con backends con estados (``native``, ``netmiko`` o ``mock`` con
    ``simulate``) también hay ``enable()``, ``state``, ``execute(..., reply=...)``,
    ``reload()`` y, en conexiones HA, ``switchover()``.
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
        #: 0.3.0 discovery data, when the platform was discovered / looked up
        self.discovery: dict[str, Any] | None = None
        self.identity: dict[str, Any] | None = None
        #: capability -> state dict (see netfish.capabilities), when known
        self.capabilities: dict[str, Any] = {}
        #: (CaptureStatus, message) when discovery failed: the device is not contacted
        self.discovery_error: tuple[Any, str] | None = None
        #: 0.3.1: RAW/parse cache of the current collection cycle (see
        #: :class:`netfish.collection.context.CollectionContext`); None outside a cycle
        self.collection: Any = None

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
        retries: int | None = None,
        retry_wait: float | None = None,
        **settings: Any,
    ) -> Device:
        """Abre la sesión. ``backend`` sobreescribe al definido en el testbed.

        ``retries``/``retry_wait`` (o ``connect_retries``/``connect_retry_wait``
        en los settings del testbed) reintentan la conexión si falla.
        """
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
        extras = conn.model_extra or {}
        if name in ("netmiko", "scrapli", "native"):
            merged.pop("_base_dir", None)
            # Claves comunes de Genie dentro de la conexión (timeout, etc.).
            for key in ("timeout", "conn_timeout", "transport"):
                if key in extras:
                    merged.setdefault(key, extras[key])
        attempts = 1 + int(retries if retries is not None else merged.pop("connect_retries", 0))
        wait = float(retry_wait if retry_wait is not None else merged.pop("connect_retry_wait", 5))
        merged.pop("connect_retries", None)
        merged.pop("connect_retry_wait", None)
        common = {
            "os": self.os,
            "host": conn.address,
            "port": conn.port,
            "credentials": self._credentials(credential) if name != "mock" else {},
            "settings": merged,
            "device_name": self.name,
            "protocol": conn.protocol,
        }
        peers = {k: v for k, v in extras.items() if k in ("a", "b") and isinstance(v, dict)}
        if peers:
            from .connectors.native_backend import HABackend

            self.backend = HABackend(peers=peers, backend=name, **common)
        else:
            self.backend = get_backend(name)(**common)
        log.info("%s: conectando vía %s (%s) a %s", self.name, via, name, conn.address)
        for attempt in range(1, attempts + 1):
            try:
                self.backend.connect()
                break
            except DeviceConnectionError as exc:
                if attempt >= attempts:
                    raise
                log.warning("%s: intento %d/%d falló (%s); reintento en %ss",
                            self.name, attempt, attempts, exc, wait)
                time.sleep(wait)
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

    def reconnect(self, via: str | None = None, **kwargs: Any) -> Device:
        """Cierra y vuelve a abrir la conexión (misma vía por defecto)."""
        via = via or self.via
        self.disconnect()
        self.backend = None
        return self.connect(via, **kwargs)

    # ------------------------------------------------------------------ #
    # Sesión con estados (estilo Unicon)
    # ------------------------------------------------------------------ #
    @property
    def session(self) -> Any:
        """La :class:`~netfish.session.CliSession` (o ``HASession``) del backend."""
        backend = self._require()
        sess = backend.cli_session()
        if sess is None:
            raise StateTransitionError(
                f"{self.name}: el backend {backend.name!r} no maneja estados; usa "
                "backend 'native', 'netmiko' o 'mock' con 'simulate'"
            )
        return sess

    @property
    def state(self) -> str | None:
        """Estado actual de la CLI (``disable``, ``enable``, ``config``...) o ``None``."""
        if self.backend is None or not self.backend.connected:
            return None
        sess = self.backend.cli_session()
        return None if sess is None else sess.state

    def enable(self) -> None:
        """Pasa a modo privilegiado (usa ``enable_password`` si el equipo la pide)."""
        self.session.enable()

    def disable(self) -> None:
        self.session.disable()

    def goto(self, state: str) -> None:
        """Lleva la CLI a cualquier estado de la plataforma (``config``, ``shell``...)."""
        self.session.goto(state)

    def reload(
        self,
        command: str | None = None,
        *,
        reply: Dialog | dict[str, str] | None = None,
        timeout: float | None = None,
        reconnect: bool = True,
        save_config: bool | None = None,
        **kwargs: Any,
    ) -> str:
        """Reinicia el equipo, responde sus preguntas y espera a que vuelva.

        Por consola espera el arranque en la misma sesión; por SSH reconecta
        en cuanto el equipo vuelve a aceptar conexiones. ``save_config``
        responde a "Save? [yes/no]". Devuelve la salida capturada.
        """
        return str(self.session.reload(command, reply=reply, timeout=timeout,
                                       reconnect=reconnect, save_config=save_config, **kwargs))

    def switchover(self, **kwargs: Any) -> dict[str, str]:
        """Switchover entre RPs (sólo conexiones HA con ``a``/``b``). Devuelve los roles."""
        sess = self.session
        if not hasattr(sess, "switchover"):
            raise StateTransitionError(f"{self.name}: la conexión {self.via!r} no es HA")
        return dict(sess.switchover(**kwargs))

    @property
    def roles(self) -> dict[str, str]:
        """Roles HA por RP, p.ej. ``{"a": "active", "b": "standby"}`` (vacío si no es HA)."""
        sess = self.backend.cli_session() if self.backend is not None else None
        return dict(getattr(sess, "roles", {}) or {})

    # ------------------------------------------------------------------ #
    # Comandos
    # ------------------------------------------------------------------ #
    def execute(
        self,
        command: str | Sequence[str],
        *,
        reply: Dialog | dict[str, str] | None = None,
        **kwargs: Any,
    ) -> Any:
        """Ejecuta uno o varios comandos. Lista -> ``{comando: salida}``.

        ``reply`` responde preguntas del equipo (``{"\\[confirm\\]": "y"}`` o un
        :class:`~netfish.session.Dialog`); requiere un backend con estados.
        Con backends con estados también se aceptan ``timeout``, ``state`` y
        ``error_patterns``.
        """
        backend = self._require()
        kwargs = {**self.command_kwargs, **kwargs}
        ctx = self.collection
        if ctx is not None and reply is None:
            def cached(c: str) -> str:
                kw = dict(kwargs)
                tkw = getattr(backend, "timeout_kwarg", None)
                applied = None
                if tkw:
                    current = kw.get(tkw)
                    applied = ctx.timeout_for(c, float(current) if current else None)
                    if applied:
                        kw[tkw] = applied
                return str(ctx.execute(lambda cmd, **k: str(backend.send_command(cmd, **k)),
                                       c, applied_timeout=applied, **kw))

            if isinstance(command, str):
                return cached(command)
            return {c: cached(c) for c in command}
        if reply is not None:
            sess = self.session

            def run(c: str) -> str:
                return str(sess.execute(c, reply=reply, **kwargs))
        else:

            def run(c: str) -> str:
                return str(backend.send_command(c, **kwargs))

        if isinstance(command, str):
            return run(command)
        return {c: run(c) for c in command}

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

"""Testbed YAML (formato inspirado en Genie/pyATS) y resolución segura de credenciales.

Ejemplo mínimo::

    testbed:
      name: lab
      credentials:
        default:
          username: "%ENV{NET_USER}"
          password: "%KEYRING{winnet:lab}"
    devices:
      R1:
        os: iosxe
        type: router
        connections:
          cli:
            protocol: ssh
            ip: 10.0.0.1

Marcadores soportados en cualquier valor de texto:

* ``%ENV{VAR}``            -> variable de entorno (error si no existe).
* ``%ENV{VAR:defecto}``    -> variable de entorno con valor por defecto.
* ``%KEYRING{servicio:usuario}`` -> Administrador de credenciales de Windows
  (o el backend de ``keyring`` del sistema). Requiere ``pip install keyring``.
* ``%ASK{}``               -> se pide por consola con ``getpass`` (sin eco).

Las contraseñas en texto plano se rechazan por defecto
(``allow_plaintext=False``); se pueden permitir sólo para laboratorios.
"""

from __future__ import annotations

import getpass
import logging
import os
import re
from collections.abc import Callable, Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from .exceptions import CredentialError, TestbedError

if TYPE_CHECKING:
    from .device import Device

log = logging.getLogger(__name__)

_MARKER = re.compile(r"%(ENV|KEYRING|ASK)\{([^}]*)\}")
_SECRET_KEYS = {"password", "secret", "enable_password", "enable", "passphrase", "token"}


# --------------------------------------------------------------------------- #
# Resolución de marcadores
# --------------------------------------------------------------------------- #
def _keyring_get(service: str, username: str) -> str:
    try:
        import keyring
    except ImportError as exc:
        raise CredentialError(
            "Se usó %KEYRING{...} pero 'keyring' no está instalado: "
            'pip install "netfish[keyring]"'
        ) from exc
    value = keyring.get_password(service, username)
    if value is None:
        raise CredentialError(
            f"No hay secreto en keyring para servicio={service!r} usuario={username!r}. "
            f"Créalo con: keyring set {service} {username}"
        )
    return str(value)


def resolve_value(value: str, *, where: str = "", asker: Callable[[str], str] | None = None) -> str:
    """Sustituye los marcadores %ENV/%KEYRING/%ASK dentro de ``value``."""

    def repl(m: re.Match[str]) -> str:
        kind, arg = m.group(1), m.group(2)
        if kind == "ENV":
            name, sep, default = arg.partition(":")
            env = os.environ.get(name)
            if env is not None:
                return env
            if sep:
                return default
            raise CredentialError(f"{where}: la variable de entorno {name!r} no está definida")
        if kind == "KEYRING":
            service, sep, user = arg.partition(":")
            if not sep:
                service, sep, user = arg.partition("/")
            if not sep or not service or not user:
                raise CredentialError(f"{where}: usa %KEYRING{{servicio:usuario}}, no {arg!r}")
            return _keyring_get(service, user)
        prompt = arg or f"{where}: "
        return (asker or getpass.getpass)(prompt)

    return _MARKER.sub(repl, value)


def _resolve_tree(obj: Any, *, path: str, allow_plaintext: bool) -> Any:
    if isinstance(obj, Mapping):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            sub = f"{path}.{k}" if path else str(k)
            if (
                str(k).lower() in _SECRET_KEYS
                and isinstance(v, str)
                and v
                and not _MARKER.search(v)
            ):
                msg = (
                    f"{sub}: contraseña en texto plano. Usa %ENV{{VAR}}, "
                    "%KEYRING{servicio:usuario} o %ASK{}"
                )
                if not allow_plaintext:
                    raise CredentialError(msg)
                log.warning(msg)
            out[str(k)] = _resolve_tree(v, path=sub, allow_plaintext=allow_plaintext)
        return out
    if isinstance(obj, list):
        return [
            _resolve_tree(v, path=f"{path}[{i}]", allow_plaintext=allow_plaintext)
            for i, v in enumerate(obj)
        ]
    if isinstance(obj, str) and _MARKER.search(obj):
        if ".credentials." in f".{path}.":
            # Credenciales: se resuelven al conectar (perezoso).
            return _LazySecret(obj, path)
        return resolve_value(obj, where=path)
    return obj


class _LazySecret(str):
    """Marcador sin resolver: se resuelve al usarse (al conectar), no al cargar el YAML.

    Así ``%ASK{}`` o ``%KEYRING{}`` sólo se piden para los equipos a los que
    realmente nos conectamos.
    """

    __slots__ = ("where",)
    where: str

    def __new__(cls, raw: str, where: str) -> _LazySecret:
        obj = super().__new__(cls, raw)
        obj.where = where
        return obj

    def resolve(self) -> str:
        return resolve_value(str(self), where=self.where)


def reveal(value: Any) -> Any:
    """Devuelve el valor real de un secreto (marcador, SecretStr o texto)."""
    if isinstance(value, _LazySecret):
        return value.resolve()
    if isinstance(value, SecretStr):
        return value.get_secret_value()
    return value


# --------------------------------------------------------------------------- #
# Modelos
# --------------------------------------------------------------------------- #
class Credential(BaseModel):
    model_config = ConfigDict(extra="allow", arbitrary_types_allowed=True)

    username: Any = None
    password: Any = None
    enable_password: Any = None

    def resolved(self) -> dict[str, Any]:
        data = {k: reveal(v) for k, v in self.model_dump().items() if v is not None}
        return data

    def __repr__(self) -> str:  # nunca mostrar secretos en logs
        user = self.username if not isinstance(self.username, _LazySecret) else "<lazy>"
        return f"Credential(username={user!r}, password='***')"

    __str__ = __repr__


class Connection(BaseModel):
    model_config = ConfigDict(extra="allow")

    protocol: str = "ssh"
    ip: str | None = None
    host: str | None = None
    port: int | None = None
    #: backend: netmiko | scrapli | mock (por defecto según protocolo)
    backend: str | None = None
    #: argumentos extra para el backend (timeout, transport, device_type, ...)
    settings: dict[str, Any] = Field(default_factory=dict)

    @property
    def address(self) -> str | None:
        return self.ip or self.host


class DeviceSpec(BaseModel):
    model_config = ConfigDict(extra="allow")

    os: str
    type: str | None = None
    platform: str | None = None
    alias: str | None = None
    credentials: dict[str, Credential] = Field(default_factory=dict)
    connections: dict[str, Connection] = Field(default_factory=dict)
    custom: dict[str, Any] = Field(default_factory=dict)


class TestbedInfo(BaseModel):
    model_config = ConfigDict(extra="allow")

    name: str = "testbed"
    credentials: dict[str, Credential] = Field(default_factory=dict)
    custom: dict[str, Any] = Field(default_factory=dict)


class TestbedSpec(BaseModel):
    model_config = ConfigDict(extra="allow")

    testbed: TestbedInfo = Field(default_factory=TestbedInfo)
    devices: dict[str, DeviceSpec] = Field(default_factory=dict)
    topology: dict[str, Any] = Field(default_factory=dict)


# --------------------------------------------------------------------------- #
# Testbed
# --------------------------------------------------------------------------- #
class Testbed:
    """Colección de dispositivos cargada desde YAML."""

    __test__ = False  # que pytest no intente recolectarla

    def __init__(self, spec: TestbedSpec, source: Path | None = None) -> None:
        from .device import Device

        self.spec = spec
        self.source = source
        self.name = spec.testbed.name
        self.credentials = spec.testbed.credentials
        self.custom = spec.testbed.custom
        self.topology = spec.topology
        self.devices: dict[str, Device] = {
            name: Device(name, dspec, testbed=self) for name, dspec in spec.devices.items()
        }
        for dev in list(self.devices.values()):
            if dev.alias and dev.alias not in self.devices:
                self.devices[dev.alias] = dev

    # -- acceso ----------------------------------------------------------- #
    def __getitem__(self, name: str) -> Device:
        try:
            return self.devices[name]
        except KeyError as exc:
            raise TestbedError(
                f"El dispositivo {name!r} no existe en el testbed. "
                f"Disponibles: {', '.join(sorted(self.devices))}"
            ) from exc

    def __iter__(self) -> Iterator[Device]:
        seen: set[int] = set()
        for dev in self.devices.values():
            if id(dev) not in seen:
                seen.add(id(dev))
                yield dev

    def __len__(self) -> int:
        return len(list(iter(self)))

    def __repr__(self) -> str:
        return f"<Testbed {self.name!r} devices={[d.name for d in self]}>"

    def filter(self, **attrs: Any) -> list[Device]:
        """``tb.filter(os="iosxe", type="router")``."""
        return [d for d in self if all(getattr(d, k, None) == v for k, v in attrs.items())]

    # -- operaciones en paralelo (hilos: funcionan igual en Windows) ------- #
    def parallel(
        self,
        func: Callable[[Device], Any],
        devices: list[Device] | None = None,
        max_workers: int = 8,
    ) -> dict[str, Any]:
        """Ejecuta ``func(device)`` en paralelo y devuelve ``{nombre: resultado|excepción}``."""
        targets = devices if devices is not None else list(self)
        results: dict[str, Any] = {}
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = {pool.submit(func, d): d.name for d in targets}
            for fut, name in futures.items():
                try:
                    results[name] = fut.result()
                except Exception as exc:
                    results[name] = exc
        return results

    def connect(self, *devices: Device | str, **kwargs: Any) -> dict[str, Any]:
        targets = [self[d] if isinstance(d, str) else d for d in devices] or list(self)
        return self.parallel(lambda d: d.connect(**kwargs), targets)

    def disconnect(self) -> None:
        for dev in self:
            dev.disconnect()


def load(
    source: str | Path | Mapping[str, Any],
    *,
    allow_plaintext: bool = False,
) -> Testbed:
    """Carga un testbed desde ruta YAML, texto YAML o ``dict``.

    Las credenciales se resuelven de forma perezosa al conectar.
    """
    path: Path | None = None
    if isinstance(source, Mapping):
        raw: Any = dict(source)
    else:
        text = str(source)
        candidate = Path(text)
        if "\n" not in text and candidate.suffix.lower() in {".yaml", ".yml"}:
            if not candidate.exists():
                raise TestbedError(f"No existe el archivo de testbed: {candidate}")
            path = candidate
            # utf-8-sig: tolera el BOM que añade el Bloc de notas de Windows.
            text = candidate.read_text(encoding="utf-8-sig")
        try:
            raw = yaml.safe_load(text)
        except yaml.YAMLError as exc:
            raise TestbedError(f"YAML inválido: {exc}") from exc
    if not isinstance(raw, Mapping):
        raise TestbedError("El testbed debe ser un mapeo YAML con 'devices'")

    resolved = _resolve_tree(raw, path="", allow_plaintext=allow_plaintext)
    try:
        spec = TestbedSpec.model_validate(resolved)
    except Exception as exc:
        raise TestbedError(f"Testbed inválido: {exc}") from exc
    return Testbed(spec, source=path)

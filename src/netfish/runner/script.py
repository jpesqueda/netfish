"""API para escribir scripts de prueba (diseño propio, inspirado en aetest).

::

    from netfish.runner import (CommonCleanup, CommonSetup, Testcase, cleanup, loop,
                                      setup, test)

    class Preparacion(CommonSetup):
        @setup
        def conectar(self, testbed):
            testbed.connect()

    @loop(device=["R1", "R2"])
    class InterfacesArriba(Testcase):
        @test
        def sin_interfaces_caidas(self, testbed, device, steps):
            intf = testbed[device].learn("interface")
            for name, i in intf.info.items():
                with steps.start(name, continue_=True) as step:
                    if i["enabled"] and i["oper_status"] != "up":
                        step.failed(f"{name} está caída")

    class Limpieza(CommonCleanup):
        @cleanup
        def desconectar(self, testbed):
            testbed.disconnect()

Dentro de una sección: ``self.passed()``, ``self.failed(motivo)``,
``self.skipped(motivo)``, ``self.errored(motivo)``, o simplemente ``assert``.
Los argumentos de los métodos se inyectan por nombre desde los parámetros
del script (``testbed``, ``--param clave=valor``, valores del ``@loop``,
``self.parameters[...]`` asignados en el setup) y ``steps``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any, TypeVar

from .results import Result, SectionResult, rollup

F = TypeVar("F", bound=Callable[..., Any])


# --------------------------------------------------------------------------- #
# Señales de resultado (excepciones de control de flujo)
# --------------------------------------------------------------------------- #
class ResultSignal(Exception):  # noqa: N818
    def __init__(self, result: Result, reason: str = "") -> None:
        super().__init__(reason)
        self.result = result
        self.reason = reason


class _ResultMixin:
    def passed(self, reason: str = "") -> None:
        raise ResultSignal(Result.PASSED, reason)

    def failed(self, reason: str = "") -> None:
        raise ResultSignal(Result.FAILED, reason)

    def skipped(self, reason: str = "") -> None:
        raise ResultSignal(Result.SKIPPED, reason)

    def errored(self, reason: str = "") -> None:
        raise ResultSignal(Result.ERRORED, reason)

    def blocked(self, reason: str = "") -> None:
        raise ResultSignal(Result.BLOCKED, reason)


# --------------------------------------------------------------------------- #
# Decoradores
# --------------------------------------------------------------------------- #
def _mark(kind: str) -> Callable[[F], F]:
    def deco(func: F) -> F:
        func.__nf_kind__ = kind  # type: ignore[attr-defined]
        return func

    return deco


setup = _mark("setup")
test = _mark("test")
cleanup = _mark("cleanup")


def loop(**params: list[Any]) -> Callable[[Any], Any]:
    """Repite un Testcase (clase) o un @test (método) por cada combinación paralela.

    ``@loop(device=["R1", "R2"])`` -> 2 iteraciones. Varias claves se recorren
    en paralelo (zip), deben tener la misma longitud.
    """
    lengths = {len(v) for v in params.values()}
    if len(lengths) > 1:
        raise ValueError("@loop: todas las listas deben tener la misma longitud")
    iterations = [dict(zip(params, vals, strict=True)) for vals in zip(*params.values(),
                                                                         strict=True)]

    def deco(obj: Any) -> Any:
        obj.__nf_loop__ = iterations
        return obj

    return deco


def skip_if(condition: bool | Callable[..., bool], reason: str = "") -> Callable[[F], F]:
    """Salta la sección si ``condition`` (o ``condition(**params)``) es verdadero."""

    def deco(func: F) -> F:
        func.__nf_skip_if__ = (condition, reason)  # type: ignore[attr-defined]
        return func

    return deco


# --------------------------------------------------------------------------- #
# Steps
# --------------------------------------------------------------------------- #
class Step(_ResultMixin):
    def __init__(self, name: str) -> None:
        self.name = name
        self.result = SectionResult(name, "step")
        self.steps = Steps(self.result)


class Steps:
    """Sub-pasos dentro de un test, con resultado propio."""

    def __init__(self, parent: SectionResult) -> None:
        self._parent = parent
        self.failed_any = False

    @contextmanager
    def start(self, name: str, *, continue_: bool = False) -> Iterator[Step]:
        """Abre un paso. ``continue_=True`` sigue con el test aunque el paso falle."""
        import time

        step = Step(name)
        t0 = time.perf_counter()
        signal: ResultSignal | None = None
        try:
            yield step
            step.result.result = rollup([c.result for c in step.result.children])
        except ResultSignal as sig:
            step.result.result, step.result.reason = sig.result, sig.reason
            signal = sig
        except AssertionError as exc:
            step.result.result, step.result.reason = Result.FAILED, str(exc) or "assert falló"
        except Exception as exc:
            step.result.result = Result.ERRORED
            step.result.reason = f"{type(exc).__name__}: {exc}"
        finally:
            step.result.duration = time.perf_counter() - t0
            self._parent.children.append(step.result)
        if not step.result.result.ok:
            self.failed_any = True
            if not continue_:
                raise ResultSignal(step.result.result, f"paso '{name}': {step.result.reason}")
        del signal


# --------------------------------------------------------------------------- #
# Contenedores
# --------------------------------------------------------------------------- #
class _Container(_ResultMixin):
    kind = "container"
    #: uid personalizado (por defecto, el nombre de la clase)
    uid: str | None = None

    def __init__(self, parameters: dict[str, Any]) -> None:
        self.parameters = parameters

    @classmethod
    def sections(cls) -> list[tuple[str, Callable[..., Any]]]:
        seen: dict[str, Callable[..., Any]] = {}
        # Orden de definición, respetando herencia (bases primero).
        for klass in reversed(cls.__mro__):
            for name, attr in vars(klass).items():
                if callable(attr) and hasattr(attr, "__nf_kind__"):
                    seen.pop(name, None)
                    seen[name] = attr
        return list(seen.items())


class CommonSetup(_Container):
    kind = "common_setup"


class Testcase(_Container):
    kind = "testcase"
    __test__ = False  # que pytest no la recolecte


class CommonCleanup(_Container):
    kind = "common_cleanup"

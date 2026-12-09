"""Ejecución de scripts: descubrimiento, inyección de parámetros y resultados."""

from __future__ import annotations

import contextlib
import importlib.util
import inspect
import logging
import sys
import time
from collections.abc import Callable, Iterable
from fnmatch import fnmatchcase
from pathlib import Path
from types import ModuleType
from typing import Any

from .results import Result, SectionResult, rollup
from .script import CommonCleanup, CommonSetup, ResultSignal, Steps, Testcase, _Container

log = logging.getLogger("netfish.runner")


class _Capture(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.lines: list[str] = []
        self.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))

    def emit(self, record: logging.LogRecord) -> None:
        with contextlib.suppress(Exception):
            self.lines.append(self.format(record))


def load_script(path: str | Path) -> ModuleType:
    """Importa un script por ruta (funciona con rutas Windows ``C:\\...``)."""
    p = Path(path).resolve()
    name = f"nf_script_{p.stem}_{abs(hash(str(p)))}"
    spec = importlib.util.spec_from_file_location(name, p)
    if spec is None or spec.loader is None:
        raise ImportError(f"No se pudo cargar el script {p}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    sys.path.insert(0, str(p.parent))
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(p.parent))
    return module


def _collect(module: ModuleType) -> list[type[_Container]]:
    classes = [
        obj for obj in vars(module).values()
        if inspect.isclass(obj)
        and issubclass(obj, _Container)
        and obj not in (CommonSetup, Testcase, CommonCleanup, _Container)
        and obj.__module__ == module.__name__
    ]
    setups: list[type[_Container]] = [c for c in classes if issubclass(c, CommonSetup)]
    cases: list[type[_Container]] = [c for c in classes if issubclass(c, Testcase)]
    cleanups: list[type[_Container]] = [c for c in classes if issubclass(c, CommonCleanup)]
    if len(setups) > 1 or len(cleanups) > 1:
        raise ValueError("Sólo se permite un CommonSetup y un CommonCleanup por script")
    return setups + cases + cleanups


def _call(func: Callable[..., Any], instance: Any, available: dict[str, Any]) -> Any:
    sig = inspect.signature(func)
    kwargs: dict[str, Any] = {}
    params = list(sig.parameters.values())[1:]  # sin self
    for p in params:
        if p.kind is p.VAR_KEYWORD:
            kwargs.update({k: v for k, v in available.items() if k not in kwargs})
        elif p.name in available:
            kwargs[p.name] = available[p.name]
        elif p.default is inspect.Parameter.empty and p.kind not in (p.VAR_POSITIONAL,):
            raise TypeError(f"{func.__qualname__}: falta el parámetro {p.name!r}")
    return func(instance, **kwargs)


class Runner:
    def __init__(
        self,
        *,
        testbed: Any = None,
        parameters: dict[str, Any] | None = None,
        include: Iterable[str] = (),
        exclude: Iterable[str] = (),
    ) -> None:
        self.parameters: dict[str, Any] = dict(parameters or {})
        if testbed is not None:
            self.parameters["testbed"] = testbed
        self.include = list(include)
        self.exclude = list(exclude)

    # ------------------------------------------------------------------ #
    def run(self, script: str | Path | ModuleType) -> SectionResult:
        module = script if isinstance(script, ModuleType) else load_script(script)
        name = getattr(module, "__nf_name__", None) or Path(
            getattr(module, "__file__", "script") or "script").stem
        root = SectionResult(name, "script")
        t0 = time.perf_counter()
        blocked_reason = ""
        for cls in _collect(module):
            for params in getattr(cls, "__nf_loop__", None) or [{}]:
                uid = cls.uid or cls.__name__
                if params:
                    uid += "[" + ",".join(f"{k}={v}" for k, v in params.items()) + "]"
                if cls.kind == "testcase" and not self._selected(uid):
                    continue
                if blocked_reason and cls.kind == "testcase":
                    root.children.append(SectionResult(uid, cls.kind, Result.BLOCKED,
                                                       blocked_reason, parameters=params))
                    continue
                res = self._run_container(cls, uid, params)
                root.children.append(res)
                if cls.kind == "common_setup" and not res.result.ok:
                    blocked_reason = f"CommonSetup {res.result}: {res.reason}"
        root.duration = time.perf_counter() - t0
        root.result = rollup([c.result for c in root.children])
        return root

    def _selected(self, uid: str) -> bool:
        if self.include and not any(fnmatchcase(uid, p) for p in self.include):
            return False
        return not any(fnmatchcase(uid, p) for p in self.exclude)

    def _run_container(self, cls: type[_Container], uid: str,
                       params: dict[str, Any]) -> SectionResult:
        res = SectionResult(uid, cls.kind, parameters=params)
        t0 = time.perf_counter()
        instance = cls(self.parameters)
        log.info("=== %s %s", cls.kind, uid)
        blocked = ""
        for name, func in cls.sections():
            kind = getattr(func, "__nf_kind__", "test")
            for sparams in getattr(func, "__nf_loop__", None) or [{}]:
                sname = name + ("[" + ",".join(f"{k}={v}" for k, v in sparams.items()) + "]"
                                if sparams else "")
                if blocked and kind != "cleanup":
                    res.children.append(SectionResult(sname, kind, Result.BLOCKED, blocked))
                    continue
                sec = self._run_section(instance, func, sname, kind, {**params, **sparams})
                res.children.append(sec)
                if kind == "setup" and not sec.result.ok:
                    blocked = f"setup '{name}' {sec.result}: {sec.reason}"
        res.duration = time.perf_counter() - t0
        res.result = rollup([c.result for c in res.children])
        failing = [c for c in res.children if c.result is res.result and c.reason]
        res.reason = failing[0].reason if failing and not res.result.ok else ""
        return res

    def _run_section(self, instance: _Container, func: Callable[..., Any], name: str,
                     kind: str, params: dict[str, Any]) -> SectionResult:
        sec = SectionResult(name, kind, parameters=params)
        steps = Steps(sec)
        available = {**self.parameters, **params, "steps": steps, "section": sec}
        cap = _Capture()
        rootlog = logging.getLogger()
        prev_level = rootlog.level
        rootlog.addHandler(cap)
        if rootlog.level > logging.INFO or rootlog.level == logging.NOTSET:
            rootlog.setLevel(logging.INFO)  # captura INFO en el reporte
        t0 = time.perf_counter()
        try:
            skip = getattr(func, "__nf_skip_if__", None)
            if skip:
                cond, reason = skip
                if (cond(**{k: v for k, v in available.items()
                            if k in inspect.signature(cond).parameters})
                        if callable(cond) else cond):
                    raise ResultSignal(Result.SKIPPED, reason)
            _call(func, instance, available)
            sec.result = rollup([c.result for c in sec.children]) if sec.children else \
                Result.PASSED
            if steps.failed_any and sec.result.ok:  # pragma: no cover - defensivo
                sec.result = Result.FAILED
        except ResultSignal as sig:
            child = rollup([c.result for c in sec.children]) if sec.children else Result.PASSED
            sec.result = sig.result if sig.result.rank >= child.rank else child
            sec.reason = sig.reason
        except AssertionError as exc:
            sec.result, sec.reason = Result.FAILED, str(exc) or "assert falló"
        except Exception as exc:
            sec.result, sec.reason = Result.ERRORED, f"{type(exc).__name__}: {exc}"
            log.exception("%s: error no controlado", name)
        finally:
            sec.duration = time.perf_counter() - t0
            rootlog.removeHandler(cap)
            rootlog.setLevel(prev_level)
            sec.logs = cap.lines
        if sec.children and not sec.reason and not sec.result.ok:
            bad = [c for c in sec.children if not c.result.ok]
            sec.reason = "; ".join(f"{c.name}: {c.reason}" for c in bad)
        log.info("%s %s -> %s %s", kind, name, sec.result, sec.reason)
        return sec


def run(script: str | Path | ModuleType, **kwargs: Any) -> SectionResult:
    """Atajo: ``run("mi_test.py", testbed=tb, parameters={...})``."""
    return Runner(**kwargs).run(script)

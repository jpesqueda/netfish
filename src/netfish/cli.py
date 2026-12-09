"""CLI ``netfish`` (alias corto ``nf``).

::

    netfish list                                   # parsers y features disponibles
    netfish parse --os iosxe -c "show version" -f salida.txt [--genie]
    netfish exec   -t testbed.yaml -d R1 -c "show clock"
    netfish learn  -t testbed.yaml -f interface platform -o snap_antes [-d R1 R2]
    netfish diff   snap_antes snap_despues [--json cambios.json]
    netfish run    pruebas.py -t testbed.yaml --html reporte.html --junit reporte.xml
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Any

from .engine import get_engine
from .exceptions import NetfishError


def _kv(items: list[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for item in items:
        key, sep, value = item.partition("=")
        if not sep:
            raise SystemExit(f"--param debe ser clave=valor, no {item!r}")
        try:
            out[key] = json.loads(value)
        except json.JSONDecodeError:
            out[key] = value
    return out


def _build() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="netfish", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-v", "--verbose", action="count", default=0)
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="Lista parsers y features disponibles")

    p = sub.add_parser("parse", help="Parsea un archivo de texto o stdin")
    p.add_argument("--os", required=True)
    p.add_argument("--command", "-c", required=True)
    p.add_argument("--file", "-f", type=Path, help="Archivo con la salida CLI (por defecto stdin)")
    p.add_argument("--genie", action="store_true", help="Usa el parser de genie.libs.parser")

    def tb(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--testbed", "-t", required=True, type=Path)
        sp.add_argument("--allow-plaintext", action="store_true",
                        help="Permite contraseñas en texto plano (sólo laboratorio)")

    e = sub.add_parser("exec", help="Ejecuta (y opcionalmente parsea) un comando en equipos")
    tb(e)
    e.add_argument("--devices", "-d", nargs="*", default=[])
    e.add_argument("--command", "-c", required=True)
    e.add_argument("--parse", action="store_true", help="Devuelve la salida parseada en JSON")

    lr = sub.add_parser("learn", help="Aprende features y guarda un snapshot")
    tb(lr)
    lr.add_argument("--features", "-f", nargs="+", default=[])
    lr.add_argument("--commands", "-c", nargs="*", default=[], help="Comandos crudos a guardar")
    lr.add_argument("--devices", "-d", nargs="*", default=[])
    lr.add_argument("--output", "-o", required=True, type=Path)

    d = sub.add_parser("diff", help="Compara dos snapshots")
    d.add_argument("before", type=Path)
    d.add_argument("after", type=Path)
    d.add_argument("--exclude", "-e", nargs="*", default=[])
    d.add_argument("--json", type=Path, help="Guarda el diff en JSON")

    r = sub.add_parser("run", help="Ejecuta scripts de prueba y genera reportes")
    r.add_argument("scripts", nargs="+", type=Path)
    r.add_argument("--testbed", "-t", type=Path)
    r.add_argument("--allow-plaintext", action="store_true")
    r.add_argument("--param", "-p", action="append", default=[], help="clave=valor (JSON)")
    r.add_argument("--include", nargs="*", default=[], help="Patrones de testcases a ejecutar")
    r.add_argument("--exclude", nargs="*", default=[], help="Patrones de testcases a omitir")
    r.add_argument("--html", type=Path)
    r.add_argument("--junit", type=Path)
    r.add_argument("--json", type=Path)
    return ap


def main(argv: list[str] | None = None) -> int:
    args = _build().parse_args(argv)
    level = logging.WARNING - 10 * min(args.verbose, 2)
    handler = logging.StreamHandler()
    handler.setLevel(level)  # nivel en el handler: el runner captura INFO sin ensuciar la consola
    handler.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=level, handlers=[handler])
    try:
        return _dispatch(args)
    except NetfishError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


def _select(tbobj: Any, names: list[str]) -> list[Any]:
    return [tbobj[n] for n in names] if names else list(tbobj)


def _dispatch(args: argparse.Namespace) -> int:  # noqa: C901
    if args.cmd == "list":
        from .ops import list_features

        print(json.dumps({"parsers": get_engine().list_parsers(), "features": list_features()},
                         indent=2))
        return 0

    if args.cmd == "parse":
        raw = args.file.read_text(encoding="utf-8-sig") if args.file else sys.stdin.read()
        if args.genie:
            from .genie_compat import genie_parse

            data = genie_parse(args.os, args.command, raw)
        else:
            data = get_engine().parse(args.os, args.command, raw)
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return 0

    if args.cmd == "diff":
        from .snapshot import compare

        report = compare(args.before, args.after, exclude=args.exclude)
        print(report)
        if args.json:
            args.json.write_text(json.dumps(report.to_dict(), indent=2, ensure_ascii=False),
                                 encoding="utf-8")
        return 1 if report else 0

    from .testbed import load

    tbobj = load(args.testbed, allow_plaintext=args.allow_plaintext) if args.testbed else None

    if args.cmd == "exec":
        assert tbobj is not None
        rc = 0
        for dev in _select(tbobj, args.devices):
            try:
                dev.connect()
                result = dev.parse(args.command) if args.parse else dev.execute(args.command)
                print(f"===== {dev.name} =====")
                print(json.dumps(result, indent=2, ensure_ascii=False) if args.parse else result)
            except NetfishError as exc:
                print(f"===== {dev.name}: ERROR {exc}", file=sys.stderr)
                rc = 1
            finally:
                dev.disconnect()
        return rc

    if args.cmd == "learn":
        from .snapshot import take_snapshot

        assert tbobj is not None
        devices = _select(tbobj, args.devices)
        snap = take_snapshot(devices, features=args.features, commands=args.commands)
        for dev in devices:
            dev.disconnect()
        path = snap.save(args.output)
        print(f"Snapshot guardado en {path}")
        for dev, errs in snap.errors.items():
            for what, err in errs.items():
                print(f"  aviso {dev}/{what}: {err}", file=sys.stderr)
        return 0

    if args.cmd == "run":
        from .runner import Runner, print_report, write_html, write_json, write_junit
        from .runner.results import SectionResult, rollup

        runner = Runner(testbed=tbobj, parameters=_kv(args.param), include=args.include,
                        exclude=args.exclude)
        results = [runner.run(s) for s in args.scripts]
        if len(results) == 1:
            root = results[0]
        else:
            root = SectionResult("job", "job", children=results,
                                 duration=sum(r.duration for r in results))
            root.result = rollup([r.result for r in results])
            for r in results:  # que los testcases cuelguen del job en reportes planos
                r.kind = "script"
        print_report(root)
        if args.html:
            write_html(root, args.html)
        if args.junit:
            write_junit(root, args.junit)
        if args.json:
            write_json(root, args.json)
        if tbobj is not None:
            tbobj.disconnect()
        return 0 if root.result.ok else 1

    raise AssertionError(args.cmd)  # pragma: no cover


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

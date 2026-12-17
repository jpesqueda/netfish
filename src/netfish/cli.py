"""CLI ``netfish`` (alias corto ``nf``).

::

    netfish list                                   # parsers y features disponibles
    netfish parse --os iosxe -c "show version" -f salida.txt [--genie]
    netfish exec   -t testbed.yaml -d R1 -c "show clock"
    netfish learn  -t testbed.yaml -f interface platform -o snap_antes [-d R1 R2] [-w 20]
                   [--overwrite | --timestamp] [--change CHG12345]
    netfish diff   snap_antes snap_despues [--json cambios.json] [--no-verify]
    netfish pre    -hf hosts.txt -u admin --platform iosxe --change CHG12345
    netfish post   -hf hosts.txt -u admin --platform iosxe --change CHG12345 --compare
    netfish compare --pre CHG12345/Pre_Checks --post CHG12345/Post_Checks
    netfish pre    -hf hosts.csv -u admin --change CHG12345 --profile upgrade -b
    netfish reparse --snapshot CHG12345/Pre_Checks
    netfish profiles list | features list | parser list
    netfish parser find --os iosxe --command "show device-tracking database"
    netfish parser test --os iosxe --command "show lacp neighbor" --raw output.txt
    netfish parser coverage --os iosxe -cf commands.txt
    netfish parser reparse --snapshot ./snapshots/Pre_Checks
    netfish --version

Exit codes of learn/diff (see docs/exit-codes.md):
  0 all required checks passed      3 connection or collection failure
  1 unexpected changes              4 incomplete snapshot or insufficient data
  2 invalid arguments/config        5 internal error
    netfish run    pruebas.py -t testbed.yaml --html reporte.html --junit reporte.xml
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from .assurance.compat import SnapshotCompatibilityError
from .engine import get_engine
from .exceptions import (
    NetfishError,
    SnapshotError,
    SnapshotExistsError,
    SnapshotIntegrityError,
)
from .status import ExitCode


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


def _version() -> str:
    from . import __version__

    return __version__


def _positive_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        number = 0
    if number < 1:
        raise argparse.ArgumentTypeError(f"must be a positive integer, not {value!r}")
    return number


def _build() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="netfish", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-v", "--verbose", action="count", default=0)
    ap.add_argument("-V", "--version", action="version", version=f"netfish {_version()}")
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
    lr.add_argument("--workers", "-w", type=_positive_int, default=20,
                    help="Parallel devices (default: 20)")
    lr.add_argument("--change", help="Change/activity ID stored in the snapshot metadata")
    ow = lr.add_mutually_exclusive_group()
    ow.add_argument("--overwrite", action="store_true",
                    help="Replace an existing snapshot in --output")
    ow.add_argument("--timestamp", action="store_true",
                    help="Append _YYYYmmdd-HHMMSS (UTC) to --output instead of overwriting")

    d = sub.add_parser("diff", help="Compara dos snapshots")
    d.add_argument("before", type=Path)
    d.add_argument("after", type=Path)
    d.add_argument("--exclude", "-e", nargs="*", default=[])
    d.add_argument("--json", type=Path, help="Guarda el diff en JSON")
    d.add_argument("--no-verify", action="store_true",
                   help="Skip the SHA-256 integrity check of the snapshots (not recommended)")

    from . import cli_activity

    cli_activity.add_parsers(sub)

    from . import cli_discovery

    cli_discovery.add_parsers(sub)

    for noun, what in (("profiles", "activity profiles"), ("features", "learnable features"),
                       ("parsers", "parsers per platform")):
        np = sub.add_parser(noun, help=f"List {what}",
                            aliases=["parser"] if noun == "parsers" else [])
        nsub = np.add_subparsers(dest="action", required=True)
        lp = nsub.add_parser("list", help=f"List {what}")
        if noun == "features":
            det = nsub.add_parser("detect", help="Learn models that a command file can build "
                                                 "(auto learn detection, offline)")
            det.add_argument("--os", required=True, help="Platform (iosxe, nxos, eos, ...)")
            det.add_argument("-cf", "--command-file", required=True, type=Path,
                             help="Command file (one show command per line)")
            det.add_argument("--json", action="store_true", help="Print JSON")
        if noun == "profiles":
            show = nsub.add_parser("show", help="Show a profile as YAML")
            show.add_argument("name")
        if noun == "parsers":
            from . import cli_parsers

            cli_parsers.add_actions(nsub, lp)

    from . import cli_health

    cli_health.add_parsers(sub)
    sp = sub.add_parser("support", help="Support level of each platform, with evidence")
    sp.add_argument("--json", action="store_true", help="Print JSON")
    for planned in ("topology", "drift"):
        sub.add_parser(planned, help="(planned for 0.4.0; not available yet)")
    sub.add_parser("interactive", help="Menu-driven interactive mode (also: netfish with no "
                                       "arguments on a terminal)")

    rp = sub.add_parser("reparse", help="Re-run the parsers on a saved snapshot (offline)")
    rp.add_argument("--snapshot", "-s", required=True, type=Path, help="Snapshot directory")
    rp.add_argument("--output", "-o", type=Path,
                    help="New snapshot directory (default: <snapshot>_reparsed_<timestamp>)")
    rp.add_argument("--overwrite", action="store_true", help="Replace --output if it exists")
    rp.add_argument("--no-verify", action="store_true", help="Skip the integrity check")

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
    raw = sys.argv[1:] if argv is None else argv
    if raw and raw[0] in ("topology", "drift"):  # planned commands: any arguments
        from .topology import not_available

        print(f"error: {not_available('netfish ' + raw[0])}", file=sys.stderr)
        return int(ExitCode.INVALID_INPUT)
    if raw == []:
        from .interactive import is_interactive

        if is_interactive():
            from .interactive import run

            return run()
        _build().print_help(sys.stderr)
        print("\nerror: no command given (the interactive mode needs a terminal)",
              file=sys.stderr)
        return int(ExitCode.INVALID_INPUT)
    args = _build().parse_args(argv)
    level = logging.WARNING - 10 * min(args.verbose, 2)
    handler = logging.StreamHandler()
    handler.setLevel(level)  # nivel en el handler: el runner captura INFO sin ensuciar la consola
    handler.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=level, handlers=[handler])
    try:
        return _dispatch(args)
    except (SnapshotExistsError, SnapshotCompatibilityError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return int(ExitCode.INVALID_INPUT)
    except (SnapshotIntegrityError, SnapshotError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return int(ExitCode.INCOMPLETE)
    except NetfishError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return int(ExitCode.INVALID_INPUT)
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130
    except Exception as exc:  # never hide a crash behind a success code
        logging.getLogger("netfish").debug("internal error", exc_info=True)
        print(f"internal error: {type(exc).__name__}: {exc} (run with -vv for details)",
              file=sys.stderr)
        return int(ExitCode.INTERNAL_ERROR)


def _list_things(args: argparse.Namespace) -> int:
    if args.cmd == "profiles":
        from .profiles import list_profiles, load_profile

        if args.action == "show":
            import yaml

            prof = load_profile(args.name)
            print(yaml.safe_dump(prof.model_dump(exclude_defaults=False), sort_keys=False))
            return 0
        rows: list[tuple[str, ...]] = [
            (p.name, ",".join(p.platforms) or "any", ",".join(p.features) or "-",
             str(len(p.all_commands())), "yes" if p.backup else "no", p.description)
            for p in list_profiles()]
        _table(("Profile", "Platforms", "Features", "Commands", "Backup", "Description"), rows)
        return 0
    if args.cmd == "features" and args.action == "detect":
        from .cli_activity import read_command_file
        from .collection.registry import detect_features

        found = detect_features(args.os, read_command_file(args.command_file))
        if getattr(args, "json", False):
            print(json.dumps(found, indent=2))
            return 0
        if not found:
            print(f"No learn model can be built from {args.command_file} on {args.os}")
            return 0
        _table(("Feature", "Model", "Commands present", "Missing"),
               [(f, "complete" if d["complete"] else "PARTIAL", "; ".join(d["have"]),
                 "; ".join(d["missing"]) or "-") for f, d in found.items()])
        print("\nPartial models are reported as PARTIAL/UNVERIFIED, never as PASS.")
        return 0
    if args.cmd == "features":
        from .ops import get_feature, list_features

        frows: list[tuple[str, ...]] = [(f, ", ".join(sorted(get_feature(f).commands)),
                 "; ".join(sorted({c for cmds in get_feature(f).commands.values()
                                   for c in cmds})))
                for f in list_features()]
        _table(("Feature", "Platforms", "Commands"), frows)
        return 0
    parsers = get_engine().list_parsers()
    prows: list[tuple[str, ...]] = [
        (os_name, cmd) for os_name, cmds in sorted(parsers.items()) for cmd in cmds]
    _table(("Platform", "Command"), prows)
    return 0


def _table(header: tuple[str, ...], rows: Sequence[tuple[str, ...]]) -> None:
    widths = [max(len(str(r[i])) for r in [header, *rows]) for i in range(len(header))]
    for i, row in enumerate([header, *rows]):
        print("  ".join(str(c).ljust(w) for c, w in zip(row, widths, strict=True)).rstrip())
        if i == 0:
            print("  ".join("-" * w for w in widths))


def _confirm(question: str) -> bool:
    """Ask a yes/no question only when a person is at the terminal."""
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return False
    try:
        return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def _print_capture(snap: Any, max_errors: int | None = None) -> None:
    rows = []
    for name, rec in sorted(snap.records().items()):
        ok, total = rec.counts()
        backup = "-" if rec.backup is None else ("yes" if rec.backup.ok else "FAILED")
        rows.append((name, rec.os or "-", f"{ok}/{total}", backup, str(len(rec.skipped)),
                     rec.status.value))
    _table(("Device", "OS", "Items", "Backup", "Skipped", "Status"), rows)
    problems = [f"  {dev}/{what}: {err}" for dev, errs in sorted(snap.errors.items())
                for what, err in errs.items()]
    shown = problems if max_errors is None else problems[:max_errors]
    for line in shown:
        print(line, file=sys.stderr)
    if len(shown) < len(problems):
        print(f"  ... {len(problems) - len(shown)} more (see the log file)", file=sys.stderr)


def _select(tbobj: Any, names: list[str]) -> list[Any]:
    return [tbobj[n] for n in names] if names else list(tbobj)


def cli_parsers_actions() -> tuple[str, ...]:
    from .cli_parsers import ACTIONS

    return ACTIONS


def _dispatch(args: argparse.Namespace) -> int:  # noqa: C901
    if args.cmd == "parser":
        args.cmd = "parsers"
    if args.cmd == "parsers" and args.action in cli_parsers_actions():
        from . import cli_parsers

        return cli_parsers.dispatch(args)
    if args.cmd in ("profiles", "features", "parsers"):
        return _list_things(args)
    if args.cmd == "support":
        from .support import SupportLevel, support_matrix

        matrix = support_matrix()
        if args.json:
            print(json.dumps([m.to_dict() for m in matrix], indent=2))
            return 0
        levels = list(SupportLevel)
        _table(("Platform", "Vendor", *(lv.value for lv in levels)),
               [(m.platform, m.vendor, *("yes" if lv in m.levels else "-" for lv in levels))
                for m in matrix])
        print("\nEvidence per level: netfish support --json; see docs/support-matrix.md")
        return 0
    if args.cmd == "interactive":
        from .interactive import is_interactive, run

        if not is_interactive():
            print("error: the interactive mode needs a terminal (stdin and stdout)",
                  file=sys.stderr)
            return int(ExitCode.INVALID_INPUT)
        return run()
    if args.cmd == "health":
        from . import cli_health

        return cli_health.dispatch(args)
    if args.cmd in ("discover", "inventory"):
        from . import cli_discovery

        return cli_discovery.dispatch(args)

    if args.cmd == "reparse":
        from .assurance.storage import timestamped
        from .snapshot import reparse

        new = reparse(args.snapshot, verify=not args.no_verify)
        target = args.output or timestamped(args.snapshot.with_name(
            args.snapshot.name + "_reparsed"))
        if target.resolve() == args.snapshot.resolve():
            print("error: --output must differ from --snapshot (reparse never modifies the "
                  "original)", file=sys.stderr)
            return int(ExitCode.INVALID_INPUT)
        try:
            path = new.save(target, overwrite=args.overwrite)
        except SnapshotExistsError:
            raise
        except SnapshotError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return int(ExitCode.INVALID_INPUT)
        _print_capture(new)
        print(f"Reparsed snapshot saved to {path}  (status: {new.status.value})")
        return int(new.exit_code())

    if args.cmd in ("pre", "post", "compare", "validate", "report", "golden"):
        from . import cli_activity

        return cli_activity.dispatch(args)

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

        report = compare(args.before, args.after, exclude=args.exclude,
                         verify=not args.no_verify)
        print(report)
        if args.json:
            args.json.write_text(json.dumps(report.to_dict(), indent=2, ensure_ascii=False),
                                 encoding="utf-8")
        return int(report.exit_code)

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
        from .assurance.storage import check_target, timestamped
        from .snapshot import take_snapshot

        assert tbobj is not None
        output: Path = timestamped(args.output) if args.timestamp else args.output
        overwrite = args.overwrite
        try:  # fail before connecting to anything, not after a long capture
            check_target(output, overwrite=overwrite)
        except SnapshotExistsError:
            if not _confirm(f"{output} already contains a snapshot. Overwrite it?"):
                raise
            overwrite = True
        except SnapshotError as exc:  # unusable --output: a usage error, not a capture one
            print(f"error: {exc}", file=sys.stderr)
            return int(ExitCode.INVALID_INPUT)
        devices = _select(tbobj, args.devices)
        snap = take_snapshot(devices, features=args.features, commands=args.commands,
                             workers=args.workers, change_id=args.change)
        for dev in devices:
            try:
                dev.disconnect()
            except Exception as exc:  # pragma: no cover - cleanup must not hide results
                logging.getLogger("netfish").warning("%s: disconnect failed: %s", dev.name, exc)
        path = snap.save(output, overwrite=overwrite)
        _print_capture(snap)
        print(f"Snapshot saved to {path}  (status: {snap.status.value})")
        code = snap.exit_code()
        if code is not ExitCode.OK:
            print(f"warning: snapshot is not complete (exit code {int(code)})", file=sys.stderr)
        return int(code)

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

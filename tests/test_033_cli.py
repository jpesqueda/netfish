"""0.3.3: command line and interactive menu, end to end on the offline (mock) lab."""

from __future__ import annotations

import json
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from netfish.cli import main
from netfish.inventory import read_records
from netfish.topology.build import build_topology
from netfish.topology.models import NetworkTopology
from netfish.topology.synthetic import enterprise
from netfish.topology.workspace import Workspace

LAB = Path(__file__).resolve().parents[1] / "examples" / "lab" / "testbed_topology.yaml"
PROFILES = """\
credential_profiles:
  campus: {username: ops, password: "%ENV{NF33_PW}"}
  blocked: {username: x, password: "%ENV{NF33_PW}", connection_allowed: false}
assignments:
- {profile: campus, category: switch}
- {profile: blocked, category: firewall}
"""


@pytest.fixture(scope="module")
def lab_project(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("project")
    assert main(["topology", "discover", "-t", str(LAB), "-o", str(root), "--no-progress",
                 "-F", "json,html"]) == 0
    return root


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A project with a synthetic workspace (no collection)."""
    topo = build_topology(enterprise(0.1).inputs())
    topo.save(tmp_path / "topology.json")
    assert main(["topology", "edit", "--topology", str(tmp_path / "topology.json"), "--dest",
                 str(tmp_path / "p"), "--no-open"]) == 0
    return tmp_path / "p"


def test_discover_writes_the_project(lab_project: Path) -> None:
    for name in ("Topology_Checks", "Discovery", "Workspace", "Editor", "Topology", "Logs"):
        assert any((lab_project / name).rglob("*")), name
    assert not [p for p in lab_project.rglob("*") if p.is_file() and p.stat().st_size == 0
                and p.parent.name != "raw"]  # a command may really answer nothing
    assert (lab_project / "Editor" / "Topology_Editor.html").is_file()
    ws = Workspace.load(lab_project)
    assert {"ACC-SW1", "DIST1", "DIST2"} <= set(ws.original.nodes)
    assert ws.original.source["mode"] == "seed-only"


def test_discovery_inventory_can_be_the_next_host_list(lab_project: Path) -> None:
    csv = next((lab_project / "Discovery").glob("*.csv"))
    names = {r.name for r in read_records(csv)}
    assert "DIST1" in names


def test_live_update_adds_to_the_workspace(lab_project: Path,
                                           capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["topology", "update", "--workspace", str(lab_project), "-t", str(LAB),
                 "--no-progress", "--timestamp"]) == 0
    assert "Topology_Editor.html" in capsys.readouterr().out
    ws = Workspace.load(lab_project)
    assert ws.data["history"][-1]["operation"] == "discovery update"


def test_bulk_views_export(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    w = ["--workspace", str(project)]
    before = Workspace.load(project).counts()
    assert main(["topology", "bulk", "hide", *w, "--category", "ip-phone", "--dry-run"]) == 0
    assert Workspace.load(project).counts() == before
    assert main(["topology", "bulk", "hide", *w, "--category", "ip-phone,access-point",
                 "--persistent", "--reason", "too many"]) == 0
    c = Workspace.load(project).counts()
    assert c["hidden_devices"] == 35
    assert main(["topology", "bulk", "remove", *w, "--device", "SRV-01"]) == 0
    assert main(["topology", "bulk", "hide", *w]) == 2  # nothing to match is an error
    assert main(["topology", "bulk", "hide", *w, "--device", "NOPE"]) == 2
    assert main(["topology", "views", *w, "--save", "Core", "--include-role", "core"]) == 0
    capsys.readouterr()
    assert main(["topology", "views", *w]) == 0
    assert "Core" in capsys.readouterr().out
    assert main(["topology", "export", *w, "-F", "vsdx,drawio,json,svg", "--name", "n"]) == 0
    t = NetworkTopology.load(project / "Exports" / "n.json")
    assert len(t.nodes) == c["visible_devices"] - 1
    assert zipfile.is_zipfile(project / "Exports" / "n.vsdx")
    assert main(["topology", "export", *w, "-F", "json", "--view", "Core", "--name", "c"]) == 0
    assert {n.role for n in NetworkTopology.load(
        project / "Exports" / "c.json").nodes.values()} == {"core"}
    assert main(["topology", "export", *w, "-F", "json", "--scope", "selected", "--select",
                 "CORE-01,CORE-02", "--name", "s"]) == 0
    assert len(NetworkTopology.load(project / "Exports" / "s.json").nodes) == 2
    assert main(["topology", "export", *w, "-F", "json", "--view", "nope"]) == 2
    assert main(["topology", "views", *w, "--delete", "Core"]) == 0
    assert main(["topology", "bulk", "restore", *w]) == 0  # everything, rules included
    ws = Workspace.load(project)
    assert ws.counts() == before and not ws.data["policies"]


def test_export_name_cannot_leave_the_folder(project: Path, tmp_path: Path) -> None:
    code = main(["topology", "export", "--workspace", str(project), "-F", "json", "--name",
                 "../../escaped"])
    assert code == 2 and not list(tmp_path.rglob("escaped.json"))


def test_edit_a_file_saved_by_the_browser(project: Path, tmp_path: Path) -> None:
    ws = Workspace.load(project)
    ws.hide(["ACC-001"])
    saved = tmp_path / "dl" / "topology_workspace.json"
    saved.parent.mkdir()
    saved.write_text(json.dumps(ws.document(embed_original=True)), "utf-8")
    assert main(["topology", "show", "--workspace", str(saved)]) == 0
    assert main(["topology", "export", "--workspace", str(saved), "-F", "json", "--dest",
                 str(tmp_path / "x"), "--name", "b"]) == 0
    assert "ACC-001" not in NetworkTopology.load(tmp_path / "x" / "b.json").nodes


def test_diagram_filters(tmp_path: Path) -> None:
    topo = build_topology(enterprise(0.1).inputs()).save(tmp_path / "t.json")
    a = ["diagram", "--topology", str(topo), "--dest", str(tmp_path / "o"), "-F", "json"]
    assert main([*a, "--exclude-category", "ip-phone,access-point", "--name", "f"]) == 0
    cats = {n.category for n in NetworkTopology.load(tmp_path / "o" / "f.json").nodes.values()}
    assert "switch" in cats and not cats & {"ip-phone", "access-point"}
    assert main([*a, "--view", "infrastructure-only", "--name", "g"]) == 0
    assert main([*a, "--view", "not-a-view"]) == 2


def test_credentials_command_never_prints_secrets(
        project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    f = tmp_path / "prof.yaml"
    f.write_text(PROFILES, "utf-8")
    monkeypatch.setenv("NF33_PW", "Sup3rS3cret!")
    assert main(["topology", "credentials", "--credential-profiles", str(f), "--workspace",
                 str(project)]) == 0
    out = capsys.readouterr()
    assert "campus" in out.out and "Sup3rS3cret!" not in out.out + out.err
    f.write_text(PROFILES.replace("%ENV{NF33_PW}", "clear-text-pw"), "utf-8")
    assert main(["topology", "credentials", "--credential-profiles", str(f)]) == 2
    assert "clear-text-pw" not in capsys.readouterr().err


def test_live_discovery_with_profiles_leaves_no_secret_on_disk(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    prof = tmp_path / "prof.yaml"
    prof.write_text(PROFILES, "utf-8")
    monkeypatch.setenv("NF33_PW", "Sup3rS3cret!")
    root = tmp_path / "p"
    assert main(["topology", "discover", "-t", str(LAB), "-o", str(root), "--no-progress",
                 "--credential-profiles", str(prof), "-F", "html,json,vsdx,drawio"]) == 0
    for p in root.rglob("*"):
        if p.is_file():
            data = p.read_bytes()
            if zipfile.is_zipfile(p):
                with zipfile.ZipFile(p) as z:
                    data = b"".join(z.read(n) for n in z.namelist())
            assert b"Sup3rS3cret!" not in data, p


@pytest.mark.parametrize("argv", [
    ["--recursive"], ["--recursive", "--scope", "not-a-cidr"]])
def test_unsafe_or_wrong_discovery_options(argv: list[str], tmp_path: Path) -> None:
    assert main(["topology", "discover", "-ho", "192.0.2.1", "-u", "a", "-o", str(tmp_path),
                 *argv]) == 2
    with pytest.raises(SystemExit) as e:  # one mode at a time
        main(["topology", "discover", "-ho", "192.0.2.1", "--seed-only", "--recursive"])
    assert e.value.code == 2


def test_excel_inventory(tmp_path: Path) -> None:
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.Workbook()
    wb.active.append(["name", "ip", "platform"])
    wb.active.append(["SW1", "192.0.2.10", "iosxe"])
    wb.save(tmp_path / "hosts.xlsx")
    recs = read_records(tmp_path / "hosts.xlsx")
    assert [(r.name, r.address) for r in recs] == [("SW1", "192.0.2.10")]


# --------------------------------------------------------------------------- #
# Interactive menu
# --------------------------------------------------------------------------- #
@pytest.fixture
def menu(tmp_path: Path, monkeypatch: pytest.MonkeyPatch
         ) -> Callable[..., tuple[list[list[str]], str]]:
    def go(*answers: str, code: int = 0) -> tuple[list[list[str]], str]:
        from netfish.interactive.app import run
        from netfish.interactive.ui import UI

        seen: list[list[str]] = []
        monkeypatch.setattr("netfish.cli.main", lambda argv: seen.append(list(argv)) or code)
        it = iter(["10", *answers])
        with open(tmp_path / "ui.txt", "w", encoding="utf-8") as fh:
            ui = UI(input_fn=lambda p: next(it), secret_fn=lambda p: "pw", out=fh,
                    use_rich=False)
            assert run(ui) == 0
        assert next(it, None) is None, "unused answers"
        return seen, (tmp_path / "ui.txt").read_text("utf-8")
    return go


def test_menu_discover_from_seed(menu: Callable[..., tuple[list[list[str]], str]],
                                 tmp_path: Path) -> None:
    p = str(tmp_path / "proj")
    seen, text = menu("1", "10.0.0.1", "", "admin", "n", "3", "10.0.0.0/24", "10.0.0.9",
                      "ip-phone", "2", "20", p, "y", "", "q", "q")
    assert seen == [["topology", "discover", "-ho", "10.0.0.1", "-u", "admin", "--recursive",
                     "--scope", "10.0.0.0/24", "--deny", "10.0.0.9", "--no-ssh-category",
                     "ip-phone", "--max-depth", "2", "--max-devices", "20", "-o", p,
                     "--overwrite"],
                    ["topology", "edit", "--workspace", p]]
    assert "NETWORK DIAGRAMS & TOPOLOGY" in text and "[Q] Return" in text


def test_menu_other_entries(menu: Callable[..., tuple[list[list[str]], str]],
                            tmp_path: Path) -> None:
    (tmp_path / "proj").mkdir()
    (tmp_path / "prof.yaml").write_text(PROFILES, "utf-8")
    p, prof = str(tmp_path / "proj"), str(tmp_path / "prof.yaml")
    seen, _ = menu("5", p, "", "6", p, "2", p, "", "7", "", "vsdx,drawio", "", "", "", "8", "",
                   "", "9", prof, "y", "", "q", "q")
    assert seen == [
        ["topology", "edit", "--workspace", p],
        ["topology", "update", "--workspace", p, "--snapshot", p],
        ["topology", "export", "--workspace", p, "-F", "vsdx,drawio"],
        ["topology", "show", "--workspace", p],
        ["topology", "credentials", "--credential-profiles", prof, "--workspace", p]]


def test_menu_survives_a_failed_command(menu: Callable[..., tuple[list[list[str]], str]],
                                        tmp_path: Path) -> None:
    p = str(tmp_path / "proj")
    seen, text = menu("3", str(LAB), "", "1", p, "", "zz", "q", "q", code=3)
    assert len(seen) == 1  # the editor is not offered after a failure
    assert text.count("NETWORK DIAGRAMS & TOPOLOGY") >= 2 and "invalid option" in text


def test_every_menu_command_is_accepted_by_the_real_parser(
        menu: Callable[..., tuple[list[list[str]], str]], tmp_path: Path) -> None:
    from netfish.cli import _build

    p = str(tmp_path / "proj")
    (tmp_path / "s").mkdir()
    snap = str(tmp_path / "s")
    seen, _ = menu("1", "10.0.0.1", "", "admin", "n", "2", "", "", "", "20", p, "n", "",
                   "4", snap, "", "", "", "site", "ip-phone", "", "y", "", "q", "q")
    assert len(seen) == 2
    for argv in seen:
        _build().parse_args(argv)


# --------------------------------------------------------------------------- #
# Two discovery rounds through the real command, collector and snapshots
# --------------------------------------------------------------------------- #
@pytest.fixture
def two_rounds(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Discovered neighbors are answered by the mock lab instead of SSH."""
    from netfish import cli_activity

    real, asked = cli_activity._collect, []  # type: ignore[var-annotated]

    def collect(args: Any) -> int:
        records = getattr(args, "_reuse_records", None)
        if records:
            asked.append([r["name"] for r in records])
            for r in records:  # each device gets the credentials of its own profile
                class Rec:
                    name = r["name"]
                cred = args._credentials_for(Rec, True)
                assert cred is None or cred["username"] == "ops"
            args.testbed, args.devices, args._reuse_records = LAB, asked[-1], None
        return int(real(args))

    monkeypatch.setattr("netfish.cli_activity._collect", collect)
    monkeypatch.setenv("NF33_PW", "x")
    return asked


@pytest.mark.parametrize(("mode", "want"), [
    (["--recursive", "--scope", "10.0.0.1/32"], [["DIST1"]]),
    (["--selective", "--select", "DIST2"], [["DIST2"]]),
    (["--selective", "--select-category", "switch", "--deny", "DIST1"], [["DIST2"]]),
    (["--seed-only"], [])])
def test_discovery_rounds(mode: list[str], want: list[list[str]], tmp_path: Path,
                          two_rounds: list[list[str]]) -> None:
    prof = tmp_path / "prof.yaml"
    prof.write_text(PROFILES, "utf-8")
    root = tmp_path / "p"
    assert main(["topology", "discover", "-t", str(LAB), "-d", "ACC-SW1", "-o", str(root),
                 "--credential-profiles", str(prof), "--no-progress", "-F", "json", *mode]) == 0
    assert two_rounds == want
    nodes = Workspace.load(root).original.nodes
    collected = {n.id for n in nodes.values() if n.verified}
    assert collected == {"ACC-SW1", *[d for r in want for d in r]}
    assert {"DIST1", "DIST2"} <= set(nodes)  # drawn in every mode
    if "--recursive" in mode:
        assert nodes["DIST2"].access_status == "OUT_OF_SCOPE"
    plan = json.loads((root / "Discovery" / "Collection_Plan.json").read_text("utf-8"))
    assert "DIST2" in json.dumps(plan)


def test_selective_menu_on_a_terminal(tmp_path: Path, two_rounds: list[list[str]],
                                      monkeypatch: pytest.MonkeyPatch,
                                      capsys: pytest.CaptureFixture[str]) -> None:
    prof = tmp_path / "prof.yaml"
    prof.write_text(PROFILES, "utf-8")
    argv = ["topology", "discover", "-t", str(LAB), "-d", "ACC-SW1", "-o", str(tmp_path / "p"),
            "--credential-profiles", str(prof), "--no-progress", "-F", "json", "--selective"]
    assert main(argv) == 2  # no terminal and nothing selected
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    answers = iter(["q"])
    monkeypatch.setattr("builtins.input", lambda p="": next(answers))
    monkeypatch.setattr("netfish.topology.picker.pick.__kwdefaults__",
                        {"ask": lambda p: next(answers), "say": print, "table": None})
    assert main(argv) == 0 and "evidence stays" in capsys.readouterr().out
    answers = iter(["1", "c"])
    assert main([*argv, "--timestamp"]) == 0
    assert sorted(two_rounds[0]) == ["DIST1", "DIST2"]

"""Phase 6 (0.2.0): golden snapshots."""

from __future__ import annotations

import json
import stat
import zipfile
from pathlib import Path

import pytest

from netfish.assurance.golden import GoldenError, GoldenStore, default_store, validate_name
from netfish.cli import main
from netfish.exceptions import SnapshotExistsError, SnapshotIntegrityError
from netfish.snapshot import DeviceCapture, ItemCapture, Snapshot
from netfish.status import CaptureStatus

from .conftest import LAB_DIR

MOCK_TB = str(LAB_DIR / "testbed_mock.yaml")
MOCK_TB_AFTER = str(LAB_DIR / "testbed_mock_after.yaml")


def make_snap(path: Path, *, ok: bool = True) -> Path:
    rec = DeviceCapture(name="R1", os="iosxe", features={"interface": ItemCapture(
        status=CaptureStatus.SUCCESS if ok else CaptureStatus.PARSE_ERROR)})
    Snapshot(features={"R1": {"interface": {"Gi1": {"oper_status": "up"}}}},
             captures={"R1": rec}).save(path)
    return path


def test_names_and_default_store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    assert validate_name("core-2026.Q4_v1") == "core-2026.Q4_v1"
    for bad in ("", "../x", "a/b", ".hidden", "a..b", "x" * 65, "C:x"):
        with pytest.raises(GoldenError):
            validate_name(bad)
    monkeypatch.setenv("NETFISH_GOLDEN_DIR", str(tmp_path))
    assert default_store() == tmp_path
    monkeypatch.delenv("NETFISH_GOLDEN_DIR")
    assert default_store().parts[-2:] == (".netfish", "golden")


def test_create_get_list_delete(tmp_path: Path) -> None:
    store = GoldenStore(tmp_path / "store")
    assert store.entries() == []
    src = make_snap(tmp_path / "snap")
    g = store.create("base", src, description="known good")
    assert g.meta["source"]["status"] == "SUCCESS" and g.meta["devices"] == ["R1"]
    assert Snapshot.load(g.snapshot_dir).features["R1"]["interface"]["Gi1"]["oper_status"] == "up"
    with pytest.raises(SnapshotExistsError):
        store.create("base", src)
    g2 = store.create("base", src, description="v2", overwrite=True)
    assert g2.meta["description"] == "v2"
    assert [x.name for x in store.entries()] == ["base"]
    assert not [p for p in store.root.iterdir() if p.name.startswith(".")]  # no leftovers
    store.delete("base")
    assert store.entries() == []
    with pytest.raises(GoldenError, match="no golden snapshot"):
        store.get("base")


def test_create_refuses_incomplete_or_foreign_targets(tmp_path: Path) -> None:
    store = GoldenStore(tmp_path / "store")
    bad = make_snap(tmp_path / "bad", ok=False)
    with pytest.raises(GoldenError, match="must be complete"):
        store.create("b", bad)
    assert store.create("b", bad, allow_partial=True).meta["source"]["status"] != "SUCCESS"
    (store.root / "notgolden").mkdir()
    (store.root / "notgolden" / "keep.txt").write_text("x", encoding="utf-8")
    with pytest.raises(GoldenError, match="not a golden"):
        store.create("notgolden", make_snap(tmp_path / "ok"), overwrite=True)
    assert (store.root / "notgolden" / "keep.txt").exists()
    (store.root / "broken").mkdir()
    (store.root / "broken" / "golden.json").write_text("{", encoding="utf-8")
    with pytest.raises(GoldenError, match="unreadable"):
        store.get("broken")


def test_export_import_roundtrip(tmp_path: Path) -> None:
    store = GoldenStore(tmp_path / "a")
    store.create("base", make_snap(tmp_path / "snap"), description="d")
    zpath = store.export("base", tmp_path / "out")
    assert zpath.name == "base.golden.zip"
    assert store.export("base", tmp_path / "x.zip").name == "x.zip"
    other = GoldenStore(tmp_path / "b")
    g = other.import_(zpath)
    assert g.name == "base" and g.meta["imported_from"] == "base.golden.zip"
    assert other.import_(zpath, name="copy").name == "copy"
    with pytest.raises(SnapshotExistsError):
        other.import_(zpath)
    other.import_(zpath, overwrite=True)
    assert not [p for p in other.root.iterdir() if p.name.startswith(".")]


def _zip(path: Path, entries: dict[str, bytes], modes: dict[str, int] | None = None) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in entries.items():
            info = zipfile.ZipInfo(name)
            if modes and name in modes:
                info.external_attr = modes[name] << 16
            zf.writestr(info, data)
    return path


@pytest.mark.parametrize(("entries", "modes", "match"), [
    ({"../evil.txt": b"x"}, None, "escapes"),
    ({"/abs.txt": b"x"}, None, "escapes"),
    ({"C:/win.txt": b"x"}, None, "escapes"),
    ({"link": b"/etc/passwd"}, {"link": stat.S_IFLNK | 0o777}, "not a regular file"),
    ({"golden.json": b"{}"}, None, "not a netfish golden archive"),
    ({"golden.json": b"[", "snapshot/x": b""}, None, "invalid golden.json"),
    ({"golden.json": b"[]", "snapshot/x": b""}, None, "invalid golden.json"),
])
def test_import_rejects_bad_archives(tmp_path: Path, entries: dict[str, bytes],
                                     modes: dict[str, int] | None, match: str) -> None:
    store = GoldenStore(tmp_path / "s")
    with pytest.raises(GoldenError, match=match):
        store.import_(_zip(tmp_path / "a.zip", entries, modes))
    assert not (tmp_path / "evil.txt").exists()
    assert not [p for p in store.root.iterdir() if p.name.startswith(".import")]


def test_import_rejects_tampered_snapshot_and_non_zip(tmp_path: Path,
                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    store = GoldenStore(tmp_path / "s")
    store.create("base", make_snap(tmp_path / "snap"))
    zpath = store.export("base", tmp_path / "base.zip")
    with zipfile.ZipFile(zpath) as zf:
        entries = {n: zf.read(n) for n in zf.namelist()}
    feat = next(n for n in entries if n.endswith("interface.json"))
    entries[feat] = entries[feat].replace(b'"up"', b'"down"')
    with pytest.raises(SnapshotIntegrityError):
        GoldenStore(tmp_path / "t").import_(_zip(tmp_path / "t.zip", entries))
    (tmp_path / "n.zip").write_text("not a zip", encoding="utf-8")
    with pytest.raises(GoldenError, match="not a zip"):
        store.import_(tmp_path / "n.zip")
    import netfish.assurance.golden as golden
    monkeypatch.setattr(golden, "MAX_FILES", 1)
    with pytest.raises(GoldenError, match="entries"):
        GoldenStore(tmp_path / "u").import_(zpath)
    monkeypatch.setattr(golden, "MAX_FILES", 100)
    monkeypatch.setattr(golden, "MAX_BYTES", 10)
    with pytest.raises(GoldenError, match="expands"):
        GoldenStore(tmp_path / "u").import_(zpath)


def test_cli_golden_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    store = ["--store", str(tmp_path / "gs")]
    base = ["-o", str(tmp_path), "--change", "CHG1", "-f", "interface", "platform"]
    assert main(["golden", "list", *store]) == 0
    assert "no golden snapshots" in capsys.readouterr().out
    assert main(["pre", "-t", MOCK_TB, *base]) == 0
    act = tmp_path / "CHG1"
    assert main(["golden", "create", "base", "--from", str(act / "Pre_Checks"),
                 "-d", "lab baseline", *store]) == 0
    assert main(["golden", "list", *store]) == 0
    assert "lab baseline" in capsys.readouterr().out
    # the golden *is* Pre_Checks: the same snapshot is refused (cannot be forced)
    assert main(["golden", "compare", "base", "-s", str(act / "Pre_Checks"), *store]) == 2
    assert main(["post", "-t", MOCK_TB_AFTER, *base]) == 0
    assert main(["golden", "compare", "base", "--change", "CHG1", "-o", str(tmp_path),
                 "--json", str(tmp_path / "g.json"), *store]) == 1
    assert json.loads((tmp_path / "g.json").read_text("utf-8"))["status"] == "CHANGE"
    assert main(["golden", "create", "post", "--change", "CHG1", "-o", str(tmp_path),
                 *store]) == 0
    assert main(["golden", "export", "base", "--to", str(tmp_path / "z"), *store]) == 0
    assert main(["golden", "import", str(tmp_path / "z" / "base.golden.zip"),
                 "--name", "copy", *store]) == 0
    assert main(["golden", "delete", "copy", *store]) == 2  # no TTY, no --yes
    assert "--yes" in capsys.readouterr().err
    assert main(["golden", "delete", "copy", "-y", *store]) == 0
    assert main(["golden", "create", "base", "--from", str(act / "Pre_Checks"), *store]) == 2
    assert main(["golden", "create", "x", *store]) == 2
    assert main(["golden", "compare", "base", *store]) == 2
    assert main(["golden", "compare", "nope", "-s", str(act / "Pre_Checks"), *store]) == 2
    assert main(["golden", "create", "../x", "--from", str(act / "Pre_Checks"), *store]) == 2


def test_cli_golden_delete_interactive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                       capsys: pytest.CaptureFixture[str]) -> None:
    store = GoldenStore(tmp_path / "gs")
    store.create("base", make_snap(tmp_path / "snap"))
    import netfish.cli_activity as ca
    monkeypatch.setattr(ca.sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(ca, "_confirm", lambda q: False)
    assert main(["golden", "delete", "base", "--store", str(store.root)]) == 0
    assert "cancelled" in capsys.readouterr().out and store.entries()
    monkeypatch.setattr(ca, "_confirm", lambda q: True)
    assert main(["golden", "delete", "base", "--store", str(store.root)]) == 0
    assert store.entries() == []

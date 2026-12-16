"""Phase 1 (0.2.0) regression tests: no false PASS, integrity, safe storage, exit codes."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from netfish import compare, load_testbed, take_snapshot
from netfish.assurance.storage import check_target, safe_name, timestamped
from netfish.cli import main
from netfish.connectors.base import command_error, connect_error
from netfish.exceptions import (
    AuthenticationError,
    CommandError,
    CommandTimeoutError,
    ConnectionTimeoutError,
    DeviceConnectionError,
    EmptyOutputError,
    FeatureNotSupportedError,
    NetfishError,
    NotConnectedError,
    ParserNotFoundError,
    SchemaValidationError,
    SnapshotError,
    SnapshotExistsError,
    SnapshotIntegrityError,
)
from netfish.snapshot import (
    ComparisonReport,
    DeviceCapture,
    ItemCapture,
    Snapshot,
    looks_like_cli_error,
)
from netfish.status import (
    CaptureStatus,
    ExitCode,
    ResultStatus,
    classify_exception,
    summarize_capture,
)

from .conftest import LAB_DIR

S = CaptureStatus

R1_INTF = (LAB_DIR / "mocks/R1/show_ip_interface_brief.txt").read_text(encoding="utf-8")


def mock_tb(**devices: dict[str, Any]) -> Any:
    """Testbed of mock iosxe devices; kwargs are each device's mock settings."""
    return load_testbed({
        "testbed": {"name": "t"},
        "devices": {
            name: {"os": "iosxe", "connections": {"cli": {
                "protocol": "mock", "ip": "192.0.2.1", "settings": settings}}}
            for name, settings in devices.items()
        },
    })


def ok_settings(**extra: Any) -> dict[str, Any]:
    return {"outputs": {"show ip interface brief": R1_INTF, "show clock": "10:00 UTC"}, **extra}


# --------------------------------------------------------------------------- #
# Status model
# --------------------------------------------------------------------------- #
class NetmikoAuthenticationException(Exception):
    pass


class NetmikoTimeoutException(Exception):
    pass


@pytest.mark.parametrize(("exc", "stage", "expected"), [
    (AuthenticationError("x"), "connect", S.AUTHENTICATION_ERROR),
    (ConnectionTimeoutError("x"), "connect", S.TIMEOUT),
    (CommandTimeoutError("show x"), "command", S.TIMEOUT),
    (TimeoutError(), "command", S.TIMEOUT),
    (DeviceConnectionError("x"), "connect", S.CONNECTION_ERROR),
    (DeviceConnectionError("x"), "command", S.COMMAND_ERROR),
    (NotConnectedError("x"), "command", S.CONNECTION_ERROR),
    (CommandError("show x"), "command", S.COMMAND_ERROR),
    (ParserNotFoundError("iosxe", "show x"), "parse", S.UNSUPPORTED),
    (FeatureNotSupportedError("x"), "feature", S.UNSUPPORTED),
    (EmptyOutputError("x"), "parse", S.MISSING_DATA),
    (SchemaValidationError("x"), "parse", S.PARSE_ERROR),
    (ValueError("bad regex"), "feature", S.PARSE_ERROR),
    (OSError("refused"), "connect", S.CONNECTION_ERROR),
    (RuntimeError("?"), "command", S.COMMAND_ERROR),
    (NetmikoAuthenticationException(), "connect", S.AUTHENTICATION_ERROR),
    (NetmikoTimeoutException(), "connect", S.TIMEOUT),
])
def test_classify_exception(exc: BaseException, stage: Any, expected: CaptureStatus) -> None:
    assert classify_exception(exc, stage) is expected


def test_classify_looks_at_cause() -> None:
    try:
        try:
            raise NetmikoAuthenticationException("denied")
        except Exception as inner:
            raise DeviceConnectionError("wrapped") from inner
    except DeviceConnectionError as exc:
        assert classify_exception(exc, "connect") is S.AUTHENTICATION_ERROR


def test_summarize_capture() -> None:
    assert summarize_capture([]) is S.MISSING_DATA
    assert summarize_capture([S.SUCCESS, S.SUCCESS]) is S.SUCCESS
    assert summarize_capture([S.SUCCESS, S.PARSE_ERROR]) is S.PARTIAL
    assert summarize_capture([S.TIMEOUT, S.TIMEOUT]) is S.TIMEOUT
    assert summarize_capture([S.TIMEOUT, S.PARSE_ERROR]) is S.MISSING_DATA


def test_result_status_and_exit_codes() -> None:
    assert ResultStatus.worst([]) is ResultStatus.PASS
    assert ResultStatus.worst([ResultStatus.PASS, ResultStatus.CHANGE,
                               ResultStatus.PARTIAL]) is ResultStatus.PARTIAL
    assert ResultStatus.worst([ResultStatus.FAIL, ResultStatus.ERROR]) is ResultStatus.ERROR
    assert [int(c) for c in ExitCode] == [0, 1, 2, 3, 4, 5]
    assert str(S.TIMEOUT) == "TIMEOUT" and str(ResultStatus.PASS) == "PASS"


def test_backend_error_wrappers() -> None:
    assert isinstance(connect_error(NetmikoAuthenticationException(), "m"), AuthenticationError)
    assert isinstance(connect_error(NetmikoTimeoutException(), "m"), ConnectionTimeoutError)
    assert type(connect_error(OSError(), "m")) is DeviceConnectionError
    assert isinstance(command_error(NetmikoTimeoutException(), "show x"), CommandTimeoutError)
    err = command_error(ValueError("boom"), "show x")
    assert type(err) is CommandError and err.command == "show x"
    assert "boom" in str(err)


def test_exceptions_keep_backward_compatible_bases() -> None:
    for cls in (AuthenticationError, ConnectionTimeoutError, CommandError, CommandTimeoutError):
        assert issubclass(cls, DeviceConnectionError)
    assert issubclass(SnapshotExistsError, SnapshotError)
    assert issubclass(SnapshotIntegrityError, NetfishError)
    assert "% Invalid" in str(CommandError("show x", "% Invalid input"))


def test_looks_like_cli_error() -> None:
    assert looks_like_cli_error("        ^\n% Invalid input detected at '^' marker.\n")
    assert looks_like_cli_error("% Incomplete command.")
    assert looks_like_cli_error("syntax error, expecting <command>.")
    assert not looks_like_cli_error("")
    assert not looks_like_cli_error("Interface  IP-Address\nGi1  10.0.0.1")
    logs = "\n".join(["Log Buffer", "a", "b", "c", "% Invalid input detected"])
    assert not looks_like_cli_error(logs)


# --------------------------------------------------------------------------- #
# Collection
# --------------------------------------------------------------------------- #
def test_capture_statuses_per_device() -> None:
    tb = mock_tb(
        OK=ok_settings(),
        AUTH=ok_settings(fail_auth=True),
        SLOW=ok_settings(fail_timeout=True),
        DOWN=ok_settings(fail_connect=True),
        CMDTO=ok_settings(timeout_commands=["show clock"]),
    )
    snap = take_snapshot(tb, features=["interface"], commands=["show clock"], workers=3)
    status = {d: r.status for d, r in snap.records().items()}
    assert status == {"OK": S.SUCCESS, "AUTH": S.AUTHENTICATION_ERROR, "SLOW": S.TIMEOUT,
                      "DOWN": S.CONNECTION_ERROR, "CMDTO": S.PARTIAL}
    assert snap.captures["CMDTO"].commands["show clock"].status is S.TIMEOUT
    # requested items on unreachable devices are listed, not silently absent
    assert snap.captures["AUTH"].counts() == (0, 2)
    assert snap.exit_code() is ExitCode.COLLECTION_FAILED
    assert snap.status is S.PARTIAL
    assert set(snap.summary()["devices_failed"]) == {"AUTH", "SLOW", "DOWN"}
    assert "connect" in snap.errors["AUTH"]  # 0.1.x view kept


def test_cli_error_output_is_command_error_but_raw_is_kept() -> None:
    bad = "        ^\n% Invalid input detected at '^' marker.\n"
    tb = mock_tb(R1=ok_settings(outputs={"show bogus": bad, "show empty": ""}))
    snap = take_snapshot(tb, commands=["show bogus", "show empty"])
    rec = snap.captures["R1"]
    assert rec.commands["show bogus"].status is S.COMMAND_NOT_SUPPORTED
    assert snap.commands["R1"]["show bogus"] == bad
    # a legitimately empty output is a successful capture
    assert rec.commands["show empty"].status is S.SUCCESS
    assert snap.commands["R1"]["show empty"] == ""
    assert snap.exit_code() is ExitCode.INCOMPLETE


def test_feature_failure_statuses() -> None:
    tb = mock_tb(R1={"outputs": {"show ip interface brief": "garbage that parses to nothing"}},
                 R2={"outputs": {}})
    snap = take_snapshot(tb, features=["interface", "pool"])
    r1, r2 = snap.captures["R1"], snap.captures["R2"]
    assert r1.features["pool"].status is S.UNSUPPORTED
    assert r1.features["interface"].status in (S.MISSING_DATA, S.PARSE_ERROR)
    assert r2.features["interface"].status is S.COMMAND_ERROR
    assert "interface" not in snap.features.get("R2", {})


def test_take_snapshot_validates_workers_and_handles_no_devices() -> None:
    with pytest.raises(ValueError):
        take_snapshot([], workers=0)
    empty = take_snapshot([])
    assert empty.status is S.MISSING_DATA and empty.exit_code() is ExitCode.INCOMPLETE


# --------------------------------------------------------------------------- #
# False positive prevention (comparison)
# --------------------------------------------------------------------------- #
def test_both_snapshots_failed_is_error_not_pass(tmp_path: Path) -> None:
    tb = mock_tb(R1=ok_settings(fail_connect=True))
    pre = take_snapshot(tb, features=["interface"])
    post = take_snapshot(tb, features=["interface"])
    report = compare(pre, post)
    assert not report  # no *changes*...
    assert report.status is ResultStatus.ERROR  # ...but certainly not PASS
    assert report.exit_code is ExitCode.COLLECTION_FAILED
    assert report.issues[0].side == "both"


def test_post_failure_is_not_a_removal() -> None:
    pre = take_snapshot(mock_tb(R1=ok_settings()), features=["interface"])
    post = take_snapshot(mock_tb(R1=ok_settings(fail_auth=True)), features=["interface"])
    report = compare(pre, post)
    assert report.diffs == {}  # nothing diffed against empty data
    (issue,) = report.issues
    assert (issue.side, issue.status) == ("post", S.AUTHENTICATION_ERROR)
    assert report.status is ResultStatus.ERROR


def test_device_missing_in_post() -> None:
    pre = take_snapshot(mock_tb(R1=ok_settings(), R2=ok_settings()), features=["interface"])
    post = take_snapshot(mock_tb(R1=ok_settings()), features=["interface"])
    report = compare(pre, post)
    assert [(i.device, i.scope, i.side) for i in report.issues] == [("R2", "device", "post")]
    assert report.status is ResultStatus.PARTIAL
    assert report.exit_code is ExitCode.INCOMPLETE
    assert not report.diffs["R1"]["interface"]


def test_item_only_on_one_side_and_partial_items() -> None:
    pre = take_snapshot(mock_tb(R1=ok_settings()), features=["interface"],
                        commands=["show clock"])
    post = take_snapshot(mock_tb(R1=ok_settings(timeout_commands=["show clock"])),
                         commands=["show clock"])
    report = compare(pre, post)
    got = {(i.name, i.side, i.status) for i in report.issues}
    assert got == {("interface", "post", S.MISSING_DATA), ("show clock", "post", S.TIMEOUT)}
    assert report.compared == 0 and report.status is ResultStatus.PARTIAL


def test_partial_feature_is_not_diffed() -> None:
    def snap(status: CaptureStatus) -> Snapshot:
        return Snapshot(
            features={"R1": {"interface": {"Gi1": {"oper_status": "up"}}}},
            captures={"R1": DeviceCapture("R1", features={"interface": ItemCapture(status)})})

    report = compare(snap(S.SUCCESS), snap(S.PARTIAL))
    assert report.compared == 0
    assert report.issues[0].status is S.PARTIAL


def test_empty_snapshots_are_not_pass() -> None:
    report = compare(Snapshot(), Snapshot())
    assert report.status is ResultStatus.PARTIAL
    assert report.issues[0].scope == "snapshot"
    assert "nothing was compared" in str(report)


def test_equal_counts_with_different_identities_are_changes() -> None:
    def snap(neighbors: list[str]) -> Snapshot:
        return Snapshot(features={"R1": {"bgp": {"neighbors": {n: {"state": "Established"}
                                                               for n in neighbors}}}},
                        captures={"R1": DeviceCapture("R1", features={"bgp": ItemCapture()})})

    report = compare(snap(["192.0.2.1", "192.0.2.2"]), snap(["192.0.2.1", "192.0.2.3"]))
    assert report.status is ResultStatus.CHANGE
    kinds = sorted((c.kind, c.path_str) for c in report.diffs["R1"]["bgp"])
    assert kinds == [("added", "neighbors.192.0.2.3"), ("removed", "neighbors.192.0.2.2")]


def test_report_rendering_and_json() -> None:
    pre = take_snapshot(mock_tb(R1=ok_settings()), features=["interface"], change_id="CHG1")
    post = take_snapshot(mock_tb(R1=ok_settings()), features=["interface"], change_id="CHG2")
    report = compare(pre, post)
    assert report.status is ResultStatus.PASS and report.exit_code is ExitCode.OK
    assert report.complete
    assert any("different change IDs" in w for w in report.warnings)
    data = report.to_dict()
    assert data["status"] == "PASS" and data["pre"]["change_id"] == "CHG1"
    assert "Overall status: PASS" in str(report)
    assert isinstance(ComparisonReport().to_dict()["issues"], list)


# --------------------------------------------------------------------------- #
# Storage, integrity and backward compatibility
# --------------------------------------------------------------------------- #
def test_save_roundtrip_with_metadata(tmp_path: Path) -> None:
    snap = take_snapshot(mock_tb(R1=ok_settings(), R2=ok_settings(fail_connect=True)),
                         features=["interface"], commands=["show clock"],
                         change_id="CHG12345", label="pre")
    path = snap.save(tmp_path / "pre")
    manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["schema_version"] == 2 and manifest["change_id"] == "CHG12345"
    assert manifest["expected"]["devices"] == ["R1", "R2"]
    # 0.3.1: parsed/ files appear only when a parser (e.g. NTC templates) exists
    assert {f for f in manifest["files"] if "/parsed/" not in f} == {
        "R1/interface.json", "R1/commands/show_clock.txt", "R1/raw/show_ip_interface_brief.txt"}
    assert manifest["captures"]["R2"]["connect_status"] == "CONNECTION_ERROR"
    loaded = Snapshot.load(path)
    assert loaded.integrity is not None and loaded.integrity.verified
    assert loaded.snapshot_id == snap.snapshot_id and loaded.label == "pre"
    assert loaded.features == snap.features and loaded.commands == snap.commands
    assert loaded.raw == snap.raw and loaded.raw["R1"]["show ip interface brief"] == R1_INTF
    assert loaded.records()["R2"].status is S.CONNECTION_ERROR
    assert loaded.exit_code() is ExitCode.COLLECTION_FAILED


def test_overwrite_protection_and_no_residual_files(tmp_path: Path) -> None:
    good = take_snapshot(mock_tb(R1=ok_settings()), features=["interface"])
    bad = take_snapshot(mock_tb(R1=ok_settings(fail_connect=True)), features=["interface"])
    target = tmp_path / "snap"
    good.save(target)
    with pytest.raises(SnapshotExistsError):
        bad.save(target)
    assert Snapshot.load(target).features == good.features  # untouched
    bad.save(target, overwrite=True)
    assert not (target / "R1" / "interface.json").exists()  # 0.1.0 left this behind
    report = compare(good, target)
    assert report.status is ResultStatus.ERROR
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".")]  # no temp dirs


def test_unlisted_residual_files_are_ignored(tmp_path: Path) -> None:
    snap = take_snapshot(mock_tb(R1=ok_settings()), features=["interface"])
    path = snap.save(tmp_path / "s")
    (path / "R1" / "platform.json").write_text("{}", encoding="utf-8")
    loaded = Snapshot.load(path)
    assert "platform" not in loaded.features["R1"]
    assert loaded.integrity is not None and "not listed" in loaded.integrity.warnings[0]


def test_refuses_to_overwrite_non_snapshot_directories(tmp_path: Path) -> None:
    folder = tmp_path / "docs"
    folder.mkdir()
    (folder / "important.txt").write_text("keep me", encoding="utf-8")
    with pytest.raises(SnapshotError, match="not a netfish snapshot"):
        Snapshot().save(folder, overwrite=True)
    assert (folder / "important.txt").read_text(encoding="utf-8") == "keep me"
    file_target = tmp_path / "file"
    file_target.write_text("x", encoding="utf-8")
    with pytest.raises(SnapshotError, match="not a directory"):
        check_target(file_target, overwrite=True)
    (tmp_path / "empty").mkdir()
    check_target(tmp_path / "empty", overwrite=False)


def test_failed_write_leaves_previous_snapshot(tmp_path: Path, monkeypatch: Any) -> None:
    good = take_snapshot(mock_tb(R1=ok_settings()), features=["interface"])
    target = good.save(tmp_path / "s")

    def boom(self: Snapshot, root: Path) -> None:
        (root / "partial.txt").write_text("x", encoding="utf-8")
        raise OSError("disk full")

    monkeypatch.setattr(Snapshot, "_write", boom)
    with pytest.raises(OSError):
        Snapshot().save(target, overwrite=True)
    monkeypatch.undo()
    assert Snapshot.load(target).features == good.features
    assert [p.name for p in tmp_path.iterdir()] == ["s"]


@pytest.mark.parametrize("name", ["../../escape", "..", "/etc/passwd", "C:\\Windows", "CON",
                                  "nul.txt", ".hidden", "a/b", "R1 core"])
def test_unsafe_names_stay_inside_snapshot(tmp_path: Path, name: str) -> None:
    snap = Snapshot(features={name: {"x": {"a": 1}}},
                    captures={name: DeviceCapture(name, features={"x": ItemCapture()})})
    root = snap.save(tmp_path / "snap")
    for p in tmp_path.rglob("*"):
        assert p.resolve().is_relative_to(root.resolve())
    assert Snapshot.load(root).features == {name: {"x": {"a": 1}}}


def test_safe_name_and_collisions(tmp_path: Path) -> None:
    assert safe_name("R1") == "R1" and safe_name("core-sw01.example.com") == "core-sw01.example.com"
    assert safe_name("CON") != "CON" and safe_name("a/b") != safe_name("a_b")
    with pytest.raises(SnapshotError):
        safe_name("")
    snap = Snapshot(features={"R1": {"x": {"v": 1}}, "r1": {"x": {"v": 2}}},
                    commands={"R1": {"show ip int | i up": "a", "show ip int | i  up": "b"}})
    root = snap.save(tmp_path / "s")
    loaded = Snapshot.load(root)
    assert loaded.features == snap.features and loaded.commands == snap.commands
    assert timestamped(Path("x/Pre")).name.startswith("Pre_")


def test_tampered_or_corrupt_snapshots_are_rejected(tmp_path: Path) -> None:
    snap = take_snapshot(mock_tb(R1=ok_settings()), features=["interface"],
                         commands=["show clock"])
    a = snap.save(tmp_path / "a")
    snap.snapshot_id = "00000000-0000-4000-8000-000000000001"  # a distinct capture
    snap.save(tmp_path / "b")
    (tmp_path / "b" / "R1" / "commands" / "show_clock.txt").write_text("edited", "utf-8")
    with pytest.raises(SnapshotIntegrityError, match="checksum mismatch"):
        compare(a, tmp_path / "b")
    report = compare(a, tmp_path / "b", verify=False)  # explicit opt-out
    assert report.status is ResultStatus.CHANGE

    (tmp_path / "b" / "R1" / "commands" / "show_clock.txt").unlink()
    with pytest.raises(SnapshotIntegrityError, match="missing file"):
        Snapshot.load(tmp_path / "b")

    (a / "manifest.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(SnapshotIntegrityError, match="unreadable manifest"):
        Snapshot.load(a)
    (a / "manifest.json").write_text("[]", encoding="utf-8")
    with pytest.raises(SnapshotIntegrityError, match="not a JSON object"):
        Snapshot.load(a)
    (a / "manifest.json").write_text(json.dumps({"schema_version": 99}), encoding="utf-8")
    with pytest.raises(SnapshotIntegrityError, match="newer"):
        Snapshot.load(a)
    (a / "manifest.json").write_text(json.dumps({"schema_version": 2}), encoding="utf-8")
    with pytest.raises(SnapshotIntegrityError, match="checksum table"):
        Snapshot.load(a)
    with pytest.raises(SnapshotIntegrityError, match="not a netfish snapshot"):
        Snapshot.load(tmp_path / "nope")


def test_manifest_cannot_point_outside_the_snapshot(tmp_path: Path) -> None:
    root = tmp_path / "s"
    root.mkdir()
    (tmp_path / "secret.json").write_text("{}", encoding="utf-8")
    manifest = {"schema_version": 2, "files": {},
                "layout": {"R1": {"dir": "..", "features": {"x": "secret.json"}}}}
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(SnapshotError, match="escapes"):
        Snapshot.load(root)
    (root / "manifest.json").write_text(json.dumps({"files": {"../secret.json": "0"},
                                                    "schema_version": 2}), encoding="utf-8")
    with pytest.raises(SnapshotIntegrityError, match="escapes"):
        Snapshot.load(root)


def write_v1_snapshot(root: Path, *, interface: dict[str, Any], errors: dict[str, Any]) -> Path:
    """A snapshot exactly as netfish 0.1.0 wrote it."""
    (root / "R1" / "commands").mkdir(parents=True)
    (root / "R1" / "interface.json").write_text(json.dumps(interface), encoding="utf-8")
    (root / "R1" / "commands" / "show_clock.txt").write_text("10:00", encoding="utf-8")
    manifest = {"taken_at": "2026-12-01T00:00:00+00:00", "devices": ["R1", "R2"],
                "excludes": {"interface": []}, "errors": errors,
                "commands": {"R1": ["show clock"]}}
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return root


def test_loads_and_compares_v1_snapshots(tmp_path: Path) -> None:
    errors = {"R2": {"connect": "AuthenticationError: denied"},
              "R1": {"platform": "ParserNotFoundError: no parser", "interface:show x": "boom"}}
    v1 = write_v1_snapshot(tmp_path / "v1", interface={"Gi1": {"oper_status": "up"}},
                           errors=errors)
    old = Snapshot.load(v1)
    assert old.schema_version == 1
    assert old.integrity is not None and not old.integrity.verified
    recs = old.records()
    assert recs["R2"].connect_status is S.AUTHENTICATION_ERROR
    assert recs["R1"].features["interface"].status is S.PARTIAL
    assert recs["R1"].features["platform"].status is S.UNSUPPORTED
    assert recs["R1"].commands["show clock"].status is S.SUCCESS

    new = Snapshot(features={"R1": {"interface": {"Gi1": {"oper_status": "down"}}}},
                   commands={"R1": {"show clock": "10:00"}},
                   captures={"R1": DeviceCapture("R1", features={"interface": ItemCapture()},
                                                 commands={"show clock": ItemCapture()})})
    report = compare(v1, new)
    assert any("schema v1" in w for w in report.warnings)
    assert any("different snapshot schemas" in w for w in report.warnings)
    assert report.status is ResultStatus.ERROR  # R2 failed to connect in PRE


def test_v1_saved_over_by_v2_and_loaded_by_v1_reader_keys(tmp_path: Path) -> None:
    snap = take_snapshot(mock_tb(R1=ok_settings()), commands=["show clock"])
    manifest = json.loads((snap.save(tmp_path / "s") / "manifest.json").read_text("utf-8"))
    # keys a 0.1.0 reader relies on are still present
    assert manifest["devices"] == ["R1"] and manifest["commands"] == {"R1": ["show clock"]}


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def write_tb(path: Path, **settings: Any) -> str:
    import yaml

    data = {"testbed": {"name": "t"}, "devices": {"R1": {"os": "iosxe", "connections": {
        "cli": {"protocol": "mock", "ip": "192.0.2.1", "settings": settings}}}}}
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return str(path)


def test_cli_version(capsys: pytest.CaptureFixture[str]) -> None:
    from netfish import __version__

    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == f"netfish {__version__}"


def test_cli_false_pass_regression(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """0.1.0: learn rc=0 twice, then diff rc=0 '(nada que comparar)'."""
    tb = write_tb(tmp_path / "tb.yaml", fail_connect=True)
    pre, post = tmp_path / "pre", tmp_path / "post"
    assert main(["learn", "-t", tb, "-f", "interface", "-o", str(pre)]) == 3
    assert main(["learn", "-t", tb, "-f", "interface", "-o", str(post)]) == 3
    capsys.readouterr()
    assert main(["diff", str(pre), str(post), "--json", str(tmp_path / "d.json")]) == 3
    out = capsys.readouterr().out
    assert "CONNECTION_ERROR in PRE and POST" in out and "Overall status: ERROR" in out
    assert json.loads((tmp_path / "d.json").read_text("utf-8"))["status"] == "ERROR"


def test_cli_learn_overwrite_and_timestamp(tmp_path: Path,
                                           capsys: pytest.CaptureFixture[str]) -> None:
    tb = write_tb(tmp_path / "tb.yaml", **ok_settings())
    out = tmp_path / "snap"
    assert main(["learn", "-t", tb, "-f", "interface", "-o", str(out), "-w", "2",
                 "--change", "CHG1"]) == 0
    assert "SUCCESS" in capsys.readouterr().out
    assert main(["learn", "-t", tb, "-f", "interface", "-o", str(out)]) == 2
    assert "already contains a snapshot" in capsys.readouterr().err
    assert main(["learn", "-t", tb, "-f", "interface", "-o", str(out), "--overwrite"]) == 0
    assert main(["learn", "-t", tb, "-f", "interface", "-o", str(out), "--timestamp"]) == 0
    assert len(list(tmp_path.glob("snap_*"))) == 1
    assert Snapshot.load(out).change_id is None
    with pytest.raises(SystemExit) as exc:
        main(["learn", "-t", tb, "-o", str(out), "--overwrite", "--timestamp"])
    assert exc.value.code == 2
    with pytest.raises(SystemExit):
        main(["learn", "-t", tb, "-o", str(out), "-w", "0"])


def test_cli_learn_refuses_unrelated_folder(tmp_path: Path,
                                            capsys: pytest.CaptureFixture[str]) -> None:
    tb = write_tb(tmp_path / "tb.yaml", **ok_settings())
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "keep.txt").write_text("x", encoding="utf-8")
    assert main(["learn", "-t", tb, "-f", "interface", "-o", str(tmp_path / "docs"),
                 "--overwrite"]) == 2
    assert (tmp_path / "docs" / "keep.txt").exists()


def test_cli_learn_incomplete_is_4(tmp_path: Path) -> None:
    tb = write_tb(tmp_path / "tb.yaml", **ok_settings())
    assert main(["learn", "-t", tb, "-c", "show missing", "-o", str(tmp_path / "s")]) == 4


def test_cli_diff_integrity_and_errors(tmp_path: Path,
                                       capsys: pytest.CaptureFixture[str]) -> None:
    tb = write_tb(tmp_path / "tb.yaml", **ok_settings())
    a = tmp_path / "a"
    assert main(["learn", "-t", tb, "-c", "show clock", "-o", str(a)]) == 0
    assert main(["diff", str(a), str(a)]) == 4  # same snapshot: never PASS
    (a / "R1" / "commands" / "show_clock.txt").write_text("x", encoding="utf-8")
    assert main(["diff", str(a), str(a)]) == 4
    assert "integrity check failed" in capsys.readouterr().err
    assert main(["diff", str(a), str(a), "--no-verify"]) == 4
    assert main(["diff", str(a), str(tmp_path / "missing")]) == 4


def test_cli_internal_error_is_5(tmp_path: Path, monkeypatch: Any,
                                 capsys: pytest.CaptureFixture[str]) -> None:
    import netfish.snapshot as snapmod

    def crash(*a: Any, **k: Any) -> None:
        raise RuntimeError("bug")

    monkeypatch.setattr(snapmod, "compare", crash)
    assert main(["diff", str(tmp_path), str(tmp_path)]) == 5
    assert "internal error: RuntimeError: bug" in capsys.readouterr().err

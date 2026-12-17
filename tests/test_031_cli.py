"""0.3.1 CLI flows: dry-run plan, retry failed, resume, reuse-pre, coverage, health.

Integration tests over the synthetic offline lab (``examples/lab``); they prove
the workflow, not support on real hardware.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from netfish.cli import main
from netfish.snapshot import Snapshot

LAB = Path(__file__).resolve().parents[1] / "examples" / "lab"
MOCKS = LAB / "mocks" / "ACC-SW1"


def _testbed(path: Path, sw2: dict[str, object] | None = None,
             mocks: Path = MOCKS) -> Path:
    lines = ["testbed:", "  name: t", "devices:"]
    devs = {"ACC-SW1": {}, **({"ACC-SW2": sw2} if sw2 is not None else {})}
    for i, (name, extra) in enumerate(devs.items()):
        lines += [f"  {name}:", "    os: iosxe", "    type: switch", "    connections:",
                  "      cli:", "        protocol: mock", f"        ip: 192.0.2.{30 + i}",
                  "        settings:", f"          outputs_dir: {mocks.as_posix()}"]
        lines += [f"          {k}: {str(v).lower()}" for k, v in extra.items()]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_dry_run_prints_plan_and_collects_nothing(tmp_path: Path,
                                                  capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["pre", "-t", str(LAB / "testbed_enterprise.yaml"), "--profile", "enterprise",
                 "-o", str(tmp_path), "--dry-run", "--no-progress"])
    out = capsys.readouterr().out
    assert code == 0
    assert "show interfaces" in out and "show running-config" in out
    assert not (tmp_path / "Pre_Checks").exists()


def test_retry_failed_merges_only_failed_devices(tmp_path: Path) -> None:
    bad = _testbed(tmp_path / "bad.yaml", {"fail_connect": True})
    good = _testbed(tmp_path / "good.yaml", {})
    out = tmp_path / "act"
    code = main(["pre", "-t", str(bad), "--profile", "health", "-o", str(out), "--no-progress"])
    assert code != 0
    first = Snapshot.load(out / "Pre_Checks")
    assert first.captures["ACC-SW2"].status.value != "SUCCESS"

    code = main(["pre", "-t", str(good), "--profile", "health", "-o", str(out),
                 "--retry-failed", str(out / "Pre_Checks"), "--no-progress"])
    assert code == 0
    snap = Snapshot.load(out / "Pre_Checks")
    assert snap.captures["ACC-SW2"].status.value == "SUCCESS"
    runs = snap.collection["device_runs"]
    assert "ACC-SW2" in runs and runs["ACC-SW2"]["outside_original_window"] in (True, False)
    assert "ACC-SW1" not in runs  # the device that worked was not collected again
    kinds = [a.get("kind") for a in snap.attempts]
    assert "retry" in " ".join(str(k) for k in kinds)


def test_retry_failed_skips_authentication_errors_by_default(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    auth = _testbed(tmp_path / "auth.yaml", {"fail_auth": True})
    out = tmp_path / "act"
    main(["pre", "-t", str(auth), "--profile", "health", "-o", str(out), "--no-progress"])
    capsys.readouterr()
    code = main(["pre", "-t", str(auth), "--profile", "health", "-o", str(out),
                 "--retry-failed", str(out / "Pre_Checks"), "--no-progress"])
    text = capsys.readouterr().out
    assert "auth" in text.lower()
    assert code != 0 or "nothing to retry" in text.lower()


def test_resume_reuses_checkpointed_devices(tmp_path: Path,
                                           monkeypatch: pytest.MonkeyPatch,
                                           capsys: pytest.CaptureFixture[str]) -> None:
    from netfish.collection import checkpoint

    bad = _testbed(tmp_path / "bad.yaml", {"fail_connect": True})
    good = _testbed(tmp_path / "good.yaml", {})
    out = tmp_path / "act"
    # simulate an interrupted run: the checkpoints are not cleaned up
    monkeypatch.setattr(checkpoint.CheckpointStore, "clear", lambda self: None)
    main(["pre", "-t", str(bad), "--profile", "health", "-o", str(out), "--no-progress"])
    ck = out / ".checkpoints" / "pre"
    assert (ck / "ACC-SW1.json").is_file()
    assert "password" not in (ck / "ACC-SW1.json").read_text(encoding="utf-8").lower()
    monkeypatch.undo()
    capsys.readouterr()
    code = main(["pre", "-t", str(good), "--profile", "health", "-o", str(out), "--resume",
                 "--no-progress"])
    text = capsys.readouterr().out
    assert code == 0
    assert "Resuming: 1 device(s)" in text
    snap = Snapshot.load(out / "Pre_Checks")
    assert {"ACC-SW1", "ACC-SW2"} <= set(snap.captures)
    assert snap.attempts[0]["kind"] == "resumed-from-checkpoint"
    assert not list(ck.glob("*.json"))  # cleaned once saved


def test_reuse_pre_keeps_settings_without_passwords(tmp_path: Path) -> None:
    out = tmp_path / "act"
    assert main(["pre", "-t", str(LAB / "testbed_enterprise.yaml"), "--profile", "enterprise",
                 "-o", str(out), "--no-progress"]) == 0
    manifest = (out / "Pre_Checks" / "manifest.json").read_text(encoding="utf-8")
    assert "password" not in manifest.lower()
    code = main(["post", "--pre", str(out / "Pre_Checks"), "--reuse-pre", "-o", str(out),
                 "--no-progress"])
    assert code == 0
    post = Snapshot.load(out / "Post_Checks")
    assert post.profile == "enterprise"


def test_parser_coverage_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "act"
    main(["pre", "-t", str(LAB / "testbed_enterprise.yaml"), "--profile", "enterprise",
          "-o", str(out), "--no-progress"])
    capsys.readouterr()
    target = tmp_path / "coverage.json"
    assert main(["parsers", "coverage", "-s", str(out / "Pre_Checks"), "--json",
                 str(target)]) == 0
    cov = json.loads(target.read_text(encoding="utf-8"))
    dev = cov["devices"]["ACC-SW1"] if "devices" in cov else next(iter(cov.values()))
    text = json.dumps(dev)
    assert "unsupported" in text.lower()
    # an unsupported command is never counted as a parse error
    unsupported = [u["command"] for u in cov.get("unsupported", [])]
    assert "show stackwise-virtual" in unsupported or "stackwise" in json.dumps(cov)


def test_feature_not_enabled_is_valid_empty() -> None:
    from netfish.collection.status import ParseStatus
    from netfish.parsing import get_selector

    out = get_selector().parse("iosxe", "show ip bgp summary", "% BGP not active\n")
    assert out.status is ParseStatus.VALID_EMPTY
    assert "feature not enabled" in " ".join(out.warnings)


def test_health_from_snapshot_without_device_access(tmp_path: Path,
                                                    capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "act"
    main(["post", "-t", str(LAB / "testbed_enterprise_after.yaml"), "--profile", "enterprise",
          "-o", str(out), "--no-progress"])
    capsys.readouterr()
    code = main(["health", "-s", str(out / "Post_Checks")])
    text = capsys.readouterr().out
    assert code != 0  # PSU 2A has no input power in the after lab
    assert "power" in text.lower()


def test_topology_evidence_reads_models_without_device_access(tmp_path: Path) -> None:
    from netfish.topology.evidence import evidence_from_snapshot

    out = tmp_path / "act"
    main(["pre", "-t", str(LAB / "testbed_enterprise.yaml"), "--profile", "enterprise",
          "-o", str(out), "--no-progress"])
    ev = evidence_from_snapshot(Snapshot.load(out / "Pre_Checks"))
    dev = ev.devices["ACC-SW1"]
    assert {"cdp", "lldp", "etherchannel", "interface"} <= set(dev.models)
    assert dev.provenance["cdp"]["evidence"]
    assert "bgp" in dev.missing  # BGP not active on the lab switch
    json.dumps(ev.to_dict(), default=str)

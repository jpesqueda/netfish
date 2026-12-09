from __future__ import annotations

import sys
import types

import pytest

from netfish import CredentialError, TestbedError, load_testbed
from netfish.testbed import resolve_value

YAML = """
testbed:
  name: t1
  credentials:
    default:
      username: "%ENV{NF_USER}"
      password: "%KEYRING{winnet:admin}"
devices:
  R1:
    os: iosxe
    alias: borde
    connections:
      cli: {protocol: ssh, ip: "%ENV{NF_R1_IP:10.9.9.9}", port: "%ENV{NF_PORT:22}"}
  R2:
    os: eos
    type: switch
    credentials:
      default: {username: local, password: "%ENV{NF_R2_PASS}"}
    connections:
      cli: {protocol: ssh, ip: 10.0.0.2}
"""


@pytest.fixture
def fake_keyring(monkeypatch: pytest.MonkeyPatch) -> dict[tuple[str, str], str]:
    store: dict[tuple[str, str], str] = {("winnet", "admin"): "s3cr3t"}
    mod = types.ModuleType("keyring")
    mod.get_password = lambda s, u: store.get((s, u))  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "keyring", mod)
    return store


def test_load_and_lookup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NF_R1_IP", raising=False)
    tb = load_testbed(YAML)
    assert tb.name == "t1"
    assert len(tb) == 2
    assert tb["borde"] is tb["R1"]
    assert tb["R1"].connections["cli"].ip == "10.9.9.9"  # valor por defecto de %ENV
    assert tb["R1"].connections["cli"].port == 22
    assert [d.name for d in tb.filter(os="eos")] == ["R2"]
    with pytest.raises(TestbedError, match="R9"):
        tb["R9"]


def test_credentials_are_lazy_and_resolved(
    monkeypatch: pytest.MonkeyPatch, fake_keyring: dict[tuple[str, str], str]
) -> None:
    monkeypatch.delenv("NF_USER", raising=False)
    tb = load_testbed(YAML)  # cargar no exige que existan las variables
    monkeypatch.setenv("NF_USER", "netops")
    creds = tb["R1"]._credentials("default")
    assert creds == {"username": "netops", "password": "s3cr3t"}
    assert "s3cr3t" not in repr(tb.credentials["default"])


def test_device_credentials_override_testbed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NF_R2_PASS", "p2")
    tb = load_testbed(YAML)
    assert tb["R2"]._credentials("default") == {"username": "local", "password": "p2"}


def test_missing_env_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NF_R2_PASS", raising=False)
    tb = load_testbed(YAML)
    with pytest.raises(CredentialError, match="NF_R2_PASS"):
        tb["R2"]._credentials("default")


def test_missing_keyring_entry(fake_keyring: dict[tuple[str, str], str],
                               monkeypatch: pytest.MonkeyPatch) -> None:
    fake_keyring.clear()
    monkeypatch.setenv("NF_USER", "x")
    with pytest.raises(CredentialError, match="keyring set winnet admin"):
        load_testbed(YAML)["R1"]._credentials("default")


def test_plaintext_password_rejected() -> None:
    bad = {"devices": {"R1": {"os": "ios", "credentials": {"default": {"password": "cisco"}}}}}
    with pytest.raises(CredentialError, match="texto plano"):
        load_testbed(bad)
    tb = load_testbed(bad, allow_plaintext=True)
    assert tb["R1"]._credentials("default")["password"] == "cisco"


def test_ask_marker() -> None:
    assert resolve_value("%ASK{Clave: }", asker=lambda prompt: f"<{prompt}>") == "<Clave: >"


def test_invalid_testbeds(tmp_path) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(TestbedError):
        load_testbed("devices: [1, 2")
    with pytest.raises(TestbedError, match="No existe"):
        load_testbed(tmp_path / "nope.yaml")
    with pytest.raises(TestbedError):
        load_testbed({"devices": {"R1": {"type": "router"}}})  # falta os


def test_yaml_file_with_bom(tmp_path) -> None:  # type: ignore[no-untyped-def]
    p = tmp_path / "tb.yaml"
    p.write_text("devices:\n  R1: {os: iosxe}\n", encoding="utf-8-sig")  # Bloc de notas
    assert load_testbed(p)["R1"].os == "iosxe"

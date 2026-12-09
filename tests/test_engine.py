from __future__ import annotations

from typing import Any

import pytest
from pydantic import BaseModel

import netfish
from netfish import (
    BaseParser,
    EmptyOutputError,
    ParserEngine,
    ParserNotFoundError,
    SchemaValidationError,
)
from netfish.parsers.f5.tmsh_show_ltm_pool import f5_counter
from netfish.parsers.iosxe.show_ip_interface_brief import ShowIpInterfaceBrief


def test_autodiscovery_finds_builtin_parsers(engine: ParserEngine) -> None:
    parsers = engine.list_parsers()
    assert "show ip interface brief" in parsers["iosxe"]
    assert "show ip interface brief" in parsers["ios"]
    assert "tmsh show ltm pool" in parsers["f5"]
    assert "show version" in parsers["eos"]


@pytest.mark.parametrize(
    "command",
    ["show ip interface brief", "  SHOW   ip  Interface BRIEF ", "show ip interface brief"],
)
def test_command_normalization(engine: ParserEngine, command: str) -> None:
    cls, kwargs = engine.lookup("IOS-XE", command)
    assert cls is ShowIpInterfaceBrief
    assert kwargs == {}


def test_placeholder_arguments_keep_case(engine: ParserEngine) -> None:
    cls, kwargs = engine.lookup("iosxe", "show ip interface brief GigabitEthernet1")
    assert cls is ShowIpInterfaceBrief
    assert kwargs == {"interface": "GigabitEthernet1"}


def test_unknown_command_raises(engine: ParserEngine) -> None:
    with pytest.raises(ParserNotFoundError) as exc:
        engine.lookup("iosxe", "show something weird")
    assert "show ip interface brief" in exc.value.available


def test_empty_output_raises(engine: ParserEngine) -> None:
    with pytest.raises(EmptyOutputError):
        engine.parse("iosxe", "show ip interface brief", "Router#\n")


def test_schema_rejects_bad_ip() -> None:
    bad = {
        "interface": {
            "Gi1": {
                "ip_address": "999.1.1.1",
                "interface_is_ok": "YES",
                "method": "NVRAM",
                "status": "up",
                "protocol": "up",
            }
        }
    }
    with pytest.raises(SchemaValidationError):
        ShowIpInterfaceBrief.validate(bad)


def test_manual_registration() -> None:
    class Schema(BaseModel):
        hostname: str

    eng = ParserEngine(packages=(), load_entry_points=False)

    @eng.register
    class ShowHostname(BaseParser):
        os = ("nxos",)
        commands = ("show hostname",)
        schema = Schema

        def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
            return {"hostname": output.strip()}

    assert eng.parse("nxos", "show hostname", "N9K-01\r\n") == {"hostname": "N9K-01"}


def test_top_level_parse_shortcut() -> None:
    out = netfish.parse(
        os="iosxe",
        command="show ip interface brief",
        raw_output="Loopback0   1.1.1.1   YES manual up   up",
    )
    assert out["interface"]["Loopback0"]["ip_address"] == "1.1.1.1"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("0", 0), ("12", 12), ("15.2K", 15200), ("1.5M", 1_500_000), ("2G", 2_000_000_000)],
)
def test_f5_counter(raw: str, expected: int) -> None:
    assert f5_counter(raw) == expected

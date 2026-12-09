"""Motor de esquemas compatible y adaptador Genie.

Los tests con ``genie.libs.parser`` real sólo corren si está instalado
(``pip install "netfish[genie]"``).
"""

from __future__ import annotations

import pytest

from netfish.genie_compat import genie_available, schema
from netfish.genie_compat.schema import (
    And,
    Any,
    Default,
    ListOf,
    Optional,
    Or,
    Schema,
    SchemaMissingKeyError,
    SchemaTypeError,
    SchemaUnsupportedKeyError,
    Use,
    validate,
)
from netfish.genie_compat.shims import oper_fill_tabular

from .conftest import FIXTURES_DIR

SCHEMA = {
    "interface": {
        Any(): {
            "status": str,
            Optional("mtu"): int,
            Optional("speed"): Or(int, str),
            Optional("vlans"): ListOf({"id": int}),
            Optional("tags"): [str],
        }
    },
    Default("mode", "auto"): str,
    "count": And(Use(int), lambda n: n >= 0),
}


def test_schema_valid() -> None:
    data = {"interface": {"Gi1": {"status": "up", "mtu": 1500, "speed": "auto",
                                  "vlans": [{"id": 10}], "tags": ["a"]}}, "count": "3"}
    out = Schema(SCHEMA).validate(data)
    assert out["count"] == 3 and out["mode"] == "auto"


@pytest.mark.parametrize(
    ("data", "exc"),
    [
        ({"interface": {"Gi1": {}}, "count": 1}, SchemaMissingKeyError),
        ({"interface": {"Gi1": {"status": 1}}, "count": 1}, SchemaTypeError),
        ({"interface": {"Gi1": {"status": "up", "x": 1}}, "count": 1}, SchemaUnsupportedKeyError),
        ({"interface": {}, "count": -1}, SchemaTypeError),
        ({"interface": {"Gi1": {"status": "up", "vlans": [{"id": "x"}]}}, "count": 1},
         SchemaTypeError),
    ],
)
def test_schema_invalid(data: dict, exc: type[Exception]) -> None:
    with pytest.raises(exc):
        validate(SCHEMA, data)


def test_oper_fill_tabular() -> None:
    raw = (FIXTURES_DIR / "iosxe/show_ip_interface_brief/golden_01/input.txt").read_text()
    res = oper_fill_tabular(
        device_output=raw,
        header_fields=["Interface", "IP-Address", r"OK\?", "Method", "Status", "Protocol"],
        label_fields=["Interface", "ip_address", "ok", "method", "status", "protocol"],
        index=[0],
        table_terminal_pattern=r"^\n",
    )
    assert res.entries["GigabitEthernet2"]["status"] == "administratively down"
    assert res.entries["Tunnel100"]["protocol"] == "down"
    assert "Router#" not in res.entries


def test_schema_error_hierarchy() -> None:
    assert issubclass(schema.SchemaMissingKeyError, schema.SchemaError)


needs_genie = pytest.mark.skipif(not genie_available(), reason="genie.libs.parser no instalado")


@needs_genie
def test_genie_parse_matches_native() -> None:
    from netfish import parse
    from netfish.genie_compat import genie_parse

    raw = (FIXTURES_DIR / "iosxe/show_ip_interface_brief/golden_01/input.txt").read_text()
    assert genie_parse("iosxe", "show ip interface brief", raw) == parse(
        os="iosxe", command="show ip interface brief", raw_output=raw)


@needs_genie
def test_genie_version_keys_compatible() -> None:
    from netfish import parse
    from netfish.genie_compat import genie_parse

    raw = (FIXTURES_DIR / "iosxe/show_version/golden_01/input.txt").read_text()
    g = genie_parse("iosxe", "show version", raw)["version"]
    n = parse(os="iosxe", command="show version", raw_output=raw)["version"]
    shared = set(n) - {"os"}  # os: Genie dice "IOS", nosotros "IOS-XE"
    assert {k: g[k] for k in shared} == {k: n[k] for k in shared}


@needs_genie
def test_device_parse_falls_back_to_genie(lab_testbed) -> None:  # type: ignore[no-untyped-def]
    raw = ("Router#show clock\n*10:15:02.123 UTC Mon Dec 7 2026\n")
    data = lab_testbed["R1"].parse("show clock", output=raw)
    assert data["time"].startswith("10:15:02")


def test_genie_absent_raises_clear_error() -> None:
    if genie_available():
        pytest.skip("genie instalado")
    from netfish import ParserNotFoundError
    from netfish.genie_compat import find_genie_parser

    with pytest.raises((ParserNotFoundError, Exception), match="genie"):
        find_genie_parser("iosxe", "show clock")

from __future__ import annotations

from pathlib import Path

import pytest

from netfish import ParserEngine

FIXTURES_DIR = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="session")
def engine() -> ParserEngine:
    return ParserEngine().discover()


EXAMPLES_DIR = Path(__file__).resolve().parent.parent / "examples"
LAB_DIR = EXAMPLES_DIR / "lab"


@pytest.fixture
def lab_testbed():  # type: ignore[no-untyped-def]
    from netfish import load_testbed

    tb = load_testbed(LAB_DIR / "testbed_mock.yaml")
    yield tb
    tb.disconnect()

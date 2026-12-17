"""Genie-derived native parsers (0.3.2).

Selected parsers of Cisco's `genieparser`_ (Apache License 2.0) adapted to run
**stand-alone** on a RAW output::

    from netfish.genie_derived.iosxe.show_lacp import ShowLacpNeighbor
    parsed = ShowLacpNeighbor().parse(raw_output)

They never open a connection, run a command, need a pyATS testbed, Unicon or a
Genie session: Genie's ``MetaParser`` / ``Common`` helpers are replaced by
netfish components (:class:`netfish.base.BaseParser`,
:func:`netfish.normalize.interface_name`) and the original Genie schema is
checked with :mod:`netfish.genie_compat.schema`, so the output keeps Genie's
structure and meaning.

They are a separate parser backend (``genie_native``) in the parser selector,
after the netfish native parsers. Only commands without a working native
parser were adapted (see ``docs/parser-registry.md``). Attribution: ``NOTICE``
and ``LICENSE-genieparser.txt`` in this package; each module header names the
original file, class and revision and lists the modifications.

.. _genieparser: https://github.com/CiscoTestAutomation/genieparser
"""

from __future__ import annotations

from typing import Any

from ._base import GENIEPARSER_COMMIT, GENIEPARSER_URL, GenieDerivedParser

PACKAGE = "netfish.genie_derived"

_engine: Any = None


def get_engine() -> Any:
    """The parser engine of the Genie-derived parsers (separate from the native one)."""
    global _engine
    if _engine is None:
        from ..engine import ParserEngine

        _engine = ParserEngine(packages=(PACKAGE,), load_entry_points=False).discover()
    return _engine


__all__ = ["GENIEPARSER_COMMIT", "GENIEPARSER_URL", "GenieDerivedParser", "get_engine"]

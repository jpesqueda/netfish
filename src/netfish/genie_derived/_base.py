"""Base class of the Genie-derived parsers."""

from __future__ import annotations

from typing import Any, ClassVar

from ..base import BaseParser
from ..exceptions import SchemaValidationError

GENIEPARSER_URL = "https://github.com/CiscoTestAutomation/genieparser"
GENIEPARSER_COMMIT = "909afaccc19c9bcfd02de49d6fafd2e831a9631f"
GENIEPARSER_LICENSE = "Apache-2.0"


class GenieDerivedParser(BaseParser):
    """A parser adapted from genieparser.

    Subclasses declare where the code comes from (``genie_file``,
    ``genie_class``), what was changed (``modifications``), the Genie schema
    (``genie_schema``, written with :mod:`netfish.genie_compat.schema`) and
    the netfish common schema the result maps to (``schema_id``).
    """

    backend: ClassVar[str] = "genie_native"
    genie_file: ClassVar[str] = ""
    genie_class: ClassVar[str] = ""
    genie_commit: ClassVar[str] = GENIEPARSER_COMMIT
    license: ClassVar[str] = GENIEPARSER_LICENSE
    modifications: ClassVar[tuple[str, ...]] = ()
    genie_schema: ClassVar[Any] = None
    schema_id: ClassVar[str | None] = None
    #: hardware the parser was checked against (with a real or synthetic output)
    tested_on: ClassVar[tuple[str, ...]] = ()
    limitations: ClassVar[tuple[str, ...]] = ()

    @classmethod
    def source_url(cls) -> str:
        return f"{GENIEPARSER_URL}/blob/{cls.genie_commit}/{cls.genie_file}"

    @classmethod
    def validate(cls, data: dict[str, Any]) -> dict[str, Any]:
        if cls.genie_schema is None:
            return data
        from ..genie_compat.schema import SchemaError, validate

        try:
            validate(cls.genie_schema, data)
        except SchemaError as exc:
            raise SchemaValidationError(f"{cls.__name__}: {exc}") from exc
        return data

    @classmethod
    def provenance(cls) -> dict[str, Any]:
        return {"source": "genieparser", "file": cls.genie_file, "class": cls.genie_class,
                "commit": cls.genie_commit, "url": cls.source_url(), "license": cls.license,
                "modifications": list(cls.modifications)}

"""Parser intelligence: automatic parser selection and parse outcomes (0.3.1)."""

from .selector import (
    CANDIDATES,
    DEFAULT_ORDER,
    FEATURE_CANDIDATES,
    ParseOutcome,
    ParserSelector,
    get_selector,
    set_parser_order,
)

__all__ = ["CANDIDATES", "DEFAULT_ORDER", "FEATURE_CANDIDATES", "ParseOutcome",
           "ParserSelector", "get_selector", "set_parser_order"]

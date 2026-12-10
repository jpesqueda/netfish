"""Activity reports: JSON, self-contained HTML, Excel (optional) and JUnit XML.

All formats are rendered from one report model (:func:`build_report`), with
secrets masked, so they always tell the same story.
"""

from __future__ import annotations

from .model import FORMATS, build_report, write_reports

__all__ = ["FORMATS", "build_report", "write_reports"]

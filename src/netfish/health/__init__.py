"""Device health assessment (``netfish health``).

Health is computed from a snapshot, live or saved, with transparent rules:

* every check has a category, a severity (critical, major, minor) and a status;
* the score of a device is the weighted share of checks that passed
  (critical 5, major 3, minor 1; PASS counts 1, WARNING 0.5, FAIL and UNKNOWN 0);
* missing data is ``UNKNOWN``: it lowers the coverage and the score, never passes;
* a failed critical check makes the device ``FAIL`` and caps its score at
  :data:`CRITICAL_CAP`, so it cannot be averaged away by other checks;
* checks without a data source for the platform (no parser yet) are
  ``NOT_ASSESSED`` and listed, but neither scored nor counted in the coverage.
"""

from __future__ import annotations

from .engine import (
    CRITICAL_CAP,
    WEIGHTS,
    CheckOutcome,
    DeviceHealth,
    HealthPolicy,
    HealthReport,
    HealthStatus,
    assess,
)

__all__ = ["CRITICAL_CAP", "WEIGHTS", "CheckOutcome", "DeviceHealth", "HealthPolicy",
           "HealthReport", "HealthStatus", "assess"]

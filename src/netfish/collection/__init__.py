"""Collection intelligence (0.3.1): command registry, collection plans, the RAW
cache of a collection cycle, execution statuses and progress events.

Principle: **Collect Once - Parse Once - Learn Once - Reuse Everywhere.**
"""

from .context import CollectionContext, RawRecord
from .plan import CollectionPlan, PlanItem, build_plan
from .progress import ProgressTracker, RichProgress
from .registry import CommandRegistry, CommandSpec, detect_features, get_registry
from .status import CommandStatus, ParseStatus, command_status

__all__ = ["CollectionContext", "CollectionPlan", "CommandRegistry", "CommandSpec",
           "CommandStatus", "ParseStatus", "PlanItem", "ProgressTracker", "RawRecord",
           "RichProgress", "build_plan", "command_status", "detect_features", "get_registry"]

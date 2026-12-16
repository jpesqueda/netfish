"""Netfish Device Discovery Engine: platform detection, identity, cache and inventory export.

::

    from netfish.discovery import Credentials, DiscoveryEngine, Target

    engine = DiscoveryEngine(Credentials("admin", password))
    results = engine.run([Target("192.0.2.10", "192.0.2.10")])

See ``docs/discovery.md``.
"""

from .cache import DiscoveryCache, default_cache_path
from .engine import DiscoveryEngine, default_session_factory
from .export import device_names, inventory_csv, testbed_yaml, write_discovery
from .fingerprint import fingerprint
from .identity import build_identity
from .models import Confidence, DeviceIdentity, DiscoveryResult, DiscoveryStatus
from .platforms import DRIVER_TO_PLATFORM, PLATFORMS, platform_for_driver
from .providers import Credentials, Target

__all__ = [
    "DRIVER_TO_PLATFORM",
    "PLATFORMS",
    "Credentials",
    "DeviceIdentity",
    "DiscoveryCache",
    "DiscoveryEngine",
    "DiscoveryResult",
    "Confidence",
    "DiscoveryStatus",
    "Target",
    "build_identity",
    "default_cache_path",
    "default_session_factory",
    "device_names",
    "fingerprint",
    "inventory_csv",
    "platform_for_driver",
    "testbed_yaml",
    "write_discovery",
]

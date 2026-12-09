"""Antes/después de un cambio con learn() + diff (offline con el testbed mock).

    python examples\\snapshot_diff_example.py
"""

from pathlib import Path

from netfish import compare, load_testbed, take_snapshot

here = Path(__file__).parent / "lab"

antes = take_snapshot(load_testbed(here / "testbed_mock.yaml"),
                      features=["interface", "platform"], commands=["show clock"])
# ... aquí iría el cambio (ventana de mantenimiento) ...
despues = take_snapshot(load_testbed(here / "testbed_mock_after.yaml"),
                        features=["interface", "platform"], commands=["show clock"])

antes.save("snap_antes")
despues.save("snap_despues")

reporte = compare(antes, despues)        # 'uptime' se excluye por defecto en platform
print(reporte)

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

antes.save("snap_antes", overwrite=True)
despues.save("snap_despues", overwrite=True)

reporte = compare(antes, despues)        # 'uptime' se excluye por defecto en platform
print(reporte)
# SW1 has no recorded "show clock": it is reported as an issue, so the status is PARTIAL
print("status:", reporte.status, "exit code:", int(reporte.exit_code))

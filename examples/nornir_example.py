"""Ejemplo: ejecutar parsers en paralelo sobre un inventario Nornir.

    pip install "netfish[nornir]"
    python examples\\nornir_example.py
"""

from nornir import InitNornir
from nornir.core.filter import F

from netfish.connectors.nornir_tasks import parse_command

nr = InitNornir(config_file="config.yaml")  # inventario SimpleInventory
iosxe = nr.filter(F(platform="cisco_xe"))

results = iosxe.run(task=parse_command, command="show ip interface brief")
for host, multi in results.items():
    parsed = multi[0].result
    print(host, {k: v["status"] for k, v in parsed["interface"].items()})

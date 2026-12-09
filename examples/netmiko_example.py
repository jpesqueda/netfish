"""Ejemplo: conectar con Netmiko y parsear con netfish (Windows nativo).

    pip install "netfish[netmiko]"
    python examples\\netmiko_example.py
"""

import json
import os

from netmiko import ConnectHandler

from netfish.connectors import send_and_parse

device = {
    "device_type": "cisco_xe",
    "host": "192.0.2.10",
    "username": os.environ.get("NET_USER", "admin"),
    "password": os.environ["NET_PASS"],  # nunca hardcodear credenciales
}

with ConnectHandler(**device) as conn:
    data = send_and_parse(conn, "show ip interface brief")

print(json.dumps(data, indent=2))
down = [name for name, i in data["interface"].items() if i["status"] != "up"]
print("Interfaces caídas:", down)

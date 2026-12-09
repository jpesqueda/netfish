"""Uso básico de testbed + device con equipos reales.

    $env:NET_USER = "admin"; py -m keyring set winnet admin
    python examples\\device_example.py
"""

import json

from netfish import load_testbed

tb = load_testbed("examples/testbed_real.yaml")
r1 = tb["R1"]

with r1:                                              # connect() / disconnect()
    print(r1.execute("show clock"))
    data = r1.parse("show ip interface brief")        # parser nativo
    print(json.dumps(data, indent=2))
    inv = r1.parse("show inventory")                  # sin parser nativo -> Genie (si está)
    plat = r1.learn("platform")
    print(plat.info)
    r1.configure("""
        interface Loopback99
         description creado por netfish
    """)

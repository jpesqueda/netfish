"""Sesión con estados sin red: enable, diálogos, reload y switchover sobre el mock simulado.

    py examples\\session_example.py
"""

from netfish import load_testbed

TB = """
devices:
  R1:
    os: iosxe
    connections:
      cli:
        protocol: mock
        settings:
          outputs: {show clock: "*10:00:00.000 UTC Wed Dec 9 2026"}
          simulate: {enable_password: "%ENV{NF_DEMO_EN:cisco}", boot_time: 1}
      ha:
        protocol: mock
        settings:
          outputs: {show clock: "*10:00:00.000 UTC Wed Dec 9 2026"}
          simulate: {start_state: enable, console: true, boot_time: 1}
        a: {protocol: mock}
        b: {protocol: mock}
"""

tb = load_testbed(TB)
r1 = tb["R1"]

r1.connect()
print("estado:", r1.state)                      # enable (entró con la contraseña)
print(r1.execute("show clock"))
r1.execute("clear counters", reply={r"\[confirm\]": "y"})
r1.configure(["interface Loopback0", "description netfish"])
r1.reload(reconnect_interval=0.5)               # responde "Save?" y "[confirm]" y reconecta
print("tras reload:", r1.state)
r1.disconnect()

r1.connect(via="ha")
print("roles:", r1.roles)
print("switchover:", r1.switchover(poll=0.2))
r1.disconnect()

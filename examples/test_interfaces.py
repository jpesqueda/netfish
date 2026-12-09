"""Script de pruebas para el runner de netfish.

    netfish run examples\\test_interfaces.py -t examples\\lab\\testbed_mock.yaml --html reporte.html
"""

import logging

from netfish.runner import CommonCleanup, CommonSetup, Testcase, cleanup, loop, setup, test

log = logging.getLogger(__name__)


class Conectar(CommonSetup):
    @setup
    def conectar_equipos(self, testbed):
        results = testbed.connect()
        caidos = {n: str(r) for n, r in results.items() if isinstance(r, Exception)}
        if caidos:
            self.failed(f"No se pudo conectar: {caidos}")
        # Lo que se guarde en self.parameters queda disponible para los testcases.
        self.parameters["routers"] = [d.name for d in testbed.filter(type="router")]


@loop(device=["R1"])
class InterfacesOperativas(Testcase):
    @setup
    def aprender(self, testbed, device):
        self.intf = testbed[device].learn("interface")
        log.info("%s: %d interfaces aprendidas", device, len(self.intf.info))

    @test
    def habilitadas_estan_up(self, steps):
        for name, data in self.intf.info.items():
            with steps.start(name, continue_=True) as step:
                if not data["enabled"]:
                    step.skipped("deshabilitada administrativamente")
                if data["line_protocol"] != "up":
                    step.failed(f"line protocol {data['line_protocol']}")

    @test
    def loopback0_tiene_ip(self):
        assert self.intf.info["Loopback0"]["ipv4"], "Loopback0 sin IP"


class VersionSoftware(Testcase):
    @test
    def version_minima(self, testbed):
        plat = testbed["R1"].learn("platform").info
        major = int(plat["version"].split(".")[0])
        if major < 17:
            self.failed(f"R1 corre {plat['version']}, se requiere 17.x")
        self.passed(f"R1 corre {plat['version']}")


class Desconectar(CommonCleanup):
    @cleanup
    def desconectar(self, testbed):
        testbed.disconnect()

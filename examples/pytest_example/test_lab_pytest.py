"""Las mismas pruebas con pytest y el plugin de netfish.

    pytest examples\\pytest_example --testbed examples\\lab\\testbed_mock.yaml ^
        --junitxml=reporte.xml
"""

import pytest


@pytest.mark.nf_devices("R1")
def test_interfaces_habilitadas_up(nf_device):
    intf = nf_device.learn("interface").info
    caidas = [n for n, i in intf.items() if i["enabled"] and i["line_protocol"] != "up"]
    assert not caidas, f"Interfaces habilitadas caídas: {caidas}"


def test_version_eos(connect):
    plat = connect("SW1").learn("platform").info
    assert plat["version"].startswith("4.")

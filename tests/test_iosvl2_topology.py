# ruff: noqa: E501
"""Regression tests with synthetic IOSvL2 output and neutral hostnames."""
from netfish.discovery.identity import build_identity
from netfish.ops.platform import Platform
from netfish.topology.build import build_topology
from netfish.topology.layout import choose
from netfish.topology.models import LinkStatus
from netfish.topology.synthetic import Lab


def version(hostname: str, serial: str, image: str = "vios_l2") -> str:
    return f"""Cisco IOS Software, {image} Software ({image}-ADVENTERPRISEK9-M), Experimental Version 15.2(20200101:000000) [synthetic]
{hostname} uptime is 12 minutes
System image file is "flash0:/{image}-adventerprisek9-m"
Cisco IOSv () processor (revision 1.0) with 935161K/111616K bytes of memory.
Processor board ID {serial}
"""


def test_iosvl2_experimental_version_and_discovery_identity(engine):
    raw = version("NodeA", "SYNTHETIC1")
    parsed = engine.parse("ios", "show version", raw)["version"]
    assert parsed["version"] == "15.2(20200101:000000)"
    assert parsed["hostname"] == "NodeA"
    assert parsed["chassis"] == "IOSvL2"
    assert parsed["chassis_sn"] == "SYNTHETIC1"
    assert parsed["main_mem"] == "935161"
    assert "processor_type" not in parsed
    identity = build_identity("ios", {"show version": raw}, host="192.0.2.1")
    assert identity.hostname == "NodeA"
    assert identity.model == "IOSvL2"


def test_iosv_router_is_not_mislabeled_as_iosvl2(engine):
    raw = version("NodeR", "SYNTHETIC2", "vios").replace("Experimental Version", "Version")
    parsed = engine.parse("ios", "show version", raw)["version"]
    assert parsed["chassis"] == "IOSv"
    assert parsed["hostname"] == "NodeR"


def test_ip_seeds_reconcile_with_cdp_and_detect_empty_access_layer(engine):
    lab = Lab()
    for i, name in enumerate("ABCDE", 1):
        lab.device(f"Node{name}", "IOSvL2", os="ios", mgmt=f"192.0.2.{i}")
    lab.link("NodeA", "GigabitEthernet0/1", "NodeB", "GigabitEthernet0/1", mode="routed")
    for core in "AB":
        for dist in "CD":
            lab.link(f"Node{core}", f"GigabitEthernet0/{ord(dist)-65}",
                     f"Node{dist}", f"GigabitEthernet0/{ord(core)-64}", mode="routed")
    for i, dist in enumerate("CD", 1):
        for j in range(2):
            lab.link("NodeE", f"GigabitEthernet0/{2*i+j}",
                     f"Node{dist}", f"GigabitEthernet1/{j}",
                     po=(f"Port-channel{i}", "Port-channel5"))
    lab.link("NodeA", "GigabitEthernet1/0", "NodeR", "GigabitEthernet0/0",
             report=(True, False), mode="routed")
    # No real client is attached to NodeE: only a management SVI and trunks.
    edge = lab.devices["NodeE"]["features"]["interface_detail"]
    edge["Vlan99"] = edge.pop("GigabitEthernet0/0")
    # Use CDP's interface IP (not the management seed) and generic platform
    # for at least one neighbor, just as virtual IOS advertises.
    for device in lab.devices.values():
        for entry in device["features"]["cdp"].values():
            host = entry["device_id"].split(".")[0]
            if host in lab.devices:
                iface = lab.devices[host]["features"]["interface_detail"][entry["remote_interface"]]
                if iface.get("ipv4"):
                    entry["management_addresses"] = entry["entry_addresses"] = [
                        iface["ipv4"].split("/")[0]]
                entry["platform"] = "Cisco"
            else:
                entry["platform"], entry["capabilities"] = "Cisco", ["Router"]
    inputs = lab.inputs()
    for i, dev in enumerate(inputs, 1):
        raw = version(dev.name, f"SYN{i:06d}")
        parsed = engine.parse("ios", "show version", raw)
        dev.features["platform"] = Platform().build_ios({"show version": parsed})
        dev.name = dev.identity["management_ip"]
    topo = build_topology(inputs)
    assert len(topo.nodes) == 6
    assert not topo.identity_conflicts
    assert topo.summary()["links_by_status"] == {"CONFIRMED": 9, "UNVERIFIED": 1}
    assert {node.hostname: node.role for node in topo.nodes.values()} == {
        "NodeA": "core", "NodeB": "core", "NodeC": "distribution",
        "NodeD": "distribution", "NodeE": "access", "NodeR": "wan-router"}
    assert topo.nodes["192.0.2.5"].device_type == "switch"
    bundles = [link for link in topo.logical_links() if link.kind == "port-channel"]
    assert len(bundles) == 2
    assert all(len(link.members) == 2 and link.status is LinkStatus.CONFIRMED for link in bundles)
    assert choose(topo) == "hierarchical"

"""Synthetic topologies (0.3.2) for tests, benchmarks and demos.

These are **synthetic** evidence (the parsed models a collection would
produce), not captures of real devices: results obtained with them say nothing
about real hardware. :func:`scenario` builds the named scenarios of the test
plan and :func:`campus` builds campus networks of any size (benchmarks).
"""

from __future__ import annotations

import ipaddress
from collections.abc import Callable, Mapping
from typing import Any

from .build import DeviceInput

_SHORT = {"TenGigabitEthernet": "Te", "GigabitEthernet": "Gi", "Port-channel": "Po",
          "FortyGigabitEthernet": "Fo", "HundredGigE": "Hu", "Ethernet": "Eth"}
_CAPS = {"switch": ["Router", "Switch", "IGMP"], "router": ["Router"],
         "firewall": ["Router"], "ap": ["Trans-Bridge"]}


def _short(name: str) -> str:
    for full, abbr in _SHORT.items():
        if name.startswith(full):
            return abbr + name[len(full):]
    return name


class Lab:
    """Small builder of synthetic devices and links."""

    def __init__(self) -> None:
        self.devices: dict[str, dict[str, Any]] = {}
        self._ip = 0
        self._p2p = ipaddress.IPv4Network("172.16.0.0/16").subnets(new_prefix=30)

    def device(self, name: str, model: str, *, kind: str = "switch", os: str = "iosxe",
               mgmt: str | None = None, collected: bool = True, site: str | None = None,
               stack: int = 0, version: str = "17.9.4a") -> Lab:
        self._ip += 1
        mgmt = mgmt or f"10.255.{self._ip // 250}.{self._ip % 250 + 1}"
        feats: dict[str, Any] = {
            "platform": {"os": "IOS-XE", "version": version, "model": model,
                         "serial": f"SYN{self._ip:06d}", "hostname": name},
            "cdp": {}, "interface_status": {}, "interface_detail": {}, "trunk": {},
            "etherchannel": {}, "ospf": {}, "stp": {"interfaces": {}}}
        if stack:
            feats["stack"] = {"members": {str(i): {"role": "Active" if i == 1 else "Standby"
                                                   if i == 2 else "Member", "state": "Ready"}
                                          for i in range(1, stack + 1)}}
        feats["interface_detail"]["GigabitEthernet0/0"] = {
            "enabled": True, "oper_status": "up", "mtu": 1500, "ipv4": f"{mgmt}/24"}
        self.devices[name] = {"model": model, "kind": kind, "os": os, "mgmt": mgmt,
                              "collected": collected, "site": site, "features": feats}
        return self

    # ------------------------------------------------------------------ #
    def _port(self, dev: str, ifn: str, *, up: bool, speed: int, mode: str, native: int,
              allowed: str, mtu: int, ipv4: str | None, descr: str, po: str | None,
              bundled: bool, stp: str | None, duplex: str = "full") -> None:
        f = self.devices[dev]["features"]
        short = _short(ifn)
        f["interface_status"][short] = {
            "name": descr, "status": "connected" if up else "notconnect",
            "vlan": "routed" if mode == "routed" else "trunk" if mode == "trunk" else "10",
            "duplex": duplex if up else "auto",
            "speed": (f"{speed // 1000}G" if speed >= 1000 else str(speed)) if up else "auto",
            "type": "SFP-10GBase-SR"}
        f["interface_detail"][ifn] = {
            "enabled": True, "oper_status": "up" if up else "down", "description": descr,
            "mtu": mtu, "bandwidth_kbps": speed * 1000, "duplex": f"{duplex}-duplex",
            **({"ipv4": ipv4} if ipv4 else {})}
        if stp:
            f["stp"]["interfaces"][ifn] = {"state": stp}
        target = po or ifn
        if mode == "trunk":
            f["trunk"][_short(target)] = {"native_vlan": str(native), "vlans_allowed": allowed,
                                          "vlans_forwarding": allowed}
        if po:
            ec = f["etherchannel"].setdefault(_short(po), {
                "group": int("".join(c for c in po if c.isdigit()) or 1), "flags": "SU",
                "protocol": "LACP", "layer": "L2" if mode != "routed" else "L3",
                "status": "up", "members": {}})
            ec["members"][short] = {"flags": "P" if bundled and up else "D" if not up else "s",
                                    "bundled": bool(bundled and up)}
            if not any(m["bundled"] for m in ec["members"].values()):
                ec["flags"], ec["status"] = "SD", "down"
            else:
                ec["flags"], ec["status"] = "SU", "up"

    def link(self, a: str, ai: str, b: str, bi: str, *, up: bool = True, speed: int = 10000,
             mode: str = "trunk", native: int | tuple[int, int] = 1,
             allowed: str | tuple[str, str] = "10,20,30", mtu: int | tuple[int, int] = 1500,
             po: tuple[str | None, str | None] = (None, None),
             bundled: tuple[bool, bool] = (True, True), report: tuple[bool, bool] = (True, True),
             stp: tuple[str | None, str | None] = (None, None),
             duplex: tuple[str, str] = ("full", "full"), ospf: bool = False) -> Lab:
        def pair(v: Any) -> tuple[Any, Any]:
            return v if isinstance(v, tuple) else (v, v)

        nat, allw, mtus = pair(native), pair(allowed), pair(mtu)
        ips: tuple[str | None, str | None] = (None, None)
        if mode == "routed":
            net = next(self._p2p)
            h = list(net.hosts())
            ips = (f"{h[0]}/30", f"{h[1]}/30")
        ends = ((a, ai, b, bi), (b, bi, a, ai))
        for k, (dev, ifn, peer, pifn) in enumerate(ends):
            if dev not in self.devices or not self.devices[dev]["collected"]:
                continue
            self._port(dev, ifn, up=up, speed=speed, mode=mode, native=nat[k], allowed=allw[k],
                       mtu=mtus[k], ipv4=ips[k], descr=f"to {peer} {_short(pifn)}", po=po[k],
                       bundled=bundled[k], stp=stp[k], duplex=duplex[k])
            if report[k] and up:
                pdev = self.devices.get(peer) or {"model": "C9300-48P", "kind": "switch",
                                                  "mgmt": None}
                f = self.devices[dev]["features"]
                f["cdp"][str(len(f["cdp"]) + 1)] = {
                    "device_id": f"{peer}.example.net",
                    "management_addresses": [pdev["mgmt"]] if pdev.get("mgmt") else [],
                    "entry_addresses": [pdev["mgmt"]] if pdev.get("mgmt") else [],
                    "platform": f"cisco {pdev['model']}",
                    "capabilities": _CAPS.get(pdev["kind"], ["Switch"]),
                    "local_interface": ifn, "remote_interface": pifn,
                    "native_vlan": str(nat[1 - k]) if mode == "trunk" else None,
                    "duplex": duplex[1 - k]}
            if ospf and mode == "routed" and up:
                peer_ip = ips[1 - k]
                assert peer_ip is not None
                f = self.devices[dev]["features"]
                vrf = f["ospf"].setdefault("default", {"interfaces": {}})
                vrf["interfaces"].setdefault(ifn, {"neighbors": {}})["neighbors"][
                    peer_ip.split("/")[0]] = {"state": "FULL/  -", "role": "-",
                                              "address": peer_ip.split("/")[0]}
        return self

    def access_ports(self, dev: str, count: int, *, slot: str = "GigabitEthernet1/0/") -> Lab:
        for i in range(1, count + 1):
            self._port(dev, f"{slot}{i}", up=i % 3 != 0, speed=1000, mode="access", native=1,
                       allowed="", mtu=1500, ipv4=None, descr=f"user-{i}", po=None,
                       bundled=False, stp=None)
        return self

    def neighbor(self, dev: str, ifn: str, name: str, *, platform: str | None = None,
                 caps: list[str] | None = None, mgmt: str | None = None,
                 port: str = "Port 1", description: str | None = None) -> Lab:
        """A device only heard by ``dev``: over CDP, or LLDP when ``description`` is given."""
        f = self.devices[dev]["features"]
        self._port(dev, ifn, up=True, speed=1000, mode="access", native=1, allowed="", mtu=1500,
                   ipv4=None, descr="", po=None, bundled=False, stp=None)
        addrs = [mgmt] if mgmt else []
        if platform is not None:
            f["cdp"][str(len(f["cdp"]) + 1)] = {
                "device_id": name, "management_addresses": addrs, "entry_addresses": addrs,
                "platform": platform, "capabilities": caps or ["Host"], "local_interface": ifn,
                "remote_interface": port}
        else:
            lldp = f.setdefault("lldp", {})
            lldp[str(len(lldp) + 1)] = {
                "system_name": name, "management_addresses": addrs, "port_id": port,
                "system_description": description, "enabled_capabilities": caps or [],
                "local_interface": ifn}
        return self

    def inputs(self) -> list[DeviceInput]:
        out = []
        for name, d in self.devices.items():
            feats = {k: v for k, v in d["features"].items() if v} if d["collected"] else {}
            out.append(DeviceInput(name=name, os=d["os"], collected=d["collected"],
                                   identity={"management_ip": d["mgmt"], "platform": d["os"]},
                                   features=feats, site=d["site"],
                                   error=None if d["collected"] else "connection timed out"))
        return out


# --------------------------------------------------------------------------- #
def _dual_po(lab: Lab, acc: str, d1: str, d2: str, n: int, **kw: Any) -> None:
    """Access switch with one LACP port-channel per distribution switch."""
    lab.link(acc, "TenGigabitEthernet1/1/1", d1, f"TenGigabitEthernet1/0/{n}",
             po=("Port-channel1", f"Port-channel{n}"), **kw.get("first", {}))
    lab.link(acc, "TenGigabitEthernet2/1/1", d2, f"TenGigabitEthernet1/0/{n}",
             po=("Port-channel2", f"Port-channel{n}"), **kw.get("second", {}))


def campus(n_access: int = 4, *, dist_pairs: int = 1, cores: int = 2, access_ports: int = 4,
           site: str | None = None, prefix: str = "") -> Lab:
    """Core / distribution / access campus: every access switch dual-homed."""
    lab = Lab()
    core = [f"{prefix}CORE{i + 1}" for i in range(cores)]
    for c in core:
        lab.device(c, "C9500-48Y4C", site=site)
    if cores == 2:
        lab.link(core[0], "HundredGigE1/0/49", core[1], "HundredGigE1/0/49", mode="routed",
                 speed=100000, ospf=True)
    per_pair = max(1, -(-n_access // max(dist_pairs, 1)))
    a = 0
    for p in range(dist_pairs):
        d1, d2 = f"{prefix}DIST{2 * p + 1}", f"{prefix}DIST{2 * p + 2}"
        lab.device(d1, "C9500-24Y4C", site=site).device(d2, "C9500-24Y4C", site=site)
        for j, c in enumerate(core):
            lab.link(d1, f"FortyGigabitEthernet1/1/{j + 1}", c,
                     f"FortyGigabitEthernet1/0/{2 * p + 1}", mode="routed", speed=40000,
                     ospf=True)
            lab.link(d2, f"FortyGigabitEthernet1/1/{j + 1}", c,
                     f"FortyGigabitEthernet1/0/{2 * p + 2}", mode="routed", speed=40000,
                     ospf=True)
        for _ in range(per_pair):
            if a >= n_access:
                break
            a += 1
            acc = f"{prefix}ACC{a}"
            lab.device(acc, "C9300-48P", site=site, stack=2)
            _dual_po(lab, acc, d1, d2, (a - 1) % per_pair + 1)
            lab.access_ports(acc, max(access_ports, 1))
    return lab


#: devices of :func:`enterprise` per category at scale 1 (500 devices)
ENTERPRISE = {"switch": 100, "router": 10, "firewall": 5, "access-point": 150, "ip-phone": 200,
              "wireless-controller": 5, "load-balancer": 5, "server": 15, "unknown": 10}


def enterprise(scale: float = 1.0, *, wireless: int = 0, phones: int = 0) -> Lab:
    """Synthetic campus with endpoints: 500 devices at ``scale`` 1 (see ENTERPRISE).

    ``wireless`` / ``phones`` add that many access points and phones, to simulate a later
    discovery. Only the switches are "collected"; the rest is what CDP/LLDP would tell.
    """
    want = {k: max(1, round(v * scale)) for k, v in ENTERPRISE.items()}
    lab = Lab()
    n_sw = max(want["switch"], 5)
    n_dist = max(2, 2 * round(n_sw / 25))
    core = ["CORE-01", "CORE-02"]
    dist = [f"DIST-{i + 1:02d}" for i in range(n_dist)]
    access = [f"ACC-{i + 1:03d}" for i in range(n_sw - 2 - n_dist)]
    acc_models = ("C9300-48P", "C9300-24U", "WS-C2960X-48FPD-L", "C9200L-48P-4G")
    for c in core:
        lab.device(c, "C9500-48Y4C")
    for d in dist:
        lab.device(d, "C9407R")
    lab.link(core[0], "HundredGigE1/0/49", core[1], "HundredGigE1/0/49", mode="routed",
             speed=100000, ospf=True)
    for i, d in enumerate(dist):
        for j, c in enumerate(core):
            lab.link(d, f"FortyGigabitEthernet1/1/{j + 1}", c,
                     f"FortyGigabitEthernet1/0/{i + 1}", mode="routed", speed=40000, ospf=True)
    for i, a in enumerate(access):
        lab.device(a, acc_models[i % 4], os="ios" if i % 4 == 2 else "iosxe")
        pair = 2 * (i % (n_dist // 2))
        for j in (0, 1):
            lab.link(a, f"TenGigabitEthernet1/1/{j + 1}", dist[pair + j],
                     f"TenGigabitEthernet1/0/{i + 1}")
    port: dict[str, int] = {}
    count = 0

    def attach(host: str, name: str, **kw: Any) -> None:
        nonlocal count
        count += 1
        port[host] = port.get(host, 0) + 1
        lab.neighbor(host, f"GigabitEthernet1/0/{port[host]}", name, mgmt=kw.pop("mgmt", None)
                     or f"10.{20 + count // 62500}.{count // 250 % 250}.{count % 250 + 1}", **kw)

    for i in range(want["router"]):
        attach(core[i % 2], f"WAN-RTR-{i + 1:02d}", platform="cisco ISR4451-X/K9",
               caps=["Router"], port="GigabitEthernet0/0/0")
    for i in range(want["firewall"]):
        attach(core[i % 2], f"FW-{i + 1:02d}", caps=["B", "R"], port="port1",
               description="FortiGate-600E v7.2.5")
    for i in range(want["wireless-controller"]):
        attach(core[i % 2], f"WLC-{i + 1:02d}", platform="cisco C9800-40-K9",
               caps=["Router", "Switch"], port="TenGigabitEthernet0/0/0")
    for i in range(want["load-balancer"]):
        attach(core[i % 2], f"LB-{i + 1:02d}", caps=["B"], port="1.1",
               description="BIG-IP i5800 : Linux 3.10")
    for i in range(want["server"]):
        attach(dist[i % n_dist], f"SRV-{i + 1:02d}", caps=["S"], port="eno1",
               description="Ubuntu 22.04.3 LTS Linux 5.15.0")
    for i in range(want["unknown"]):
        attach(access[i % len(access)], f"NODE-{i + 1:02d}", caps=["S"], port="eth0",
               description="")
    for i in range(want["access-point"] + wireless):
        attach(access[i % len(access)], f"AP-{i + 1:03d}", platform="cisco C9120AXI-B",
               caps=["Router", "Trans-Bridge"], port="GigabitEthernet0")
    for i in range(want["ip-phone"] + phones):
        attach(access[(i * 7) % len(access)], f"SEP00AA{i:08X}", caps=["Host", "Phone"],
               platform=f"Cisco IP Phone {'8845' if i % 5 < 3 else '7841'}")
    return lab


def _cda() -> Lab:
    return campus(4, dist_pairs=2)


def _dual_homed() -> Lab:
    return campus(1, cores=0)


def _stack() -> Lab:
    lab = Lab().device("DIST1", "C9500-24Y4C").device("ACC1", "C9300-48P", stack=4)
    lab.link("ACC1", "TenGigabitEthernet1/1/1", "DIST1", "TenGigabitEthernet1/0/1",
             po=("Port-channel1", "Port-channel1"))
    lab.link("ACC1", "TenGigabitEthernet4/1/1", "DIST1", "TenGigabitEthernet1/0/2",
             po=("Port-channel1", "Port-channel1"))
    lab.access_ports("ACC1", 4)
    return lab


def _multi_member() -> Lab:
    lab = Lab().device("DIST1", "C9500-24Y4C").device("ACC1", "C9300-48P", stack=2)
    for i in range(1, 5):
        lab.link("ACC1", f"TenGigabitEthernet1/1/{i}", "DIST1", f"TenGigabitEthernet1/0/{i}",
                 po=("Port-channel1", "Port-channel1"))
    lab.access_ports("ACC1", 4)
    return lab


def _failed_uplink() -> Lab:
    lab = Lab().device("DIST1", "C9500-24Y4C").device("DIST2", "C9500-24Y4C") \
        .device("ACC1", "C9300-48P")
    lab.link("ACC1", "TenGigabitEthernet1/1/1", "DIST1", "TenGigabitEthernet1/0/1")
    lab.link("ACC1", "TenGigabitEthernet1/1/2", "DIST2", "TenGigabitEthernet1/0/1", up=False)
    lab.access_ports("ACC1", 4)
    return lab


def _degraded() -> Lab:
    lab = Lab().device("DIST1", "C9500-24Y4C").device("ACC1", "C9300-48P")
    lab.link("ACC1", "TenGigabitEthernet1/1/1", "DIST1", "TenGigabitEthernet1/0/1",
             po=("Port-channel1", "Port-channel1"))
    lab.link("ACC1", "TenGigabitEthernet1/1/2", "DIST1", "TenGigabitEthernet1/0/2",
             po=("Port-channel1", "Port-channel1"), up=False)
    lab.access_ports("ACC1", 4)
    return lab


def _stp_blocking() -> Lab:
    lab = Lab().device("DIST1", "C9500-24Y4C").device("DIST2", "C9500-24Y4C") \
        .device("ACC1", "C9300-48P")
    lab.link("DIST1", "TenGigabitEthernet1/0/48", "DIST2", "TenGigabitEthernet1/0/48")
    lab.link("ACC1", "TenGigabitEthernet1/1/1", "DIST1", "TenGigabitEthernet1/0/1",
             stp=("forwarding", "forwarding"))
    lab.link("ACC1", "TenGigabitEthernet1/1/2", "DIST2", "TenGigabitEthernet1/0/1",
             stp=("blocking", "forwarding"))
    lab.access_ports("ACC1", 4)
    return lab


def _vlan_mismatch() -> Lab:
    lab = Lab().device("DIST1", "C9500-24Y4C").device("ACC1", "C9300-48P")
    lab.link("ACC1", "TenGigabitEthernet1/1/1", "DIST1", "TenGigabitEthernet1/0/1",
             native=(1, 99), allowed=("10,20,30", "10,20"))
    lab.access_ports("ACC1", 4)
    return lab


def _mtu_mismatch() -> Lab:
    lab = Lab().device("DIST1", "C9500-24Y4C").device("ACC1", "C9300-48P")
    lab.link("ACC1", "TenGigabitEthernet1/1/1", "DIST1", "TenGigabitEthernet1/0/1",
             mtu=(9198, 1500))
    lab.access_ports("ACC1", 4)
    return lab


def _incomplete() -> Lab:
    lab = campus(2)
    lab.devices["DIST2"]["collected"] = False
    for d in lab.devices.values():  # a device that was not collected reports nothing
        if not d["collected"]:
            d["features"] = {}
    return lab


def _spine_leaf() -> Lab:
    lab = Lab()
    spines = ["SPINE1", "SPINE2"]
    for s in spines:
        lab.device(s, "N9K-C9364C", os="nxos")
    for i in range(1, 5):
        leaf = f"LEAF{i}"
        lab.device(leaf, "N9K-C93180YC-FX", os="nxos")
        for j, s in enumerate(spines):
            lab.link(leaf, f"Ethernet1/{49 + j}", s, f"Ethernet1/{i}", mode="routed",
                     speed=100000, ospf=True)
    lab.device("FW1", "FPR-2130", kind="firewall", os="ftd")
    lab.link("LEAF4", "Ethernet1/1", "FW1", "Ethernet1/1", mode="routed", report=(True, False))
    return lab


SCENARIOS: Mapping[str, Callable[[], Lab]] = {
    "campus": lambda: campus(4), "cda": _cda, "dual-homed": _dual_homed, "stack": _stack,
    "multi-member-po": _multi_member, "failed-uplink": _failed_uplink,
    "degraded-redundancy": _degraded, "stp-blocking": _stp_blocking,
    "trunk-vlan-mismatch": _vlan_mismatch, "mtu-mismatch": _mtu_mismatch,
    "incomplete-discovery": _incomplete, "spine-leaf": _spine_leaf,
}


def scenario(name: str) -> list[DeviceInput]:
    try:
        return SCENARIOS[name]().inputs()
    except KeyError:
        raise ValueError(f"unknown scenario {name!r}; use {', '.join(SCENARIOS)}") from None


def sized(n_devices: int, *, access_ports: int = 4) -> list[DeviceInput]:
    """About ``n_devices`` devices: 2 cores, a distribution pair per 20 access switches."""
    n_access = max(1, round((n_devices - 2) * 20 / 22))
    pairs = max(1, -(-n_access // 20))
    return campus(n_access, dist_pairs=pairs, access_ports=access_ports).inputs()


__all__ = ["ENTERPRISE", "SCENARIOS", "Lab", "campus", "enterprise", "scenario", "sized"]

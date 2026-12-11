"""Cisco NX-OS: ``show ip route [vrf all]``.

::

    IP Route Table for VRF "default"
    2.2.2.2/32, ubest/mbest: 2/0
        *via 10.0.0.2, Eth1/1, [110/41], 01:02:03, ospf-1, intra
    10.0.0.0/24, ubest/mbest: 1/0, attached
        *via 10.0.0.1, Eth1/1, [0/0], 3d01h, direct
    172.16.0.0/16, ubest/mbest: 1/0
        *via 10.0.0.2, [20/0], 00:45:10, bgp-65001, external, tag 65002
"""

from __future__ import annotations

import re
from typing import Any

from ...base import BaseParser
from ._common import intf_name

_VRF = re.compile(r'^IP Route Table for VRF "(?P<vrf>[^"]+)"', re.IGNORECASE)
_PREFIX = re.compile(r"^(?P<prefix>[0-9.]+/\d+),\s+ubest/mbest:\s+(?P<ubest>\d+)/(?P<mbest>\d+)"
                     r"(?P<attached>,\s*attached)?")
_VIA = re.compile(r"^(?P<best>\*)?via\s+(?P<nh>[^,\s%]+)(?:%(?P<nhvrf>[^,\s]+))?,\s*"
                  r"(?:(?P<intf>[A-Za-z][^,\s\[]*),\s*)?\[(?P<pref>\d+)/(?P<metric>\d+)\],\s*"
                  r"(?P<age>[^,]+),\s*(?P<proto>[^,\s]+)(?:,\s*(?P<rest>.*))?$")
_TAG = re.compile(r"\btag\s+(\d+)")


class ShowIpRoute(BaseParser):
    os = ("nxos",)
    commands = ("show ip route", "show ip route vrf {vrf}")

    def cli(self, output: str, **kwargs: Any) -> dict[str, Any]:
        vrfs: dict[str, Any] = {}
        routes: dict[str, Any] | None = None
        route: dict[str, Any] | None = None
        vrf = "default"
        for line in output.splitlines():
            line = line.strip()
            m = _VRF.match(line)
            if m:
                vrf = m["vrf"]
                routes = vrfs.setdefault(vrf, {"address_family": {"ipv4": {"routes": {}}}})[
                    "address_family"]["ipv4"]["routes"]
                continue
            m = _PREFIX.match(line)
            if m:
                if routes is None:  # no VRF header (single-VRF output)
                    routes = vrfs.setdefault(vrf, {"address_family": {"ipv4": {"routes": {}}}})[
                        "address_family"]["ipv4"]["routes"]
                route = routes[m["prefix"]] = {
                    "route": m["prefix"], "ubest": int(m["ubest"]), "mbest": int(m["mbest"]),
                    "active": True, "next_hop": {"next_hop_list": {}}}
                if m["attached"]:
                    route["attached"] = True
                continue
            m = _VIA.match(line)
            if not m or route is None:
                continue
            proto, _, pid = m["proto"].partition("-")
            hops = route["next_hop"]["next_hop_list"]
            hop: dict[str, Any] = {
                "index": len(hops) + 1, "next_hop": m["nh"], "route_preference": int(m["pref"]),
                "metric": int(m["metric"]), "source_protocol": proto, "updated": m["age"].strip(),
                "best_ucast_nexthop": bool(m["best"])}
            if m["intf"]:
                hop["outgoing_interface"] = intf_name(m["intf"])
            if m["nhvrf"]:
                hop["next_hop_vrf"] = m["nhvrf"]
            hops[str(hop["index"])] = hop
            route.setdefault("source_protocol", proto)
            route.setdefault("route_preference", int(m["pref"]))
            route.setdefault("metric", int(m["metric"]))
            if pid:
                route.setdefault("process_id", pid)
            rest = m["rest"] or ""
            status = rest.split(",")[0].strip()
            if status and not status.startswith("tag"):
                route.setdefault("source_protocol_status", status)
            tag = _TAG.search(rest)
            if tag:
                route.setdefault("tag", int(tag.group(1)))
        return {"vrf": vrfs} if vrfs else {}

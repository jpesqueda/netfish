"""Cross-device assurance (0.3.2): both ends of every link, redundancy and risks.

Statuses (:class:`netfish.semantic.SemanticStatus` values): ``PASS``, ``WARNING``,
``FAIL``, ``UNVERIFIED`` (an end or a value is not in the evidence: never PASS),
``NOT_APPLICABLE``. Defaults are conservative:

* most mismatches (speed, duplex, MTU, native VLAN, allowed VLANs, trunk/access
  mode, link down, member not bundled, one-sided routing adjacency) are
  ``WARNING`` - not every link must have identical settings, so the rules file
  can lower, raise or disable each check;
* ``FAIL`` by default only for a port-channel configured on one end only, a
  routed link whose ends are in different subnets, two HSRP/VRRP actives in a
  group, a port-channel with no active member, and a device that lost every
  uplink (connectivity lost);
* graph risks (articulation points, bridges, isolated devices, single-homed
  switches) are reported as *possible* risks (``INFO``) and do not change the
  status unless the rules ask for it (``risks: {status: WARNING}``).

Rules file (``--rules topology_rules.yaml``), every key optional::

    checks:
      mtu: {status: FAIL}          # PASS/CHANGE/WARNING/FAIL, or enabled: false
      allowed_vlans: {enabled: false}
      errors: {threshold: 100}
    redundancy:
      min_upstream_devices: 2      # device redundancy required (default 1)
      min_uplinks: 2               # physical redundancy required (default 1)
      min_active_members: 2        # per port-channel (default 1)
      groups:
        acc1-uplinks: {device: ACC-01, interfaces: [Te1/1/1, Te2/1/1], min_up: 2}
    risks: {status: WARNING}       # INFO (default) or WARNING
    ignore: ["ACC-*:GigabitEthernet1/0/48"]   # device:interface globs
"""

from __future__ import annotations

import fnmatch
import ipaddress
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from ..semantic.status import SemanticStatus, worst
from .build import iface
from .graph import adjacency, articulation_points_and_bridges, components
from .models import LinkStatus, NetworkTopology, TopologyLink

S = SemanticStatus

CHECKS = {
    # name: (category, default status of a mismatch)
    "oper_status": ("physical", "WARNING"), "admin_status": ("physical", "WARNING"),
    "speed": ("physical", "WARNING"), "duplex": ("physical", "WARNING"),
    "mtu": ("physical", "WARNING"), "errors": ("physical", "WARNING"),
    "trunk_mode": ("l2", "WARNING"), "native_vlan": ("l2", "WARNING"),
    "allowed_vlans": ("l2", "WARNING"), "vlan_availability": ("l2", "WARNING"),
    "port_channel": ("l2", "FAIL"), "lacp": ("l2", "WARNING"),
    "port_channel_members": ("l2", "WARNING"),
    "subnet": ("l3", "FAIL"), "vrf": ("l3", "WARNING"), "ospf": ("l3", "WARNING"),
    "bgp": ("l3", "WARNING"), "eigrp": ("l3", "WARNING"), "hsrp": ("l3", "WARNING"),
    "vrrp": ("l3", "WARNING"), "evidence": ("evidence", "UNVERIFIED"),
    "conflict": ("evidence", "WARNING"),
}


class RulesError(ValueError):
    pass


@dataclass
class TopologyRules:
    checks: dict[str, dict[str, Any]] = field(default_factory=dict)
    min_upstream_devices: int = 1
    min_uplinks: int = 1
    min_active_members: int = 1
    groups: dict[str, dict[str, Any]] = field(default_factory=dict)
    risk_status: str = "INFO"
    ignore: list[str] = field(default_factory=list)
    error_threshold: int = 0

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> TopologyRules:
        data = data or {}
        unknown = set(data) - {"checks", "redundancy", "risks", "ignore"}
        if unknown:
            raise RulesError(f"unknown keys {sorted(unknown)}")
        checks = {str(k): dict(v or {}) for k, v in (data.get("checks") or {}).items()}
        for k, v in checks.items():
            if k not in CHECKS:
                raise RulesError(f"checks.{k}: unknown check; use one of "
                                 f"{', '.join(sorted(CHECKS))}")
            if v.get("status") and v["status"] not in ("PASS", "CHANGE", "WARNING", "FAIL"):
                raise RulesError(f"checks.{k}.status must be PASS, CHANGE, WARNING or FAIL")
        red = dict(data.get("redundancy") or {})
        risks = dict(data.get("risks") or {})
        if risks.get("status", "INFO") not in ("INFO", "WARNING", "FAIL"):
            raise RulesError("risks.status must be INFO, WARNING or FAIL")
        return cls(checks=checks,
                   min_upstream_devices=int(red.get("min_upstream_devices", 1)),
                   min_uplinks=int(red.get("min_uplinks", 1)),
                   min_active_members=int(red.get("min_active_members", 1)),
                   groups={str(k): dict(v) for k, v in (red.get("groups") or {}).items()},
                   risk_status=str(risks.get("status", "INFO")),
                   ignore=[str(x) for x in data.get("ignore") or []],
                   error_threshold=int((checks.get("errors") or {}).get("threshold", 0)))

    @classmethod
    def load(cls, path: str | Path | None) -> TopologyRules:
        if not path:
            return cls()
        import yaml

        try:
            data = yaml.safe_load(Path(path).read_text(encoding="utf-8-sig")) or {}
        except (OSError, yaml.YAMLError) as exc:
            raise RulesError(f"{path}: {exc}") from exc
        try:
            return cls.from_dict(data)
        except RulesError as exc:
            raise RulesError(f"{path}: {exc}") from exc

    def enabled(self, check: str) -> bool:
        return bool((self.checks.get(check) or {}).get("enabled", True))

    def status(self, check: str) -> str:
        return str((self.checks.get(check) or {}).get("status") or CHECKS[check][1])

    def ignored(self, device: str, interface: str | None) -> bool:
        return any(fnmatch.fnmatchcase(f"{device}:{interface or ''}", p) for p in self.ignore)


@dataclass
class Finding:
    check: str
    category: str
    status: str
    message: str
    devices: list[str] = field(default_factory=list)
    link: str | None = None
    a: Any = None
    b: Any = None
    evidence: list[str] = field(default_factory=list)


@dataclass
class RedundancyResult:
    device: str
    role: str
    upstream_devices: list[str]
    uplinks: list[dict[str, Any]]
    connectivity: str  # AVAILABLE | LOST | UNKNOWN
    physical_redundancy: str  # REDUNDANT | DEGRADED | NONE | LOST | UNKNOWN
    device_redundancy: str
    status: str
    message: str


# --------------------------------------------------------------------------- #
# VLAN helpers
# --------------------------------------------------------------------------- #
def vlan_set(text: str | None) -> set[int] | None:
    if text in (None, ""):
        return None
    t = str(text).strip().lower()
    if t in ("all", "1-4094", "1-4095"):
        return set(range(1, 4095))
    if t == "none":
        return set()
    out: set[int] = set()
    for part in t.replace(" ", "").split(","):
        if not part:
            continue
        try:
            if "-" in part:
                lo, hi = part.split("-", 1)
                out.update(range(int(lo), int(hi) + 1))
            else:
                out.add(int(part))
        except ValueError:
            return None
    return out


def _ranges(values: set[int], limit: int = 12) -> str:
    vals = sorted(values)
    parts, i = [], 0
    while i < len(vals):
        j = i
        while j + 1 < len(vals) and vals[j + 1] == vals[j] + 1:
            j += 1
        parts.append(str(vals[i]) if i == j else f"{vals[i]}-{vals[j]}")
        i = j + 1
    return ",".join(parts[:limit]) + (",..." if len(parts) > limit else "")


def _net(ip: str | None) -> ipaddress.IPv4Network | ipaddress.IPv6Network | None:
    if not ip or "/" not in str(ip):
        return None
    try:
        return ipaddress.ip_interface(str(ip)).network
    except ValueError:
        return None


# --------------------------------------------------------------------------- #
# Engine
# --------------------------------------------------------------------------- #
class CrossDeviceValidator:
    def __init__(self, topo: NetworkTopology, rules: TopologyRules | None = None) -> None:
        self.topo = topo
        self.rules = rules or TopologyRules()
        self.findings: list[Finding] = []

    def add(self, check: str, ok: bool | None, message: str, lk: TopologyLink | None,
            a: Any = None, b: Any = None, status: str | None = None) -> None:
        if not self.rules.enabled(check):
            return
        if ok is None:
            st = "UNVERIFIED"
        elif ok:
            st = "PASS"
        else:
            st = status or self.rules.status(check)
        self.findings.append(Finding(
            check=check, category=CHECKS[check][0], status=st, message=message,
            devices=list(lk.devices) if lk else [], link=lk.id if lk else None, a=a, b=b,
            evidence=list(lk.evidence) if lk else []))

    # -- physical / L2 / L3 per link ------------------------------------- #
    def physical(self) -> None:
        for lk in self.topo.physical_links():
            if self.rules.ignored(lk.a.device, lk.a.interface) or \
                    self.rules.ignored(lk.b.device, lk.b.interface):
                continue
            if lk.status is LinkStatus.CONFLICT:
                self.add("conflict", False, "; ".join(lk.notes) or "conflicting evidence", lk)
                continue
            na, nb = self.topo.nodes[lk.a.device], self.topo.nodes[lk.b.device]
            if not (na.verified and nb.verified):
                missing = lk.b.device if na.verified else lk.a.device
                self.add("evidence", None, f"{missing} was not collected: the link can only "
                                           "be validated from one end", lk)
                continue
            if lk.status is LinkStatus.UNVERIFIED:
                self.add("evidence", None, "; ".join(lk.notes) or "seen from one end only",
                         lk)
            self._link_checks(lk)

    def _pair(self, check: str, lk: TopologyLink, attr: str, label: str) -> None:
        va, vb = getattr(lk.a, attr), getattr(lk.b, attr)
        if va is None or vb is None:
            return  # not in the evidence: not evaluated (no false PASS)
        self.add(check, va == vb, f"{label}: {lk.a.device} {va} / {lk.b.device} {vb}"
                 if va != vb else f"{label} {va} on both ends", lk, va, vb)

    def _link_checks(self, lk: TopologyLink) -> None:
        a, b = lk.a, lk.b
        if a.admin_status == "down" or b.admin_status == "down":
            down = [e.device for e in (a, b) if e.admin_status == "down"]
            self.add("admin_status", False, f"administratively down on {', '.join(down)}", lk,
                     a.admin_status, b.admin_status)
        if a.oper_status and b.oper_status:
            ok = a.oper_status == "up" and b.oper_status == "up"
            self.add("oper_status", ok, "up on both ends" if ok else
                     f"operational status {a.device} {a.oper_status} / {b.device} "
                     f"{b.oper_status}", lk, a.oper_status, b.oper_status)
        elif a.oper_status or b.oper_status:
            self.add("oper_status", None, "operational status known on one end only", lk,
                     a.oper_status, b.oper_status)
        if a.oper_status == "up" and b.oper_status == "up":
            self._pair("speed", lk, "speed_mbps", "speed (Mb/s)")
            da = None if a.duplex in (None, "auto") else a.duplex
            db = None if b.duplex in (None, "auto") else b.duplex
            if da and db:
                self.add("duplex", da == db, f"duplex {a.device} {da} / {b.device} {db}"
                         if da != db else f"duplex {da} on both ends", lk, da, db)
            for end, other in ((a, b), (b, a)):
                adv = end.advertised.get("duplex")
                if adv and not end.duplex and other.duplex and other.duplex not in ("auto",) and \
                        str(adv).lower() != str(other.duplex).lower():
                    self.add("duplex", False, f"{other.device} advertises duplex {adv} "
                             f"(CDP) but its interface reports {other.duplex}", lk)
            self._pair("mtu", lk, "mtu", "MTU")
        thr = self.rules.error_threshold
        errs = {e.device: e.errors for e in (a, b) if e.errors is not None}
        if errs:
            bad = {d: v for d, v in errs.items() if v > thr}
            self.add("errors", not bad, "interface errors (cumulative counters): " + ", ".join(
                f"{d} {v}" for d, v in sorted(errs.items())), lk, a.errors, b.errors)
        self._l2(lk)
        self._l3(lk)

    def _l2(self, lk: TopologyLink) -> None:
        a, b = lk.a, lk.b
        if bool(a.port_channel) != bool(b.port_channel):
            side = a if a.port_channel else b
            other = b if side is a else a
            self.add("port_channel", False, f"{side.device} {side.interface} is in "
                     f"{side.port_channel}, {other.device} {other.interface} is not in a "
                     "port-channel", lk, a.port_channel, b.port_channel)
        for end in (a, b):
            if end.port_channel and end.bundle_state and end.bundle_state != "bundled":
                self.add("lacp", False, f"{end.device} {end.interface} is {end.bundle_state} "
                         f"in {end.port_channel}", lk, a.bundle_state, b.bundle_state)
        ma = a.mode if a.mode in ("trunk", "access", "routed") else None
        mb = b.mode if b.mode in ("trunk", "access", "routed") else None
        if ma and mb:
            self.add("trunk_mode", ma == mb, f"mode {a.device} {ma} / {b.device} {mb}"
                     if ma != mb else f"{ma} on both ends", lk, ma, mb)
        if ma == mb == "trunk":
            self._pair("native_vlan", lk, "native_vlan", "native VLAN")
            sa, sb = vlan_set(a.allowed_vlans), vlan_set(b.allowed_vlans)
            if sa is not None and sb is not None:
                if sa == sb:
                    self.add("allowed_vlans", True, "same allowed VLANs on both ends", lk)
                else:
                    parts = [f"only on {d.device}: {_ranges(x)}"
                             for d, x in ((a, sa - sb), (b, sb - sa)) if x]
                    self.add("allowed_vlans", False, "allowed VLANs differ: " + "; ".join(parts),
                             lk, a.allowed_vlans, b.allowed_vlans)
            for end in (a, b):
                node = self.topo.nodes[end.device]
                allowed = vlan_set(end.allowed_vlans)
                if node.vlans and allowed is not None and len(allowed) < 4094:
                    missing = allowed - set(node.vlans)
                    self.add("vlan_availability", not missing,
                             f"{end.device}: allowed VLAN(s) {_ranges(missing)} do not exist "
                             "in its VLAN database" if missing else
                             f"{end.device}: every allowed VLAN exists", lk)
        for end, other in ((a, b), (b, a)):
            # what the neighbor advertises only matters when ``end`` itself is not in the
            # evidence (the direct comparison above already covers both collected ends)
            adv = end.advertised.get("native_vlan")
            if adv is not None and end.native_vlan is None and other.native_vlan is not None \
                    and other.mode == "trunk" and int(adv) != int(other.native_vlan):
                self.add("native_vlan", False, f"{other.device} advertises native VLAN {adv} "
                         f"(CDP) but its trunk reports {other.native_vlan}", lk)
        for end in (a, b):
            if end.stp_state in ("blocking", "BLK", "alternate", "ALT"):
                lk.notes.append(f"{end.device} {end.interface} is STP {end.stp_state}: "
                                "normal for a redundant path")

    def _l3(self, lk: TopologyLink) -> None:
        a, b = lk.a, lk.b
        na, nb = _net(a.ipv4), _net(b.ipv4)
        if na is not None and nb is not None:
            self.add("subnet", na == nb, f"{a.device} {a.ipv4} / {b.device} {b.ipv4}"
                     + ("" if na == nb else ": different subnets"), lk, a.ipv4, b.ipv4)
        if a.vrf and b.vrf:
            self._pair("vrf", lk, "vrf", "VRF")

    # -- port-channels and logical adjacencies --------------------------- #
    def logical(self) -> None:
        for lk in self.topo.logical_links():
            if lk.kind == "port-channel":
                sides = [(k, v) for k, v in lk.attributes.items() if isinstance(v, Mapping)
                         and "members" in v]
                if len(sides) == 2:
                    # members that land on the peer of this bundle (a multi-chassis bundle
                    # spreads its members over several devices: compare per peer only)
                    counts = []
                    for key, v in sides:
                        dev = key.split(":", 1)[0]
                        peer = lk.b.device if dev == lk.a.device else lk.a.device
                        here = [m for m in v.get("member_interfaces") or []
                                if any(e.device == dev and e.interface == m and
                                       (pl.other(dev) or e).device == peer
                                       for pl in self.topo.physical_links()
                                       for e in (pl.a, pl.b))]
                        counts.append((key, len(here) if here else v["members"]))
                    if counts[0][1] != counts[1][1]:
                        self.add("port_channel_members", False,
                                 "members between the two devices differ: " +
                                 ", ".join(f"{k} {n}" for k, n in counts), lk)
                    else:
                        self.add("port_channel_members", True,
                                 f"{counts[0][1]} member(s) on both ends", lk)
                continue
            reports = lk.attributes.get("reports") or {}
            if lk.status is not LinkStatus.CONFIRMED:
                only = next(iter(reports), "?")
                other = lk.b.device if only == lk.a.device else lk.a.device
                node = self.topo.nodes.get(other)
                if node is not None and node.verified and f"{other}:{lk.kind}" not in \
                        node.evidence:
                    self.add(lk.kind, False, f"{lk.kind} adjacency reported by {only} only; "
                             f"no {lk.kind} evidence was collected from {other}", lk,
                             status="UNVERIFIED")
                elif node is not None and node.verified:
                    self.add(lk.kind, False, f"{lk.kind} adjacency reported by {only} only; "
                             f"{other} (collected) does not report it", lk)
                else:
                    self.add(lk.kind, None, f"{lk.kind} adjacency of {only} with {other}: "
                             f"{other} not collected", lk)
                continue
            states = {d: str(r.get("state") or "").lower() for d, r in reports.items()}
            if lk.kind == "ospf":
                ok = all(s.startswith("full") or s.startswith("2way") for s in states.values())
            elif lk.kind == "bgp":
                ok = all(s in ("established",) or s.isdigit() for s in states.values())
            elif lk.kind in ("hsrp", "vrrp"):
                good = {"hsrp": ({"active"}, {"standby"}), "vrrp": ({"master"}, {"backup"})}
                act, stb = good[lk.kind]
                vals = sorted(states.values())
                if sum(1 for s in vals if s in act) > 1:
                    self.add(lk.kind, False, f"{lk.kind}: more than one {next(iter(act))} in "
                             f"group {lk.attributes.get('scope')}: {states}", lk, status="FAIL")
                    continue
                ok = any(s in act for s in vals) and any(s in stb for s in vals)
            else:
                ok = True
            self.add(lk.kind, ok, f"{lk.kind} adjacency {lk.a.device} <-> {lk.b.device}: "
                     + ", ".join(f"{d} {s or '?'}" for d, s in sorted(states.items())), lk)

    # -- redundancy ------------------------------------------------------- #
    def redundancy(self) -> tuple[list[RedundancyResult], list[dict[str, Any]]]:
        upstream_roles = {"access": {"distribution", "core"}, "distribution": {"core"},
                          "leaf": {"spine"}, "border-leaf": {"spine"},
                          "access-point": {"access", "distribution", "core"}}
        results: list[RedundancyResult] = []
        for node in sorted(self.topo.nodes.values(), key=lambda n: n.id):
            ups = upstream_roles.get(node.role)
            if not ups or not node.in_inventory:
                continue
            uplinks = [lk for lk in self.topo.physical_links() if node.id in lk.devices
                       and lk.status is not LinkStatus.CONFLICT
                       and self.topo.nodes[lk.other(node.id).device].role in ups  # type: ignore[union-attr]
                       and not self.rules.ignored(node.id, lk.end_of(node.id).interface)]  # type: ignore[union-attr]
            rows = []
            for lk in uplinks:
                mine, other = lk.end_of(node.id), lk.other(node.id)
                assert mine is not None and other is not None
                up = lk.oper_up
                rows.append({"link": lk.id, "interface": mine.interface,
                             "neighbor": other.device, "neighbor_interface": other.interface,
                             "port_channel": mine.port_channel,
                             "status": "UP" if up else "DOWN" if up is False else "UNKNOWN",
                             "stp": mine.stp_state, "discovery": lk.status.value})
            devs = sorted({str(r["neighbor"]) for r in rows})
            up_devs = sorted({str(r["neighbor"]) for r in rows if r["status"] == "UP"})
            n_up = sum(1 for r in rows if r["status"] == "UP")
            unknown = all(r["status"] == "UNKNOWN" for r in rows) if rows else True
            if not rows:
                res = RedundancyResult(node.id, node.role, [], [], "UNKNOWN", "UNKNOWN",
                                       "UNKNOWN", "UNVERIFIED",
                                       "no uplink to an upstream device in the evidence")
                results.append(res)
                continue
            conn = "UNKNOWN" if unknown else "AVAILABLE" if n_up else "LOST"
            phys = ("UNKNOWN" if unknown else "LOST" if not n_up else
                    "NONE" if len(rows) == 1 else "REDUNDANT" if n_up == len(rows)
                    else "DEGRADED")
            dev_red = ("UNKNOWN" if unknown else "LOST" if not up_devs else
                       "NONE" if len(devs) == 1 else "REDUNDANT" if len(up_devs) == len(devs)
                       else "DEGRADED")
            msgs = []
            if conn == "LOST":
                status = "FAIL"
                msgs.append("every uplink is down")
            elif unknown:
                status = "UNVERIFIED"
                msgs.append("uplink state not in the evidence")
            else:
                status = "PASS"
                if phys == "DEGRADED" or dev_red == "DEGRADED":
                    status = "WARNING"
                    down = [f"{r['interface']} -> {r['neighbor']}" for r in rows
                            if r["status"] == "DOWN"]
                    msgs.append("redundancy degraded: down " + ", ".join(down))
                if len(up_devs) < self.rules.min_upstream_devices:
                    status = "WARNING" if status == "PASS" else status
                    msgs.append(f"{len(up_devs)} upstream device(s) up, "
                                f"{self.rules.min_upstream_devices} required")
                if n_up < self.rules.min_uplinks:
                    status = "WARNING" if status == "PASS" else status
                    msgs.append(f"{n_up} uplink(s) up, {self.rules.min_uplinks} required")
                if dev_red == "NONE" and not msgs:
                    msgs.append(f"all uplinks go to one device ({devs[0]}): no device "
                                "redundancy (possible single point of failure)")
                if not msgs:
                    msgs.append(f"{n_up}/{len(rows)} uplinks up to {len(up_devs)} upstream "
                                "device(s)")
            if not node.verified and status == "PASS":
                status = "UNVERIFIED"
                msgs.append(f"{node.id} was not collected: its uplinks are seen only from "
                            "its neighbors")
            results.append(RedundancyResult(node.id, node.role, devs, rows, conn, phys,
                                            dev_red, status, "; ".join(msgs)))
        bundles = []
        po_links = {(e.device, e.port_channel): lk.id for lk in self.topo.logical_links()
                    if lk.kind == "port-channel" for e in (lk.a, lk.b)}
        for node in sorted(self.topo.nodes.values(), key=lambda n: n.id):
            if not node.verified:
                continue
            for po, d in sorted(node.interfaces.items()):
                conf = d.get("port_channel_members")
                if not conf or self.rules.ignored(node.id, po):
                    continue
                dev = node.id
                active_ifs = [m for m in conf if (node.interfaces.get(m) or {}).get(
                    "bundle_state") == "bundled"]
                members, active = len(conf), len(active_ifs)
                remotes = sorted({lk.other(dev).device for lk in self.topo.physical_links()  # type: ignore[union-attr]
                                  if (lk.end_of(dev) is not None and
                                      lk.end_of(dev).interface in conf)})  # type: ignore[union-attr]
                if active == 0:
                    status, red = "FAIL", "LOST"
                elif active < self.rules.min_active_members:
                    status, red = "FAIL", "DEGRADED"
                elif active < members:
                    status, red = "WARNING", "DEGRADED"
                else:
                    status, red = ("PASS", "REDUNDANT" if members > 1 else "NONE")
                bundles.append({"device": dev, "port_channel": po,
                                "link": po_links.get((dev, po)), "expected_members": members,
                                "active_members": active, "failed_members": members - active,
                                "connectivity": "AVAILABLE" if active else "LOST",
                                "redundancy": red, "status": status,
                                "member_interfaces": conf, "neighbors": remotes,
                                "device_redundancy": "REDUNDANT" if len(remotes) > 1 else
                                "NONE" if remotes else "UNKNOWN"})
        for name, g in sorted(self.rules.groups.items()):
            dev = str(g.get("device", ""))
            wanted = {iface(i) for i in g.get("interfaces") or []}
            gnode = self.topo.nodes.get(dev)
            ifs = gnode.interfaces if gnode is not None and gnode.verified else {}
            states: list[bool | None] = [None if i not in ifs or not ifs[i].get("oper_status") else
                    ifs[i]["oper_status"] == "up" for i in sorted(x for x in wanted if x)]
            min_up = int(g.get("min_up", len(wanted)))
            n_up = sum(1 for r in states if r)
            status = ("UNVERIFIED" if not states or None in states else
                      "PASS" if n_up >= min_up else "FAIL" if n_up == 0 else "WARNING")
            bundles.append({"group": name, "device": dev, "expected_members": len(wanted),
                            "active_members": n_up,
                            "failed_members": sum(1 for r in states if r is False),
                            "connectivity": "AVAILABLE" if n_up else "LOST",
                            "redundancy": "REDUNDANT" if n_up >= min_up else "DEGRADED",
                            "status": status, "member_interfaces": sorted(
                                x for x in wanted if x)})
        return results, bundles

    # -- graph risks ------------------------------------------------------ #
    def risks(self) -> list[dict[str, Any]]:
        adj = adjacency(self.topo)
        aps, bridges = articulation_points_and_bridges(adj)
        comps = components(adj)
        status = self.rules.risk_status
        out: list[dict[str, Any]] = []
        for n in sorted(aps):
            node = self.topo.nodes[n]
            if not node.in_inventory:
                continue
            sub = adjacency(self.topo)
            sub.pop(n, None)
            for v in sub.values():
                v.discard(n)
            parts = len(components(sub))
            out.append({"kind": "articulation_point", "devices": [n], "status": status,
                        "message": f"{n} ({node.role}): losing it would split the observed "
                                   f"topology into {parts} parts (possible critical device)"})
        for x, y in sorted(bridges):
            out.append({"kind": "bridge_link", "devices": [x, y], "status": status,
                        "message": f"{x} <-> {y} is the only observed path between two parts "
                                   "of the topology (possible single point of failure)"})
        for n in sorted(adj):
            node = self.topo.nodes[n]
            if not adj[n] and node.in_inventory:
                out.append({"kind": "isolated_device", "devices": [n], "status": status,
                            "message": f"{n} has no observed link to another device"})
        if len([c for c in comps if len(c) > 1 or self.topo.nodes[c[0]].in_inventory]) > 1:
            out.append({"kind": "disconnected_components", "devices": [],
                        "status": status,
                        "message": f"the observed topology has {len(comps)} disconnected "
                                   "parts (devices or links may be missing from the evidence)"})
        return out

    # -- all -------------------------------------------------------------- #
    def run(self) -> dict[str, Any]:
        self.findings = []
        self.physical()
        self.logical()
        redundancy, bundles = self.redundancy()
        risks = self.risks()
        by_link: dict[str, list[str]] = {}
        for f in self.findings:
            if f.link:
                by_link.setdefault(f.link, []).append(f.status)
        for lk in self.topo.links:
            sts = by_link.get(lk.id)
            lk.validation = worst(S(s) for s in sts if s in S.__members__).value \
                if sts else ("UNVERIFIED" if lk.status in (LinkStatus.UNVERIFIED,
                                                           LinkStatus.CONFLICT) else None)
        statuses = [f.status for f in self.findings] + [r.status for r in redundancy] + \
            [b["status"] for b in bundles] + [r["status"] for r in risks
                                              if r["status"] != "INFO"]
        overall = worst((S(s) for s in statuses if s in S.__members__),
                        default=S.NOT_APPLICABLE)
        counts: dict[str, int] = {}
        for s in statuses:
            counts[s] = counts.get(s, 0) + 1
        result = {
            "status": overall.value, "counts": dict(sorted(counts.items())),
            "findings": [asdict(f) for f in self.findings
                         if f.status != "PASS"],
            "passed_checks": sum(1 for f in self.findings if f.status == "PASS"),
            "checks": [asdict(f) for f in self.findings],
            "redundancy": [asdict(r) for r in redundancy],
            "port_channels": bundles,
            "risks": risks,
            "rules": {"min_upstream_devices": self.rules.min_upstream_devices,
                      "min_uplinks": self.rules.min_uplinks,
                      "min_active_members": self.rules.min_active_members,
                      "risk_status": self.rules.risk_status},
        }
        self.topo.assurance = result
        from .states import apply_validation

        apply_validation(self.topo)
        return result


def validate(topo: NetworkTopology, rules: TopologyRules | None = None) -> dict[str, Any]:
    return CrossDeviceValidator(topo, rules).run()


AREAS = ("all", "physical", "l2", "l3", "etherchannel", "redundancy", "risks")
_ETHERCHANNEL = {"port_channel", "lacp", "port_channel_members"}


def focus(result: Mapping[str, Any], area: str) -> dict[str, Any]:
    """The part of a validation result about one area, with its own status.

    ``physical`` / ``l2`` / ``l3``: link checks of that layer (plus missing
    evidence); ``etherchannel``: port-channel / LACP checks and bundles;
    ``redundancy``: uplink redundancy and bundles; ``risks``: graph risks only.
    """
    if area == "all":
        return dict(result)
    if area not in AREAS:
        raise ValueError(f"unknown area {area!r}; use {', '.join(AREAS)}")

    def keep(f: Mapping[str, Any]) -> bool:
        if area == "etherchannel":
            return f["check"] in _ETHERCHANNEL
        if area in ("physical", "l2", "l3"):
            return f["category"] in (area, "evidence") and not (
                area != "l2" and f["check"] in _ETHERCHANNEL)
        return False

    checks = [f for f in result.get("checks") or [] if keep(f)]
    redundancy = list(result.get("redundancy") or []) if area == "redundancy" else []
    bundles = list(result.get("port_channels") or []) if area in ("redundancy",
                                                                  "etherchannel") else []
    risks = list(result.get("risks") or []) if area == "risks" else []
    statuses = [f["status"] for f in checks] + [r["status"] for r in redundancy] + \
        [b["status"] for b in bundles] + [r["status"] for r in risks if r["status"] != "INFO"]
    overall = worst((S(x) for x in statuses if x in S.__members__), default=S.NOT_APPLICABLE)
    counts: dict[str, int] = {}
    for x in statuses:
        counts[x] = counts.get(x, 0) + 1
    return {**result, "area": area, "status": overall.value,
            "counts": dict(sorted(counts.items())),
            "checks": checks, "findings": [f for f in checks if f["status"] != "PASS"],
            "passed_checks": sum(1 for f in checks if f["status"] == "PASS"),
            "redundancy": redundancy, "port_channels": bundles, "risks": risks}


def exit_code(result: Mapping[str, Any]) -> int:
    from ..status import ExitCode

    st = result.get("status")
    if st in ("FAIL", "WARNING", "CHANGE"):
        return int(ExitCode.FAILED)
    if st == "UNVERIFIED":
        return int(ExitCode.INCOMPLETE)
    return int(ExitCode.OK)


__all__ = ["AREAS", "CHECKS", "CrossDeviceValidator", "Finding", "RedundancyResult",
           "RulesError", "TopologyRules", "exit_code", "focus", "validate", "vlan_set"]

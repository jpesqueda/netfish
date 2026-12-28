"""Hybrid discovery (0.3.3): what may be collected, in which order, and why not.

The engine never opens a connection itself. It is given a ``collect`` function (the CLI
passes the normal netfish collection, tests pass a synthetic network) and decides, device
by device, whether netfish is *authorized* to log in:

* **seed-only** - the devices the user named, nothing else;
* **selective** - the seeds, then the neighbors the user picks;
* **recursive** - neighbors inside ``--scope`` / ``--allow``, round after round, up to a
  depth and a number of devices.

Every device that is not collected stays in the topology with its reason (out of scope,
no credentials, excluded by policy, no management address...). A device is contacted at
most once per run, so discovery loops end and a wrong password is never tried twice on
the same device.
"""

from __future__ import annotations

import csv
import fnmatch
import io
import ipaddress
import json
import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..exceptions import CredentialError
from .build import DeviceInput, build_topology
from .classify import INFRASTRUCTURE, category_label
from .credentials import CredentialProfiles
from .filters import excluded_by
from .models import DeviceNode, NetworkTopology, now_iso
from .states import AccessStatus, access_report, set_access

log = logging.getLogger(__name__)

MODES = ("seed-only", "selective", "recursive")


@dataclass
class DiscoveryTarget:
    """One device to collect."""

    name: str
    address: str
    platform: str | None = None
    profile: str | None = None

    def record(self) -> dict[str, Any]:
        return {"name": self.name, "address": self.address, "platform": self.platform,
                "profile": self.profile}


@dataclass
class Decision:
    collect: bool
    status: AccessStatus
    reason: str
    address: str | None = None
    profile: str | None = None


def _networks(values: Iterable[str]) -> list[Any]:
    return [ipaddress.ip_network(v, strict=False) for v in values]


def _is_network(value: str) -> bool:
    try:
        ipaddress.ip_network(value, strict=False)
    except ValueError:
        return False
    return True


@dataclass
class DiscoveryPolicy:
    """What netfish may log in to. Drawing filters are a different thing (:mod:`.filters`)."""

    mode: str = "seed-only"
    #: authorized CIDRs
    scopes: list[str] = field(default_factory=list)
    #: also authorized: addresses, CIDRs or hostname patterns
    allow: list[str] = field(default_factory=list)
    #: never contacted: addresses, CIDRs or hostname patterns
    exclude: list[str] = field(default_factory=list)
    #: never contacted: conditions as in :mod:`.filters` (any match)
    no_ssh: dict[str, list[str]] = field(default_factory=dict)
    #: categories a recursive discovery logs in to
    categories: tuple[str, ...] = INFRASTRUCTURE
    max_depth: int = 1
    max_devices: int = 50
    credentials: CredentialProfiles | None = None
    #: a user name was given on the command line (used when no profile matches)
    default_credentials: bool = True

    def __post_init__(self) -> None:
        if self.mode not in MODES:
            raise ValueError(f"unknown discovery mode {self.mode!r}; use {', '.join(MODES)}")
        self._scopes = _networks(self.scopes)

    @property
    def scoped(self) -> bool:
        return bool(self.scopes or self.allow)

    def _listed(self, node: DeviceNode, address: str | None, items: Iterable[str]) -> str | None:
        for item in items:
            if _is_network(item):
                if address and ipaddress.ip_address(address) in ipaddress.ip_network(
                        item, strict=False):
                    return item
            elif any(fnmatch.fnmatchcase(n.lower(), item.lower())
                     for n in (node.id, node.hostname)):
                return item
        return None

    def authorized(self, node: DeviceNode, address: str | None) -> bool:
        if address and any(ipaddress.ip_address(address) in n for n in self._scopes):
            return True
        return self._listed(node, address, self.allow) is not None

    def decide(self, node: DeviceNode, *, chosen: bool = False) -> Decision:
        """May netfish log in to ``node``? ``chosen``: the user picked this device."""
        A = AccessStatus
        addresses = [a for a in dict.fromkeys([node.management_ip, *node.addresses]) if a]
        candidates: list[str | None] = [*addresses] or [None]
        for a in candidates:  # an exclusion wins over everything
            hit = self._listed(node, a, self.exclude)
            if hit:
                return Decision(False, A.EXCLUDED_BY_POLICY, f"excluded by {hit}")
        if self.no_ssh and excluded_by(node, self.no_ssh):
            return Decision(False, A.EXCLUDED_BY_POLICY, "no collection for this category, "
                                                         "family or vendor")
        profile = self.credentials.profile_for(node) if self.credentials else None
        if profile and self.credentials and not self.credentials.allowed(profile):
            return Decision(False, A.EXCLUDED_BY_POLICY,
                            f"credential profile {profile!r} does not allow connections")
        if not addresses:
            return Decision(False, A.NO_MANAGEMENT_IP, "no management address in the evidence")
        address = next((a for a in addresses if self.authorized(node, a)), None)
        if address is None:
            if self.scoped:
                return Decision(False, A.OUT_OF_SCOPE, "outside the authorized scope")
            if not chosen:
                return Decision(False, A.NOT_ATTEMPTED, "not authorized (no scope given)")
            address = addresses[0]
        if not chosen and node.category not in self.categories:
            return Decision(False, A.EXCLUDED_BY_POLICY,
                            f"{category_label(node.category)} devices are not collected "
                            "automatically")
        if profile and self.credentials:
            profile = self.credentials.profile_for(node, address)
            assert profile is not None
            if not self.credentials.allowed(profile):
                return Decision(False, A.EXCLUDED_BY_POLICY,
                                f"credential profile {profile!r} does not allow connections")
            try:
                self.credentials.resolve(profile)
            except CredentialError as exc:
                log.warning("%s: credential profile %s: %s", node.id, profile, exc)
                return Decision(False, A.NO_CREDENTIALS,
                                f"the secrets of profile {profile!r} are not available")
        elif not self.default_credentials:
            return Decision(False, A.NO_CREDENTIALS, "no credential profile matches")
        return Decision(True, A.NOT_ATTEMPTED, "authorized", address, profile)


@dataclass
class DiscoveryRun:
    topology: NetworkTopology
    plan: list[dict[str, Any]] = field(default_factory=list)
    rounds: list[dict[str, Any]] = field(default_factory=list)
    limits: list[str] = field(default_factory=list)


Collector = Callable[[Sequence[DiscoveryTarget], int], Iterable[DeviceInput]]
Selector = Callable[[NetworkTopology, Mapping[str, Decision]], Iterable[str]]


class HybridDiscovery:
    """Seeds, then the authorized neighbors, round after round."""

    def __init__(self, collect: Collector, policy: DiscoveryPolicy, *,
                 select: Selector | None = None, overrides: Mapping[str, Any] | None = None,
                 say: Callable[[str], None] = lambda text: None) -> None:
        self.collect, self.policy, self.select = collect, policy, select
        self.overrides, self.say = overrides, say

    def run(self, seeds: Iterable[DeviceInput]) -> DiscoveryRun:
        inputs = {i.name: i for i in seeds}
        run = DiscoveryRun(NetworkTopology())
        run.rounds.append({"round": 0, "devices": sorted(inputs)})
        tried = set(inputs)
        planned: dict[str, dict[str, Any]] = {}
        addresses = {str(i.identity.get("management_ip")) for i in inputs.values()}
        depth, expand = 0, self.policy.mode != "seed-only"
        while True:
            topo = build_topology(inputs.values(), overrides=self.overrides)
            decisions = {n.id: self.policy.decide(n) for n in topo.nodes.values()
                         if not n.in_inventory and n.id not in tried}
            if not expand:
                break
            chosen = self._choose(topo, decisions, depth)
            chosen = [n for n in chosen
                      if n not in tried and decisions[n].address not in addresses]
            if not chosen:
                break
            room = self.policy.max_devices - len(inputs)
            if len(chosen) > room:
                msg = (f"--max-devices {self.policy.max_devices}: collecting {max(room, 0)} of "
                       f"{len(chosen)} new devices")
                run.limits.append(msg)
                self.say(msg)
                chosen = chosen[:max(room, 0)]
            if not chosen:
                break
            depth += 1
            targets = [DiscoveryTarget(n, decisions[n].address or "", None,
                                       decisions[n].profile) for n in chosen]
            for t in targets:
                tried.add(t.name)
                addresses.add(t.address)
                planned[t.name] = {"device": t.name, "address": t.address, "round": depth,
                                   "profile": t.profile, "decision": "COLLECT",
                                   "reason": decisions[t.name].reason}
            self.say(f"Discovery round {depth}: {', '.join(chosen[:12])}"
                     + (f" and {len(chosen) - 12} more" if len(chosen) > 12 else ""))
            try:
                got = list(self.collect(targets, depth))
            except Exception as exc:  # one failed round must not lose the topology
                log.exception("discovery round %d failed", depth)
                self.say(f"Discovery round {depth} failed: {exc}")
                got = []
            by_name = {i.name: i for i in got}
            for t in targets:
                inputs[t.name] = by_name.get(t.name) or DeviceInput(
                    t.name, collected=False, error="the collection did not return the device",
                    identity={"management_ip": t.address})
            run.rounds.append({"round": depth, "devices": [t.name for t in targets],
                               "failed": sorted(t.name for t in targets
                                                if not inputs[t.name].collected)})
            if self.policy.mode == "selective" or depth >= self.policy.max_depth:
                expand = False
        for nid, dec in decisions.items():
            node = topo.nodes[nid]
            set_access(node, dec.status, dec.reason)
            planned[nid] = {"device": nid, "address": dec.address or node.management_ip,
                            "round": None, "profile": dec.profile, "decision": "SKIP",
                            "status": dec.status.value,
                            "reason": dec.reason if not dec.collect else
                            "authorized, but a limit or the selection left it out"}
        seeds_ = set(run.rounds[0]["devices"])
        _depth_from(topo, seeds_)
        for name in sorted(seeds_):
            planned.setdefault(name, {"device": name, "address": inputs[name].identity.get(
                "management_ip"), "round": 0, "profile": None, "decision": "COLLECT",
                "reason": "seed device"})
        run.plan = [planned[k] for k in sorted(planned)]
        topo.source.update({"mode": self.policy.mode, "seeds": sorted(
            {str(inputs[s].identity.get("management_ip") or s) for s in seeds_})})
        run.topology = topo
        return run

    def _choose(self, topo: NetworkTopology, decisions: dict[str, Decision], depth: int
                ) -> list[str]:
        if self.policy.mode == "recursive":
            return sorted(n for n, d in decisions.items() if d.collect)
        for n in decisions:  # the user picks: categories are the user's decision
            decisions[n] = self.policy.decide(topo.nodes[n], chosen=True)
        if self.select is None:
            return []
        wanted = [n for n in self.select(topo, decisions) if n in decisions]
        out = []
        for n in dict.fromkeys(wanted):
            if decisions[n].collect:
                out.append(n)
            else:
                self.say(f"{n}: not collected: {decisions[n].reason}")
        return out


def _depth_from(topo: NetworkTopology, seeds: set[str]) -> None:
    """Discovery depth counted from the seeds only."""
    nb: dict[str, set[str]] = {n: set() for n in topo.nodes}
    for lk in topo.links:
        a, b = lk.devices
        nb[a].add(b)
        nb[b].add(a)
    level = dict.fromkeys(sorted(s for s in seeds if s in topo.nodes), 0)
    queue = list(level)
    for n in queue:
        for m in sorted(nb[n]):
            if m not in level:
                level[m] = level[n] + 1
                queue.append(m)
    for node in topo.nodes.values():
        node.discovery_depth = level.get(node.id)


# --------------------------------------------------------------------------- #
# Discovery/ files
# --------------------------------------------------------------------------- #
INVENTORY_COLUMNS = ("name", "ip", "platform", "hostname", "category", "family", "vendor",
                     "model", "os_version", "serial", "role", "depth", "discovery", "access",
                     "access_reason", "collection", "identity", "confidence", "classified_by")


def inventory_rows(topo: NetworkTopology) -> list[dict[str, Any]]:
    return [{"name": n.id, "ip": n.management_ip, "platform": n.os, "hostname": n.hostname,
             "category": n.category, "family": n.family, "vendor": n.vendor, "model": n.model,
             "os_version": n.os_version, "serial": n.serial, "role": n.role,
             "depth": n.discovery_depth, "discovery": n.discovery_status,
             "access": n.access_status, "access_reason": n.access_reason,
             "collection": n.collection_status, "identity": n.identity_status,
             "confidence": n.classification_confidence, "classified_by": n.classification_source}
            for n in sorted(topo.nodes.values(), key=lambda n: n.id)]


def _csv_cell(value: Any) -> Any:
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def write_files(topo: NetworkTopology, folder: str | Path, run: DiscoveryRun | None = None
                ) -> dict[str, Path]:
    """Inventory.csv, Discovery.json, Access_Status.json and, for a live run, the plan.

    Inventory.csv can be used again with ``-hf`` (it holds no credentials).
    """
    out = Path(folder)
    if (out / "testbed.yaml").is_file():  # the output of "netfish discover": do not mix
        out = out.with_name("Topology_Discovery")
    out.mkdir(parents=True, exist_ok=True)
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=INVENTORY_COLUMNS, lineterminator="\n")
    writer.writeheader()
    for row in inventory_rows(topo):
        writer.writerow({k: _csv_cell(v) for k, v in row.items()})
    files: dict[str, str] = {"Inventory.csv": buf.getvalue()}
    docs: dict[str, Any] = {
        "Discovery.json": {"generated_at": now_iso(), "source": topo.source,
                           "summary": topo.summary(), "rounds": run.rounds if run else [],
                           "limits": run.limits if run else [], "warnings": topo.warnings,
                           "identity_conflicts": topo.identity_conflicts},
        "Access_Status.json": access_report(topo)}
    if run is not None:
        docs["Collection_Plan.json"] = run.plan
    files |= {k: json.dumps(v, indent=2, ensure_ascii=False, default=str)
              for k, v in docs.items()}
    written = {}
    for name, text in files.items():
        written[name] = out / name
        written[name].write_text(text, encoding="utf-8")
    return written


__all__ = ["MODES", "Decision", "DiscoveryPolicy", "DiscoveryRun", "DiscoveryTarget",
           "HybridDiscovery", "inventory_rows", "write_files"]

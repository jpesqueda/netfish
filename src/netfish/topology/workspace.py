"""Topology workspace (0.3.3): the user's edits, kept apart from the evidence.

Three documents, three responsibilities:

* ``topology_original.json`` - what the evidence says. No editing operation writes it;
  only a new discovery replaces it (the previous one is archived);
* ``topology_workspace.json`` - an overlay: overridden fields, manual devices and links,
  hidden / removed / excluded marks, persistent policies, saved views, positions, groups
  and the change history;
* ``topology_final.json`` - original + overlay. Every exporter reads this result.

Hide, remove and exclude are independent:

* **hide**: not drawn, still in the workspace;
* **remove**: out of the editable topology, restorable, evidence kept;
* **exclude**: visible in the editor, left out of the chosen export formats.

A **policy** ``{"action": "hide", "conditions": {"category": ["access-point"]}}`` applies
to every matching device, also to the ones discovered later. The mark of a single device
(``true`` / ``false``) wins over the policies.

The browser editor (``exporters/assets/editor_core.js``) reads and writes the same
document. A workspace saved by the browser embeds the original (one portable file); one
written by the CLI refers to the ``topology_original.json`` next to it. A checksum ties
them together.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import fields as dc_fields
from pathlib import Path
from typing import Any

from .classify import category_slug
from .filters import (
    PRESETS,
    check_conditions,
    check_view,
    excluded_by,
    matches,
    preset_name,
    subset,
    view_ids,
    view_link_ok,
)
from .models import (
    DeviceNode,
    LinkEnd,
    LinkStatus,
    NetworkTopology,
    TopologyLink,
    now_iso,
)

SCHEMA = "netfish.workspace"
SCHEMA_VERSION = 1
ORIGINAL, WORKSPACE, FINAL = ("topology_original.json", "topology_workspace.json",
                              "topology_final.json")
ACTIONS = ("hide", "remove", "exclude")
SCOPES = ("visible", "selected", "complete", "original", "view")
_MARK = {"hide": "hidden", "remove": "removed", "exclude": "excluded"}
EXPORT_FORMATS = ("html", "vsdx", "drawio", "json", "graphml", "svg", "xlsx", "png")

#: device fields the user may override
DEVICE_FIELDS = ("hostname", "display_name", "category", "family", "vendor", "model", "role",
                 "management_ip", "os", "os_version", "serial", "site", "group", "notes", "icon",
                 "color")
#: link fields the user may document
LINK_FIELDS = ("a_interface", "b_interface", "link_type", "speed_mbps", "duplex", "mtu",
               "port_channel", "native_vlan", "allowed_vlans", "label", "comment", "color")
#: manual link type -> (layer, kind)
LINK_TYPES: dict[str, tuple[str, str]] = {
    "physical": ("physical", "ethernet"), "fiber": ("physical", "ethernet"),
    "copper": ("physical", "ethernet"), "port-channel": ("physical", "port-channel"),
    "trunk": ("physical", "ethernet"), "access": ("physical", "ethernet"),
    "routed": ("physical", "ethernet"), "wan": ("physical", "wan"),
    "logical": ("logical", "logical"), "vpn": ("logical", "vpn"),
    "custom": ("physical", "custom"),
}
ICONS = ("rounded", "rect", "ellipse", "hexagon", "cloud", "diamond")
_COLOR = re.compile(r"#[0-9A-Fa-f]{6}")
_SECTIONS = ("devices", "links", "manual_devices", "manual_links", "groups", "policies", "views",
             "positions", "preferences")
MAX_HISTORY = 5000
_MAX_TEXT = 4000


class WorkspaceError(ValueError):
    """The workspace is invalid or an operation does not make sense."""


def _canonical(value: Any) -> Any:
    """Numbers as JavaScript writes them (1.0 -> 1), so both sides hash the same."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, Mapping):
        return {str(k): _canonical(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_canonical(v) for v in value]
    return value


def checksum(doc: Mapping[str, Any]) -> str:
    text = json.dumps(_canonical(json.loads(json.dumps(doc, default=str))), sort_keys=True,
                      ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def empty(original: NetworkTopology, title: str = "Network Topology") -> dict[str, Any]:
    from .. import __version__

    now = now_iso()
    return {
        "schema": SCHEMA, "schema_version": SCHEMA_VERSION, "netfish_version": __version__,
        "title": title, "created_at": now, "updated_at": now, "original_ref": {},
        "devices": {}, "links": {}, "manual_devices": {}, "manual_links": {}, "groups": {},
        "policies": [], "views": {}, "active_view": "complete", "layer": "physical",
        "layout": original.layout, "positions": {}, "preferences": {}, "history": [],
    }


# --------------------------------------------------------------------------- #
# Validation of imported documents (they may come from anywhere)
# --------------------------------------------------------------------------- #
def _text(value: Any, where: str, limit: int = _MAX_TEXT) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        raise WorkspaceError(f"{where}: expected text")
    text = str(value)
    if len(text) > limit:
        raise WorkspaceError(f"{where}: longer than {limit} characters")
    return text


def _check_field(name: str, value: Any, where: str) -> Any:
    if name in ("speed_mbps", "mtu", "native_vlan"):
        if value in (None, ""):
            return None
        try:
            num = float(value)
        except (TypeError, ValueError) as exc:
            raise WorkspaceError(f"{where}: {name} must be a number") from exc
        if not 0 <= num < 1e9:
            raise WorkspaceError(f"{where}: {name} out of range")
        return int(num) if num == int(num) else num
    text = _text(value, f"{where}.{name}")
    if text is None:
        return None
    if name == "color" and not _COLOR.fullmatch(text):
        raise WorkspaceError(f"{where}: color must look like #1a7f37")
    if name == "icon" and text not in ICONS:
        raise WorkspaceError(f"{where}: icon must be one of {', '.join(ICONS)}")
    if name == "link_type" and text not in LINK_TYPES:
        raise WorkspaceError(f"{where}: link type must be one of {', '.join(LINK_TYPES)}")
    if name == "category":
        return category_slug(text)
    return text


def _check_pos(p: Any, where: str) -> dict[str, float]:
    if not isinstance(p, Mapping) or not all(
            isinstance(p.get(k), (int, float)) and not isinstance(p.get(k), bool)
            and abs(p[k]) < 1e7 for k in ("x", "y")):
        raise WorkspaceError(f"{where}: needs numeric x and y")
    return {"x": float(p["x"]), "y": float(p["y"])}


def _check_mark(v: Any, name: str, where: str) -> Any:
    if name == "excluded" and isinstance(v, list):
        bad = [x for x in v if x not in EXPORT_FORMATS]
        if bad:
            raise WorkspaceError(f"{where}: unknown export format(s) {bad}")
        return sorted(set(v))
    if not isinstance(v, bool):
        raise WorkspaceError(f"{where}: {name} must be true or false")
    return v


def _overlay(entry: Any, allowed: tuple[str, ...], where: str) -> dict[str, Any]:
    if not isinstance(entry, Mapping):
        raise WorkspaceError(f"{where}: expected a mapping")
    out: dict[str, Any] = {}
    for k, v in entry.items():
        if k == "set":
            if not isinstance(v, Mapping) or set(v) - set(allowed):
                raise WorkspaceError(f"{where}.set: unknown field(s) "
                                     f"{sorted(set(v) - set(allowed)) if v else v!r}")
            out["set"] = {f: _check_field(f, x, where) for f, x in v.items()}
        elif k in _MARK.values():
            out[k] = _check_mark(v, k, where)
        elif k == "locked":
            out[k] = bool(v)
        else:
            raise WorkspaceError(f"{where}: unknown key {k!r}")
    return out


def validate_document(data: Any) -> dict[str, Any]:
    """A checked copy of a workspace document; raises :class:`WorkspaceError`."""
    if not isinstance(data, Mapping) or data.get("schema") != SCHEMA:
        raise WorkspaceError("not a netfish workspace document (schema "
                             f"{data.get('schema') if isinstance(data, Mapping) else None!r})")
    version = data.get("schema_version")
    if not isinstance(version, int) or version < 1:
        raise WorkspaceError("workspace without a valid schema_version")
    if version > SCHEMA_VERSION:
        raise WorkspaceError(f"workspace schema version {version} is newer than this netfish "
                             f"({SCHEMA_VERSION}); upgrade netfish")
    now = now_iso()
    out: dict[str, Any] = {
        "schema": SCHEMA, "schema_version": SCHEMA_VERSION,
        "netfish_version": _text(data.get("netfish_version"), "netfish_version", 40),
        "title": _text(data.get("title"), "title", 300) or "Network Topology",
        "created_at": _text(data.get("created_at"), "created_at", 64) or now,
        "updated_at": _text(data.get("updated_at"), "updated_at", 64) or now,
        "layer": data.get("layer") if data.get("layer") in ("physical", "logical", "both")
        else "physical",
        "layout": _text(data.get("layout"), "layout", 60) or "automatic",
    }
    for section in ("devices", "links", "manual_devices", "manual_links", "groups", "views",
                    "positions", "preferences", "original_ref"):
        if not isinstance(data.get(section) or {}, Mapping):
            raise WorkspaceError(f"{section}: expected a mapping")
    ref = data.get("original_ref") or {}
    out["original_ref"] = {k: _text(ref.get(k), f"original_ref.{k}", 200)
                           for k in ("topology_id", "sha256", "file") if ref.get(k)}
    out["devices"] = {str(k): _overlay(v, DEVICE_FIELDS, f"devices.{k}")
                      for k, v in (data.get("devices") or {}).items()}
    out["links"] = {str(k): _overlay(v, LINK_FIELDS, f"links.{k}")
                    for k, v in (data.get("links") or {}).items()}
    out["manual_devices"] = {}
    for k, v in (data.get("manual_devices") or {}).items():
        if not isinstance(v, Mapping) or set(v) - {*DEVICE_FIELDS, "created_at"}:
            raise WorkspaceError(f"manual_devices.{k}: unknown fields")
        rec = {f: _check_field(f, x, f"manual_devices.{k}") for f, x in v.items()}
        out["manual_devices"][str(k)] = {f: x for f, x in rec.items() if x is not None}
    out["manual_links"] = {}
    for k, v in (data.get("manual_links") or {}).items():
        extra = {"a_device", "b_device", "created_at"}
        if not isinstance(v, Mapping) or set(v) - {*LINK_FIELDS, *extra} or \
                not v.get("a_device") or not v.get("b_device"):
            raise WorkspaceError(f"manual_links.{k}: needs a_device and b_device, and only "
                                 "known fields")
        rec = {f: _check_field(f, x, f"manual_links.{k}") for f, x in v.items()}
        out["manual_links"][str(k)] = {f: x for f, x in rec.items() if x is not None}
    out["groups"] = {}
    for k, v in (data.get("groups") or {}).items():
        if not isinstance(v, Mapping):
            raise WorkspaceError(f"groups.{k}: expected a mapping")
        out["groups"][str(k)] = {
            **({"color": _check_field("color", v["color"], f"groups.{k}")} if v.get("color")
               else {})}
    policies = data.get("policies") or []
    if not isinstance(policies, list):
        raise WorkspaceError("policies: expected a list")
    out["policies"] = [_check_policy(p, f"policies[{i}]") for i, p in enumerate(policies)]
    try:
        out["views"] = {str(k): check_view(v, str(k))
                        for k, v in (data.get("views") or {}).items()}
    except ValueError as exc:
        raise WorkspaceError(str(exc)) from exc
    active = str(data.get("active_view") or "complete")
    out["active_view"] = active if active in out["views"] else preset_name(active) or "complete"
    out["positions"] = {str(k): _check_pos(v, f"positions.{k}")
                        for k, v in (data.get("positions") or {}).items()}
    out["preferences"] = {str(k): v for k, v in (data.get("preferences") or {}).items()
                          if isinstance(v, (str, int, float, bool))}
    history = data.get("history") or []
    if not isinstance(history, list) or not all(isinstance(h, Mapping) for h in history):
        raise WorkspaceError("history: expected a list of entries")
    out["history"] = [dict(h) for h in history[-MAX_HISTORY:]]
    return out


def _check_policy(p: Any, where: str) -> dict[str, Any]:
    if not isinstance(p, Mapping) or p.get("action") not in ACTIONS:
        raise WorkspaceError(f"{where}: needs action ({', '.join(ACTIONS)}) and conditions")
    try:
        cond = check_conditions(p.get("conditions") or {}, f"{where}.conditions")
    except ValueError as exc:
        raise WorkspaceError(str(exc)) from exc
    if not cond:
        raise WorkspaceError(f"{where}: empty conditions would match every device")
    out: dict[str, Any] = {"action": p["action"], "conditions": cond}
    if p.get("formats"):
        out["formats"] = _check_mark(list(p["formats"]), "excluded", where)
    return out


# --------------------------------------------------------------------------- #
class Workspace:
    """The original topology plus the user's overlay."""

    def __init__(self, original: NetworkTopology, data: Mapping[str, Any] | None = None,
                 *, title: str = "Network Topology", source: str = "api") -> None:
        self.original = original
        self.data = validate_document(data) if data is not None else empty(original, title)
        #: who makes the changes, for the history: editor | cli | api | discovery
        self.source = source
        self._undo: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
        self._redo: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
        self._final: NetworkTopology | None = None
        self._states: dict[str, dict[str, Any]] = {}
        if data is None:
            self.data["original_ref"] = self._ref()

    def _ref(self) -> dict[str, str]:
        doc = self.original.to_dict()
        return {"topology_id": doc["topology_id"], "sha256": checksum(doc), "file": ORIGINAL}

    # ------------------------------------------------------------------ #
    # Final topology
    # ------------------------------------------------------------------ #
    def _merged(self) -> tuple[NetworkTopology, dict[str, dict[str, Any]]]:
        if self._final is not None:
            return self._final, self._states
        topo = copy.deepcopy(self.original)
        d = self.data
        for mid, rec in d["manual_devices"].items():
            node = DeviceNode(id=mid, hostname=rec.get("hostname") or mid)
            node.provenance = "MANUAL"
            node.discovery_status = "DOCUMENTED"
            node.reachability = "DOCUMENTED"
            node.role_source = "user" if rec.get("role") else "default"
            node.classification_source = "manual"
            node.classification_confidence = "HIGH" if rec.get("category") else "NONE"
            node.first_seen = rec.get("created_at")
            node.evidence = ["manual documentation"]
            self._set_device(node, {k: v for k, v in rec.items() if k in DEVICE_FIELDS})
            node.manual_fields = []
            if not node.management_ip:
                node.access_status = "NO_MANAGEMENT_IP"
            topo.nodes[mid] = node
        for lid, rec in d["manual_links"].items():
            if rec["a_device"] not in topo.nodes or rec["b_device"] not in topo.nodes:
                continue
            link = TopologyLink(
                id=lid, a=LinkEnd(rec["a_device"]), b=LinkEnd(rec["b_device"]),
                status=LinkStatus.UNVERIFIED, provenance="MANUAL", evidence=["manual "
                                                                              "documentation"],
                discovery_status="DOCUMENTED")
            link.layer, link.kind = LINK_TYPES[rec.get("link_type") or "physical"]
            self._set_link(link, {k: v for k, v in rec.items() if k in LINK_FIELDS})
            link.link_type = rec.get("link_type") or "physical"
            link.manual_fields = []
            topo.links.append(link)
        for nid, entry in d["devices"].items():
            node_ = topo.nodes.get(nid)
            if node_ is not None:
                self._set_device(node_, entry.get("set") or {})
                node_.locked = bool(entry.get("locked"))
        for lk in topo.links:
            if lk.id in d["links"]:
                self._set_link(lk, d["links"][lk.id].get("set") or {})
        for nid, node_ in topo.nodes.items():
            pos = d["positions"].get(nid) or node_.position
            node_.position = dict(pos) if pos else {"x": 0.0, "y": 0.0}
        topo.layout = d["layout"]
        self._states = {nid: self._state(n) for nid, n in topo.nodes.items()}
        self._final = topo
        return topo, self._states

    @staticmethod
    def _set_device(node: DeviceNode, values: Mapping[str, Any]) -> None:
        from .build import device_type_for

        for k, v in values.items():
            setattr(node, k, v if v is not None or k not in ("hostname", "category", "role")
                    else {"hostname": node.id, "category": "unknown", "role": "unknown"}[k])
            node.manual_fields.append(k)
        if "category" in values:
            node.device_type = device_type_for(node.category, node.capabilities)
            node.classification_source, node.classification_confidence = "manual", "HIGH"
        if "role" in values:
            node.role_source, node.role_evidence = "user", ["set in the workspace"]

    @staticmethod
    def _set_link(lk: TopologyLink, values: Mapping[str, Any]) -> None:
        for k, v in values.items():
            if k in ("a_interface", "b_interface"):
                (lk.a if k[0] == "a" else lk.b).interface = v
            elif k in ("speed_mbps", "duplex", "mtu", "port_channel", "native_vlan",
                       "allowed_vlans"):
                setattr(lk.a, k, v)
                setattr(lk.b, k, v)
            else:
                setattr(lk, k, v)
            lk.manual_fields.append(k)

    def _state(self, node: DeviceNode) -> dict[str, Any]:
        entry = self.data["devices"].get(node.id) or {}
        out: dict[str, Any] = {"hidden": False, "removed": False, "excluded": []}
        for p in self.data["policies"]:
            if not matches(node, p["conditions"]):
                continue
            if p["action"] == "exclude":
                out["excluded"] = sorted({*out["excluded"],
                                          *(p.get("formats") or EXPORT_FORMATS)})
            else:
                out[_MARK[p["action"]]] = True
        for mark in ("hidden", "removed"):
            if mark in entry:
                out[mark] = entry[mark]
        if "excluded" in entry:
            v = entry["excluded"]
            out["excluded"] = list(EXPORT_FORMATS) if v is True else [] if v is False else list(v)
        return out

    def state(self, device: str) -> dict[str, Any]:
        return dict(self._merged()[1][device])

    def _link_mark(self, lk: TopologyLink, mark: str) -> bool:
        return bool((self.data["links"].get(lk.id) or {}).get(mark))

    def topology(self) -> NetworkTopology:
        """Every device (removed ones included) with the overrides applied."""
        return self._merged()[0]

    def active_ids(self) -> set[str]:
        return {i for i, s in self._merged()[1].items() if not s["removed"]}

    def view(self, name: str | None = None) -> dict[str, Any]:
        """A saved view or a preset, by name."""
        name = name or self.data["active_view"]
        if name in self.data["views"]:
            return dict(self.data["views"][name])
        preset = preset_name(name)
        if preset is None:
            known = ", ".join([*PRESETS, *self.data["views"]])
            raise WorkspaceError(f"unknown view {name!r}; use {known}")
        return dict(PRESETS[preset])

    def visible_ids(self, view: str | None = None) -> set[str]:
        """Not removed, not hidden, and shown by the (active) view."""
        topo, states = self._merged()
        shown = view_ids(topo, self.view(view))
        return {i for i in shown if not states[i]["hidden"] and not states[i]["removed"]}

    def counts(self) -> dict[str, int]:
        topo, states = self._merged()
        visible = self.visible_ids()
        removed = sum(1 for s in states.values() if s["removed"])
        active = self.final()
        return {
            "total_devices": len(topo.nodes), "visible_devices": len(visible),
            "hidden_devices": len(topo.nodes) - len(visible) - removed,
            "removed_devices": removed, "total_links": len(topo.links),
            "visible_links": len(self.export_topology("visible").links),
            "active_devices": len(active.nodes), "active_links": len(active.links),
            "manual_devices": sum(1 for n in topo.nodes.values() if n.manual),
            "manual_links": sum(1 for lk in topo.links if lk.manual),
            "collected_devices": sum(1 for n in topo.nodes.values() if n.verified),
            "unverified_devices": sum(1 for n in topo.nodes.values() if not n.verified)}

    def final(self) -> NetworkTopology:
        """The edited topology: everything that was not removed (hidden ones included)."""
        topo = self.topology()
        return subset(topo, self.active_ids(), lambda lk: not self._link_mark(lk, "removed"))

    def final_document(self) -> dict[str, Any]:
        topo, states = self._merged()
        doc = self.final().to_dict()
        doc["layouts"] = {}
        doc["workspace"] = {
            "title": self.data["title"], "active_view": self.data["active_view"],
            "counts": self.counts(),
            "hidden": sorted(i for i, s in states.items() if s["hidden"] and not s["removed"]),
            "removed": sorted(i for i, s in states.items() if s["removed"]),
            "excluded": {i: s["excluded"] for i, s in sorted(states.items()) if s["excluded"]}}
        return doc

    # ------------------------------------------------------------------ #
    # Export
    # ------------------------------------------------------------------ #
    def export_topology(self, scope: str = "visible", *, fmt: str | None = None,
                        view: str | None = None, selected: Iterable[str] = (),
                        include: Mapping[str, Any] | None = None,
                        exclude: Mapping[str, Any] | None = None,
                        include_excluded: bool = False) -> NetworkTopology:
        """The devices and links a format must contain; no dangling link is possible."""
        if scope not in SCOPES:
            raise WorkspaceError(f"unknown export scope {scope!r}; use {', '.join(SCOPES)}")
        if scope == "original":
            topo = copy.deepcopy(self.original)
            ids = set(topo.nodes)
            link_view: dict[str, Any] = {}
            states: dict[str, dict[str, Any]] = {}
        else:
            topo, states = self._merged()
            ids, link_view = self.active_ids(), {}
            if scope == "selected":
                wanted = set(selected)
                missing = wanted - set(topo.nodes)
                if missing or not wanted:
                    raise WorkspaceError("unknown device(s): " + ", ".join(sorted(missing))
                                         if missing else "no devices selected")
                ids &= wanted
            elif scope in ("visible", "view"):
                if scope == "view" and not view:
                    raise WorkspaceError("the scope 'view' needs a view name")
                name = view if scope == "view" else None
                ids, link_view = self.visible_ids(name), self.view(name)
        if fmt and not include_excluded:
            ids = {i for i in ids if fmt not in (states.get(i) or {}).get("excluded", [])}
        if include:
            cond = check_conditions(include, "include")
            ids = {i for i in ids if matches(topo.nodes[i], cond)}
        if exclude:
            cond = check_conditions(exclude, "exclude")
            ids = {i for i in ids if not excluded_by(topo.nodes[i], cond)}

        def link_ok(lk: TopologyLink) -> bool:
            if scope == "original":
                return True
            if self._link_mark(lk, "removed") or not view_link_ok(lk.kind, link_view):
                return False
            return scope == "complete" or not self._link_mark(lk, "hidden")

        return subset(topo, ids, link_ok)

    # ------------------------------------------------------------------ #
    # Operations (every one is a single undoable transaction)
    # ------------------------------------------------------------------ #
    def _tx(self, operation: str, mutate: Callable[[dict[str, Any]], None],
            reason: str | None = None, **extra: Any) -> dict[str, Any] | None:
        before = {k: copy.deepcopy(self.data[k]) for k in _SECTIONS}
        before |= {k: self.data[k] for k in ("active_view", "title", "layout", "layer")}
        try:
            mutate(self.data)
        except Exception:
            self.data.update(before)
            raise
        after = {k: self.data[k] for k in before}
        changed = [k for k in before if before[k] != after[k]]
        self._final = None
        if not changed:
            return None
        self._undo.append((operation, {k: before[k] for k in changed},
                           {k: copy.deepcopy(after[k]) for k in changed}))
        self._redo.clear()
        return self._log(operation, _diff(before, after, changed), reason, **extra)

    def _log(self, operation: str, changes: list[dict[str, Any]], reason: str | None = None,
             **extra: Any) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "n": (self.data["history"][-1].get("n") or 0) + 1 if self.data["history"] else 1,
            "operation": operation, "timestamp": now_iso(), "source": self.source,
            "objects": len({(c["object_type"], c["object_id"]) for c in changes}),
            "changes": changes, **extra}
        if reason:
            entry["reason"] = str(reason)[:500]
        self.data["history"].append(entry)
        del self.data["history"][:-MAX_HISTORY]
        self.data["updated_at"] = entry["timestamp"]
        return entry

    def undo(self) -> str | None:
        return self._step(self._undo, self._redo, 1, "undo")

    def redo(self) -> str | None:
        return self._step(self._redo, self._undo, 2, "redo")

    def _step(self, src: list[Any], dst: list[Any], side: int, word: str) -> str | None:
        if not src:
            return None
        tx = src.pop()
        dst.append(tx)
        before = {k: self.data[k] for k in tx[side]}
        self.data.update(copy.deepcopy(tx[side]))
        self._final = None
        self._log(f"{word}: {tx[0]}", _diff(before, self.data, list(tx[side])))
        return str(tx[0])

    def select(self, conditions: Mapping[str, Any]) -> list[str]:
        """Devices (not removed ones) that match every condition."""
        cond = check_conditions(conditions)
        topo, states = self._merged()
        return sorted(i for i, n in topo.nodes.items()
                      if not states[i]["removed"] and matches(n, cond))

    def _ids(self, ids: Iterable[str] | Mapping[str, Any]) -> list[str]:
        topo = self.topology()
        if isinstance(ids, Mapping):
            cond = check_conditions(ids)
            return sorted(i for i, n in topo.nodes.items() if matches(n, cond))
        out = [ids] if isinstance(ids, str) else list(ids)
        missing = [i for i in out if i not in topo.nodes]
        if missing:
            raise WorkspaceError("unknown device(s): " + ", ".join(sorted(missing)[:10]))
        return out

    def _mark(self, action: str, ids: Iterable[str] | Mapping[str, Any], persistent: bool,
              formats: Iterable[str] | None, reason: str | None) -> dict[str, Any] | None:
        targets = self._ids(ids)
        value: Any = True
        if action == "exclude" and formats is not None:
            value = _check_mark(list(formats), "excluded", "formats")
        cond = check_conditions(ids) if isinstance(ids, Mapping) else None
        if persistent and cond is None:
            raise WorkspaceError("a persistent policy needs conditions, not device names")
        links = sum(1 for lk in self.final().links if set(lk.devices) & set(targets))

        def mutate(d: dict[str, Any]) -> None:
            if persistent:
                policy: dict[str, Any] = {"action": action, "conditions": cond}
                if action == "exclude" and formats is not None:
                    policy["formats"] = value
                if policy not in d["policies"]:
                    d["policies"].append(policy)
            for i in targets:
                entry = d["devices"].setdefault(i, {})
                if persistent:
                    entry.pop(_MARK[action], None)
                else:
                    entry[_MARK[action]] = value
                if not entry:
                    del d["devices"][i]

        return self._tx(f"{action} devices" if len(targets) != 1 else f"{action} device", mutate,
                        reason, affected_devices=len(targets), affected_links=links)

    def hide(self, ids: Iterable[str] | Mapping[str, Any], *, persistent: bool = False,
             reason: str | None = None) -> dict[str, Any] | None:
        """Hide by names or by conditions; ``persistent`` also hides future matches."""
        return self._mark("hide", ids, persistent, None, reason)

    def remove(self, ids: Iterable[str] | Mapping[str, Any], *, persistent: bool = False,
               reason: str | None = None) -> dict[str, Any] | None:
        return self._mark("remove", ids, persistent, None, reason)

    def exclude(self, ids: Iterable[str] | Mapping[str, Any],
                formats: Iterable[str] | None = None, *, persistent: bool = False,
                reason: str | None = None) -> dict[str, Any] | None:
        return self._mark("exclude", ids, persistent, formats, reason)

    def restore(self, ids: Iterable[str] | Mapping[str, Any] | None = None,
                actions: Iterable[str] = ACTIONS, *, reason: str | None = None
                ) -> dict[str, Any] | None:
        """Undo hide / remove / exclude marks (``None``: every device and policy)."""
        acts = tuple(actions)
        targets = list(self.topology().nodes) if ids is None else self._ids(ids)
        cond = check_conditions(ids) if isinstance(ids, Mapping) else None
        topo = self.topology()

        def mutate(d: dict[str, Any]) -> None:
            d["policies"] = [p for p in d["policies"] if not (
                p["action"] in acts and (ids is None or p["conditions"] == cond))]
            for i in targets:
                entry = dict(d["devices"].get(i) or {})
                for act in acts:
                    entry.pop(_MARK[act], None)
                    if any(p["action"] == act and matches(topo.nodes[i], p["conditions"])
                           for p in d["policies"]):
                        entry[_MARK[act]] = False  # still covered by a broader policy
                if entry:
                    d["devices"][i] = entry
                else:
                    d["devices"].pop(i, None)

        return self._tx("restore devices", mutate, reason, affected_devices=len(targets))

    def set_devices(self, ids: Iterable[str] | Mapping[str, Any], *, reason: str | None = None,
                    **values: Any) -> dict[str, Any] | None:
        """Override documented fields (role, category, site, notes, color, ...)."""
        targets = self._ids(ids)
        bad = set(values) - set(DEVICE_FIELDS)
        if bad:
            raise WorkspaceError(f"cannot edit {', '.join(sorted(bad))}")
        clean = {k: _check_field(k, v, "device") for k, v in values.items()}

        def mutate(d: dict[str, Any]) -> None:
            for i in targets:
                if i in d["manual_devices"]:
                    rec = {**d["manual_devices"][i], **clean}
                    d["manual_devices"][i] = {k: v for k, v in rec.items() if v is not None}
                else:
                    entry = dict(d["devices"].get(i) or {})
                    entry["set"] = {**(entry.get("set") or {}), **clean}
                    d["devices"][i] = entry

        return self._tx("change " + ", ".join(sorted(clean)), mutate, reason)

    def reset_fields(self, device: str, *fields: str) -> dict[str, Any] | None:
        """Drop overrides: the collected value is shown again."""
        def mutate(d: dict[str, Any]) -> None:
            entry = dict(d["devices"].get(device) or {})
            entry["set"] = {k: v for k, v in (entry.get("set") or {}).items()
                            if fields and k not in fields}
            if not entry["set"]:
                del entry["set"]
            if entry:
                d["devices"][device] = entry
            else:
                d["devices"].pop(device, None)

        return self._tx("reset properties", mutate)

    def _new_id(self, prefix: str, section: str) -> str:
        n = 1
        used = {*self.data[section], *self.original.nodes, *(lk.id for lk in self.original.links)}
        while f"{prefix}-{n}" in used:
            n += 1
        return f"{prefix}-{n}"

    def add_device(self, hostname: str, category: str = "unknown", *,
                   position: Mapping[str, float] | None = None, **values: Any) -> str:
        """Document a device. It gets a unique ``manual-N`` ID and MANUAL provenance."""
        mid = self._new_id("manual", "manual_devices")
        bad = set(values) - set(DEVICE_FIELDS)
        if bad:
            raise WorkspaceError(f"unknown field(s) {', '.join(sorted(bad))}")
        rec = {k: _check_field(k, v, "device") for k, v in
               {"hostname": hostname, "category": category, **values}.items()}
        if not rec["hostname"]:
            raise WorkspaceError("a manual device needs a hostname")

        def mutate(d: dict[str, Any]) -> None:
            d["manual_devices"][mid] = {**{k: v for k, v in rec.items() if v is not None},
                                        "created_at": now_iso()}
            d["positions"][mid] = _check_pos(position or {"x": 0.0, "y": 0.0}, "position")

        self._tx("add device", mutate)
        return mid

    def add_link(self, a: str, b: str, link_type: str = "physical", **values: Any) -> str:
        """Document a link between two devices (MANUAL: never a verified link)."""
        self._ids([a, b])
        if a == b:
            raise WorkspaceError("a link needs two different devices")
        bad = set(values) - set(LINK_FIELDS)
        if bad:
            raise WorkspaceError(f"unknown field(s) {', '.join(sorted(bad))}")
        rec = {k: _check_field(k, v, "link") for k, v in
               {"link_type": link_type, **values}.items()}
        lid = self._new_id("manual-link", "manual_links")

        def mutate(d: dict[str, Any]) -> None:
            d["manual_links"][lid] = {"a_device": a, "b_device": b, "created_at": now_iso(),
                                      **{k: v for k, v in rec.items() if v is not None}}

        self._tx("add link", mutate)
        return lid

    def set_link(self, link_id: str, **values: Any) -> dict[str, Any] | None:
        if self.topology().link(link_id) is None:
            raise WorkspaceError(f"unknown link {link_id!r}")
        bad = set(values) - set(LINK_FIELDS)
        if bad:
            raise WorkspaceError(f"cannot edit {', '.join(sorted(bad))}")
        clean = {k: _check_field(k, v, "link") for k, v in values.items()}

        def mutate(d: dict[str, Any]) -> None:
            if link_id in d["manual_links"]:
                rec = {**d["manual_links"][link_id], **clean}
                d["manual_links"][link_id] = {k: v for k, v in rec.items() if v is not None}
            else:
                entry = dict(d["links"].get(link_id) or {})
                entry["set"] = {**(entry.get("set") or {}), **clean}
                d["links"][link_id] = entry

        return self._tx("change link", mutate)

    def remove_link(self, link_id: str, *, restore: bool = False) -> dict[str, Any] | None:
        if self.topology().link(link_id) is None:
            raise WorkspaceError(f"unknown link {link_id!r}")

        def mutate(d: dict[str, Any]) -> None:
            entry = dict(d["links"].get(link_id) or {})
            if restore:
                entry.pop("removed", None)
            else:
                entry["removed"] = True
            if entry:
                d["links"][link_id] = entry
            else:
                d["links"].pop(link_id, None)

        return self._tx("restore link" if restore else "remove link", mutate)

    def move(self, positions: Mapping[str, Mapping[str, float]],
             operation: str = "move devices") -> dict[str, Any] | None:
        self._ids(list(positions))
        clean = {k: _check_pos(v, f"positions.{k}") for k, v in positions.items()}
        return self._tx(operation, lambda d: d["positions"].update(clean))

    def lock(self, ids: Iterable[str] | Mapping[str, Any], locked: bool = True
             ) -> dict[str, Any] | None:
        targets = self._ids(ids)

        def mutate(d: dict[str, Any]) -> None:
            for i in targets:
                entry = dict(d["devices"].get(i) or {})
                entry.pop("locked", None)
                if locked:
                    entry["locked"] = True
                if entry:
                    d["devices"][i] = entry
                else:
                    d["devices"].pop(i, None)

        return self._tx("lock devices" if locked else "unlock devices", mutate)

    def save_view(self, name: str, view: Mapping[str, Any]) -> None:
        if preset_name(name) is not None or not name.strip():
            raise WorkspaceError(f"{name!r} is the name of a built-in view")
        try:
            checked = check_view(view, name)
        except ValueError as exc:
            raise WorkspaceError(str(exc)) from exc
        self._tx("save view", lambda d: d["views"].update({name: checked}))

    def delete_view(self, name: str) -> None:
        if name not in self.data["views"]:
            raise WorkspaceError(f"no saved view {name!r}")

        def mutate(d: dict[str, Any]) -> None:
            del d["views"][name]
            if d["active_view"] == name:
                d["active_view"] = "complete"

        self._tx("delete view", mutate)

    def use_view(self, name: str) -> None:
        self.view(name)
        key = name if name in self.data["views"] else preset_name(name)
        self._tx("change view", lambda d: d.update(active_view=key))

    def relayout(self, layout: str = "automatic", ids: Iterable[str] | None = None) -> str:
        """Recompute positions; locked devices and devices not in ``ids`` stay put."""
        from . import layout as engine

        topo = self.final()
        only = self.visible_ids() if ids is None else set(ids)
        locked = {n.id for n in topo.nodes.values() if n.locked}
        pos, name = engine.relayout(topo, layout, only=only & set(topo.nodes), locked=locked)

        def mutate(d: dict[str, Any]) -> None:
            d["positions"].update(pos)
            d["layout"] = name

        self._tx("auto layout", mutate)
        return name

    # ------------------------------------------------------------------ #
    # Incremental discovery
    # ------------------------------------------------------------------ #
    def update(self, new: NetworkTopology, *, reason: str | None = None) -> dict[str, Any]:
        """Replace the original by ``original + new evidence``; every edit is kept."""
        from .update import merge

        merged, report = merge(self.original, new, self)
        self.original = merged
        self._final = None
        self._undo.clear()  # an undo must not cross a change of the evidence
        self._redo.clear()
        self.data["original_ref"] = self._ref()
        self._place(report["added"])
        self._log("discovery update", [{"object_type": "device", "object_id": i,
                                        "previous": None, "new": "discovered"}
                                       for i in report["added"]]
                  + [{"object_type": "device", "object_id": i, "previous": "OBSERVED", "new": s}
                     for i, s in report["not_observed"].items()], reason,
                  affected_devices=len(report["added"]) + len(report["not_observed"]))
        return report

    def _place(self, ids: Iterable[str]) -> None:
        from . import layout as engine

        self.data["positions"].update(
            engine.place_new(self.topology(), list(ids), self.data["positions"]))
        self._final = None

    # ------------------------------------------------------------------ #
    # Files
    # ------------------------------------------------------------------ #
    @classmethod
    def create(cls, original: NetworkTopology, *, title: str = "Network Topology",
               layout: str = "automatic", source: str = "api",
               positions: Mapping[str, Mapping[str, float]] | None = None) -> Workspace:
        from . import layout as engine

        if not original.layouts or layout != "automatic" or positions:
            engine.compute(original, layout, positions=positions)
        ws = cls(original, title=title, source=source)
        ws.data["positions"] = {i: dict(n.position) for i, n in original.nodes.items()
                                if n.position}
        ws.data["layout"] = original.layout
        return ws

    @classmethod
    def load(cls, path: str | Path, *, source: str = "cli") -> Workspace:
        """Read a workspace file (from the CLI or saved by the browser editor)."""
        p = Path(path)
        if p.is_dir():
            p = p / WORKSPACE if (p / WORKSPACE).is_file() else p / "Workspace" / WORKSPACE
        data = _read_json(p)
        if not isinstance(data, Mapping):
            raise WorkspaceError(f"{p}: not a workspace")
        doc = validate_document(data)
        embedded = data.get("original")
        sibling = p.resolve().parent / ORIGINAL  # fixed name: no path from the file is used
        if embedded is None:
            if not sibling.is_file():
                raise WorkspaceError(f"{p}: {ORIGINAL} is not next to the workspace and the "
                                     "workspace does not contain it")
            embedded = _read_json(sibling)
        wanted = doc["original_ref"].get("sha256")
        try:
            original = NetworkTopology.from_dict(embedded)
        except (ValueError, TypeError) as exc:
            raise WorkspaceError(f"{p}: {exc}") from exc
        if wanted and checksum(embedded) != wanted:
            raise WorkspaceError(f"{p}: the original topology does not match its checksum: the "
                                 "collected evidence was changed or belongs to another "
                                 "workspace")
        return cls(original, doc, source=source)

    def document(self, embed_original: bool = False) -> dict[str, Any]:
        doc = copy.deepcopy(self.data)
        if embed_original:
            doc["original"] = self.original.to_dict()
        return doc

    def save(self, folder: str | Path) -> dict[str, Path]:
        """Write the workspace files into ``folder`` (created when needed).

        A previous original with other evidence is kept in ``Archive/``.
        """
        out = Path(folder)
        out.mkdir(parents=True, exist_ok=True)
        target = out / ORIGINAL
        if target.is_file():
            try:
                old = _read_json(target)
                if checksum(old) != self.data["original_ref"].get("sha256"):
                    arch = out / "Archive"
                    arch.mkdir(exist_ok=True)
                    name = f"topology_original_{checksum(old)[:12]}.json"
                    (arch / name).write_bytes(target.read_bytes())
            except WorkspaceError:
                (out / f"{ORIGINAL}.unreadable").write_bytes(target.read_bytes())
        written = {"original": target, "workspace": out / WORKSPACE, "final": out / FINAL,
                   "positions": out / "positions.json"}
        _write_json(target, self.original.to_dict())
        _write_json(written["workspace"], self.document())
        _write_json(written["final"], self.final_document())
        _write_json(written["positions"], self.data["positions"])
        for name, value in (("views", self.data["views"]), ("change_history",
                                                            self.data["history"])):
            f = out / f"{name}.json"
            if value:
                _write_json(f, value)
                written[name] = f
            elif f.is_file():
                f.unlink()
        return written


def _diff(before: Mapping[str, Any], after: Mapping[str, Any], sections: Iterable[str]
          ) -> list[dict[str, Any]]:
    """Changed objects with their previous and new values."""
    kinds = {"devices": "device", "manual_devices": "device", "links": "link",
             "manual_links": "link", "positions": "position", "groups": "group",
             "views": "view", "policies": "policy", "preferences": "preference"}
    out = []
    for s in sections:
        b, a = before[s], after[s]
        if isinstance(b, dict) and isinstance(a, dict):
            for key in sorted({*b, *a}):
                if b.get(key) != a.get(key):
                    out.append({"object_type": kinds.get(s, s), "object_id": key,
                                "previous": copy.deepcopy(b.get(key)),
                                "new": copy.deepcopy(a.get(key))})
        elif b != a:
            out.append({"object_type": kinds.get(s, s), "object_id": s,
                        "previous": copy.deepcopy(b), "new": copy.deepcopy(a)})
    return out


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError) as exc:
        raise WorkspaceError(f"{path}: cannot read it: {exc}") from exc


def _write_json(path: Path, data: Any) -> None:
    """Write in one step, so an interrupted run never leaves half a file."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False, default=str),
                   encoding="utf-8")
    tmp.replace(path)


assert {f.name for f in dc_fields(DeviceNode)} >= set(DEVICE_FIELDS)

__all__ = ["DEVICE_FIELDS", "EXPORT_FORMATS", "ICONS", "LINK_FIELDS", "LINK_TYPES", "SCHEMA",
           "SCHEMA_VERSION", "SCOPES", "Workspace", "WorkspaceError", "checksum",
           "validate_document"]

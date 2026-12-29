"""Device classification engine (0.3.3): what a device *is*, with its evidence.

A classification has independent fields - category, family, vendor, model, platform -
plus the **confidence**, the **source** and the **evidence** of the decision. The
network *role* (core, access, ...) is a different thing and lives in
:mod:`.roles`: a Catalyst 9500 is a ``switch`` of the family ``Catalyst 9500``
whatever its role is.

Sources, strongest first:

========================  ==========  ==================================================
Source                    Confidence  Evidence
========================  ==========  ==================================================
``manual``                HIGH        the user said so (workspace, classification file)
``device``                HIGH        the device's own model / OS (it was collected)
``cdp-platform``          MEDIUM      the platform string a neighbor heard over CDP
``lldp-description``      MEDIUM      the LLDP system description
``lldp-med``              MEDIUM      LLDP-MED inventory or capabilities
``capabilities``          LOW         CDP/LLDP capability bits only
========================  ==========  ==================================================

A hostname never classifies a device: it is recorded as secondary evidence, and it
can only raise a LOW decision that agrees with it to MEDIUM. Without evidence the
answer is ``unknown``.

The rules are data (:class:`Rule`); :func:`load_rules` adds user rules (which are
tried first) and custom categories from YAML::

    rules:
      - {pattern: "^ACME-SW", category: switch, vendor: ACME, family: ACME Edge}
      - {pattern: "BadgeReader", category: badge-reader}
    devices:                       # manual classification
      LOBBY-1: {category: badge-reader, vendor: ACME}
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

#: category slug -> (label, plural label)
CATEGORIES: dict[str, tuple[str, str]] = {
    "switch": ("Switch", "Switches"),
    "router": ("Router", "Routers"),
    "firewall": ("Firewall", "Firewalls"),
    "access-point": ("Access Point", "Access Points"),
    "wireless-controller": ("Wireless LAN Controller", "Wireless Controllers"),
    "ip-phone": ("IP Phone", "IP Phones"),
    "load-balancer": ("Load Balancer", "Load Balancers"),
    "server": ("Server", "Servers"),
    "hypervisor": ("Hypervisor", "Hypervisors"),
    "storage": ("Storage", "Storage"),
    "camera": ("Camera", "Cameras"),
    "printer": ("Printer", "Printers"),
    "workstation": ("Workstation", "Workstations"),
    "iot-device": ("IoT Device", "IoT Devices"),
    "security-appliance": ("Security Appliance", "Security Appliances"),
    "wan-appliance": ("WAN Appliance", "WAN Appliances"),
    "sd-wan-edge": ("SD-WAN Edge", "SD-WAN Edges"),
    "virtual-appliance": ("Virtual Appliance", "Virtual Appliances"),
    "cloud": ("Cloud", "Clouds"),
    "internet": ("Internet", "Internet"),
    "wan": ("WAN", "WAN"),
    "isp": ("ISP", "ISPs"),
    "unknown": ("Unknown", "Unknown"),
}
_ALIASES = {"wireless-lan-controller": "wireless-controller", "wlc": "wireless-controller",
            "phone": "ip-phone", "ap": "access-point", "iot": "iot-device", "adc": "load-balancer",
            "sdwan-edge": "sd-wan-edge", "l3-switch": "switch", "lb": "load-balancer",
            "wireless-controllers": "wireless-controller", "switches": "switch"}
#: categories netfish may log in to during a recursive discovery (read-only)
INFRASTRUCTURE = ("switch", "router", "firewall", "wireless-controller", "load-balancer",
                  "sd-wan-edge", "wan-appliance", "security-appliance")
#: end devices of the "endpoints" view presets
ENDPOINTS = ("ip-phone", "camera", "printer", "server", "workstation", "iot-device",
             "hypervisor", "storage")

_SLUG = re.compile(r"[^a-z0-9]+")


def slug(text: object) -> str:
    """``"Catalyst 2960"`` -> ``catalyst-2960`` (comparison key of families, vendors...)."""
    return _SLUG.sub("-", str(text or "").lower()).strip("-")


def category_slug(text: object) -> str:
    s = slug(text)
    if s in CATEGORIES:
        return s
    if s in _ALIASES:
        return _ALIASES[s]
    for key, (label, plural) in CATEGORIES.items():
        if s in (slug(label), slug(plural)):
            return key
    return s or "unknown"


def category_label(cat: str | None, plural: bool = False) -> str:
    known = CATEGORIES.get(cat or "unknown")
    if known:
        return known[1 if plural else 0]
    return str(cat).replace("-", " ").title()


@dataclass(frozen=True)
class Rule:
    """``pattern`` (regex, ignoring case) on a model / platform / description text."""

    pattern: str
    category: str | None = None
    family: str | None = None
    vendor: str | None = None
    platform: str | None = None

    def match(self, text: str) -> re.Match[str] | None:
        return re.search(self.pattern, text, re.IGNORECASE)


def _r(pattern: str, category: str | None, family: str | None, vendor: str | None = "Cisco",
       platform: str | None = None) -> Rule:
    return Rule(pattern, category, family, vendor, platform)


#: Order matters: the first match wins (specific models before generic words).
RULES: tuple[Rule, ...] = (
    # --- Cisco wireless (before the Catalyst 9000 switches: C91xx, C9800)
    _r(r"\bC98\d\d\b|\bC9800|CAT9800", "wireless-controller", "Catalyst 9800 WLC", "Cisco",
       "iosxe"),
    _r(r"AIR-CT\d|\bWLC\b|AIR-WLC|Cisco Controller", "wireless-controller", "AireOS WLC", "Cisco",
       "aireos"),
    _r(r"\bC91\d\d(AX|I|D|E|W)|\bCW91\d\d", "access-point", "Catalyst 9100"),
    _r(r"AIR-?(CAP|LAP|AP|SAP|OEAP|BLE)|Aironet|cisco AP\b", "access-point", "Aironet"),
    # --- Cisco IP phones and endpoints
    _r(r"(IP Phone|CP-)\s*78\d\d", "ip-phone", "Cisco IP Phone 7800"),
    _r(r"(IP Phone|CP-)\s*88\d\d", "ip-phone", "Cisco IP Phone 8800"),
    _r(r"(IP Phone|CP-)\s*79\d\d", "ip-phone", "Cisco IP Phone 7900"),
    _r(r"Cisco IP Phone|\bCP-\d{4}", "ip-phone", "Cisco IP Phone"),
    _r(r"CIVS-IPC|Cisco.*IP Camera", "camera", "Cisco Video Surveillance"),
    # --- Cisco switches
    _r(r"\b(?:IOSv|VIOS)[_-]?L2\b", "switch", "IOSvL2", "Cisco", "ios"),
    _r(r"\bC9200", "switch", "Catalyst 9200", "Cisco", "iosxe"),
    _r(r"\bC9300", "switch", "Catalyst 9300", "Cisco", "iosxe"),
    _r(r"\bC94\d\d", "switch", "Catalyst 9400", "Cisco", "iosxe"),
    _r(r"\bC95\d\d", "switch", "Catalyst 9500", "Cisco", "iosxe"),
    _r(r"\bC96\d\d", "switch", "Catalyst 9600", "Cisco", "iosxe"),
    _r(r"(WS-|\b)C2960", "switch", "Catalyst 2960"),
    _r(r"(WS-|\b)C3560", "switch", "Catalyst 3560"),
    _r(r"(WS-|\b)C3650", "switch", "Catalyst 3650"),
    _r(r"(WS-|\b)C3750", "switch", "Catalyst 3750"),
    _r(r"(WS-|\b)C3850", "switch", "Catalyst 3850"),
    _r(r"(WS-|\b)C45\d\d|cat4500", "switch", "Catalyst 4500"),
    _r(r"(WS-|\b)C65\d\d|cat6500", "switch", "Catalyst 6500"),
    _r(r"\bC68\d\d", "switch", "Catalyst 6800"),
    _r(r"\bC1000-|\bC1000\b", "switch", "Catalyst 1000"),
    _r(r"WS-C(\d{4})", "switch", "Catalyst {0}"),
    _r(r"\bIE-?\d{4}|\bESS-\d{4}", "switch", "Industrial Ethernet"),
    _r(r"\bN2K|Nexus\s?2\d\d\d", "switch", "Nexus 2000", "Cisco", "nxos"),
    _r(r"\bN3K|Nexus\s?3\d\d\d", "switch", "Nexus 3000", "Cisco", "nxos"),
    _r(r"\bN5K|Nexus\s?5\d\d\d", "switch", "Nexus 5000", "Cisco", "nxos"),
    _r(r"\bN7K|\bN77|Nexus\s?7\d\d\d", "switch", "Nexus 7000", "Cisco", "nxos"),
    _r(r"\bN9K|Nexus\s?9\d\d\d", "switch", "Nexus 9000", "Cisco", "nxos"),
    # --- Cisco routers, SD-WAN, firewalls, servers
    _r(r"\bvEdge", "sd-wan-edge", "vEdge", "Cisco", "viptela"),
    _r(r"\bISR-?(\d)\d\d\d|\bISR(\d)", "router", "ISR"),
    _r(r"\bC11\d\d-|\bCISCO(19|29|39)\d\d", "router", "ISR"),
    _r(r"\bASR-?9\d\d\d", "router", "ASR", "Cisco", "iosxr"),
    _r(r"\bASR-?\d", "router", "ASR"),
    _r(r"\bCSR1000", "router", "CSR", "Cisco", "iosxe"),
    _r(r"\bC8\d\d\d|\bC8000", "router", "Catalyst 8000", "Cisco", "iosxe"),
    _r(r"\bFPR-?\d|Firepower|\bFTD\b|\bCSF\d", "firewall", "Cisco Firepower"),
    _r(r"\bASAv?\d*|Adaptive Security", "firewall", "Cisco ASA", "Cisco", "asa"),
    _r(r"\bUCS[CBX]?-|\bUCS\b", "server", "Cisco UCS"),
    _r(r"\bIOSv|\bVIOS", None, "IOSv", "Cisco", "ios"),
    # --- Arista, Juniper, Fortinet, Palo Alto, F5
    _r(r"\bDCS-(\d)\d\d\d|\bvEOS|Arista Networks|\bCCS-7", "switch", "Arista", "Arista", "eos"),
    _r(r"\bSRX\d|\bvSRX", "firewall", "Juniper SRX", "Juniper", "junos"),
    _r(r"\bEX\d{4}|\bQFX\d", "switch", "Juniper EX/QFX", "Juniper", "junos"),
    _r(r"\bMX\d{2,}|\bvMX", "router", "Juniper MX", "Juniper", "junos"),
    _r(r"Juniper", None, "Juniper", "Juniper", "junos"),
    _r(r"FortiGate|\bFGT?-?\d", "firewall", "FortiGate", "Fortinet", "fortios"),
    _r(r"FortiSwitch|\bFS-\d", "switch", "FortiSwitch", "Fortinet"),
    _r(r"FortiAP|\bFAP-", "access-point", "FortiAP", "Fortinet"),
    _r(r"\bPA-\d{3,}|Palo Alto|\bPA-VM", "firewall", "Palo Alto", "Palo Alto Networks", "panos"),
    _r(r"BIG-?IP|\bF5\b", "load-balancer", "BIG-IP", "F5", "bigip"),
    _r(r"NetScaler|Citrix ADC", "load-balancer", "NetScaler", "Citrix"),
    # --- Aruba, HPE, Dell, Extreme, Ubiquiti, MikroTik
    _r(r"\bAP-?\d{3}\b.*Aruba|Aruba.*\bAP-?\d{3}|ArubaOS \(MODEL", "access-point", "Aruba AP",
       "Aruba"),
    _r(r"Aruba.*(70|72|90|92)\d\d.*(Controller|Gateway)|Aruba.*Mobility Controller",
       "wireless-controller", "Aruba Mobility Controller", "Aruba"),
    _r(r"Aruba|ArubaOS-CX|\bJL\d{3}A", "switch", "Aruba", "Aruba"),
    _r(r"LaserJet|OfficeJet|Lexmark|\bBrother\b|Kyocera|\bRICOH|Xerox|JETDIRECT", "printer", None,
       None),
    _r(r"ProCurve|ProVision|Comware|HPE? .*Switch|FlexFabric", "switch", "HPE", "HPE"),
    _r(r"ProLiant|\bDL\d{3}\b", "server", "HPE ProLiant", "HPE"),
    _r(r"PowerEdge", "server", "Dell PowerEdge", "Dell"),
    _r(r"Dell .*(Networking|EMC|OS10|Switch)|PowerSwitch|PowerConnect|Force10", "switch", "Dell",
       "Dell"),
    _r(r"Extreme(XOS| Networks)|EXOS|Summit X|\bVSP-\d|\bERS-\d", "switch", "Extreme Networks",
       "Extreme Networks"),
    _r(r"\bUAP\b|UniFi AP|\bU6-|\bU7-|NanoStation|NanoBeam", "access-point", "Ubiquiti",
       "Ubiquiti"),
    _r(r"EdgeSwitch|\bUSW\b|UniFi Switch", "switch", "Ubiquiti", "Ubiquiti"),
    _r(r"EdgeRouter|EdgeOS|UniFi (Gateway|Dream)", "router", "Ubiquiti", "Ubiquiti"),
    _r(r"Ubiquiti|\bUBNT", None, "Ubiquiti", "Ubiquiti"),
    _r(r"MikroTik.*\bCRS\d|\bCRS\d{3}", "switch", "MikroTik", "MikroTik", "routeros"),
    _r(r"MikroTik|RouterOS|RouterBOARD", "router", "MikroTik", "MikroTik", "routeros"),
    # --- endpoints, storage, virtualization
    _r(r"VMware|ESXi?\b", "hypervisor", "VMware", "VMware"),
    _r(r"Hyper-V|Proxmox|Nutanix|\bKVM\b", "hypervisor", None, None),
    _r(r"NetApp|ONTAP", "storage", "NetApp", "NetApp"),
    _r(r"\bIsilon|PowerStore|PowerScale|Unity XT", "storage", "Dell EMC", "Dell"),
    _r(r"\bAXIS\b", "camera", "Axis", "Axis"),
    _r(r"Hikvision", "camera", "Hikvision", "Hikvision"),
    _r(r"Polycom|\bPoly\b|Yealink|Avaya .*Phone|Grandstream|\bVVX\b", "ip-phone", None, None),
    _r(r"Silver ?Peak|Riverbed|\bVeloCloud", "sd-wan-edge", None, None),
    _r(r"Meraki MX", "sd-wan-edge", "Meraki MX"),
    _r(r"Meraki MR|\bMR\d\d\b", "access-point", "Meraki MR"),
    _r(r"Meraki MS|\bMS\d{3}\b", "switch", "Meraki MS"),
    _r(r"Windows (10|11)\b", "workstation", None, "Microsoft"),
    _r(r"Windows Server|Red Hat|Ubuntu|Debian|CentOS|\bLinux\b", "server", None, None),
    _r(r"\bcisco\b", None, None),
)
_USER_RULES: list[Rule] = []

OS_VENDOR = {"ios": "Cisco", "iosxe": "Cisco", "iosxr": "Cisco", "nxos": "Cisco",
             "asa": "Cisco", "ftd": "Cisco", "aireos": "Cisco", "eos": "Arista",
             "junos": "Juniper", "bigip": "F5", "f5": "F5", "panos": "Palo Alto Networks",
             "fortios": "Fortinet"}
_OS_CATEGORY = {"nxos": "switch", "eos": "switch", "iosxr": "router", "asa": "firewall",
                "ftd": "firewall", "panos": "firewall", "fortios": "firewall",
                "bigip": "load-balancer", "f5": "load-balancer", "aireos": "wireless-controller"}
_OS_LABEL = {"iosxe": "IOS-XE", "ios": "IOS", "nxos": "NX-OS", "iosxr": "IOS-XR", "eos": "EOS",
             "asa": "ASA", "ftd": "FTD", "junos": "Junos", "bigip": "TMOS", "f5": "TMOS",
             "panos": "PAN-OS", "fortios": "FortiOS", "aireos": "AireOS", "routeros": "RouterOS",
             "viptela": "Viptela OS"}

#: hostname words (secondary evidence only)
_HOSTNAME_HINTS: tuple[tuple[str, str], ...] = (
    (r"(^|[-_.])W?AP[-_]?\d", "access-point"), (r"^SEP[0-9A-F]{12}", "ip-phone"),
    (r"PHONE", "ip-phone"), (r"(^|[-_.])(FW|FIREWALL)", "firewall"),
    (r"WLC", "wireless-controller"), (r"(^|[-_.])(LB|F5|BIGIP)", "load-balancer"),
    (r"(^|[-_.])(SRV|SERVER|ESX)", "server"), (r"(^|[-_.])(CAM|CAMERA)", "camera"),
    (r"(^|[-_.])(PRN|PRINTER)", "printer"), (r"(^|[-_.])(RTR|ROUTER)", "router"),
    (r"(^|[-_.])(SW|SWITCH|CORE|DIST|ACC|ACCESS|LEAF|SPINE)", "switch"))

_MODEL_TOKEN = re.compile(
    r"\b(C9\d{3}[A-Z0-9][A-Z0-9-]*|WS-C\d{4}\S*|N\dK-\S+|AIR-\S+|CW91\d\d\S*|CP-\d{4}\S*|"
    r"C8\d{3}\S*|ISR\d{3,4}\S*|ASR\S*\d+\S*|DCS-\S+|FortiGate-\S+|PA-\d{3,}\S*|EX\d{4}\S*|"
    r"QFX\d+\S*|SRX\d+\S*|FPR-?\d{4}\S*)", re.IGNORECASE)


@dataclass
class Evidence:
    """Everything known about one device that can classify it."""

    model: str | None = None  # from the device itself (show version / show inventory)
    os: str | None = None  # from the device itself
    cdp_platform: str | None = None
    lldp_description: str | None = None
    lldp_med: str | None = None
    capabilities: list[str] = field(default_factory=list)
    hostname: str | None = None


@dataclass
class Classification:
    category: str = "unknown"
    family: str | None = None
    vendor: str | None = None
    model: str | None = None
    platform: str | None = None
    #: HIGH | MEDIUM | LOW | NONE
    confidence: str = "NONE"
    source: str = "none"
    evidence: list[str] = field(default_factory=list)


def match_rule(text: str | None) -> tuple[Rule, str | None] | None:
    """The first rule for ``text`` and its family (with ``{0}`` filled in)."""
    if not text:
        return None
    for rule in (*_USER_RULES, *RULES):
        m = rule.match(text)
        if m:
            fam = rule.family
            if fam and "{" in fam:
                fam = fam.format(*(g or "" for g in m.groups()))
            return rule, fam
    return None


def capability_category(caps: Iterable[str]) -> str | None:
    """Category from CDP words or LLDP capability letters; ``None`` when they say little.

    "Station only" / "Host" means an end device of some kind: it is not evidence of a
    server, so it does not classify.
    """
    c = {str(x).lower() for x in caps}
    if c & {"trans-bridge", "w", "wlan", "wlan-access-point"}:
        return "access-point"
    if c & {"phone", "t", "telephone"}:
        return "ip-phone"
    if c & {"switch", "b", "bridge"}:
        return "switch"
    if c & {"router", "r"}:
        return "router"
    return None


def hostname_hint(hostname: str | None) -> str | None:
    if not hostname:
        return None
    for pattern, cat in _HOSTNAME_HINTS:
        if re.search(pattern, hostname, re.IGNORECASE):
            return cat
    return None


def clean_model(platform: str | None) -> str | None:
    """``"cisco C9300-48P"`` -> ``C9300-48P``."""
    if not platform:
        return None
    text = re.sub(r"^\s*cisco\s+(?!IP Phone)", "", str(platform).strip(), flags=re.IGNORECASE)
    return text or None


def classify(ev: Evidence) -> Classification:
    out = Classification()
    texts = [("device", "HIGH", "model", ev.model, clean_model(ev.model)),
             ("cdp-platform", "MEDIUM", "CDP platform", ev.cdp_platform,
              clean_model(ev.cdp_platform)),
             ("lldp-med", "MEDIUM", "LLDP-MED", ev.lldp_med, ev.lldp_med),
             ("lldp-description", "MEDIUM", "LLDP system description", ev.lldp_description, None)]
    for source, conf, label, text, model in texts:
        if not text:
            continue
        if model is None:
            tok = _MODEL_TOKEN.search(text)
            model = tok.group(1).rstrip(",;)") if tok else None
        out.model = out.model or model
        hit = match_rule(text)
        if hit is None:
            continue
        rule, fam = hit
        out.vendor = out.vendor or rule.vendor
        out.family = out.family or fam
        out.platform = out.platform or rule.platform
        if rule.category:
            out.evidence.append(f"{label} {text[:80]!r} matches {category_label(rule.category)}"
                                + (f" / {fam}" if fam else ""))
            if out.category == "unknown":
                out.category, out.confidence, out.source = rule.category, conf, source
            elif out.category != rule.category:
                out.evidence.append(f"conflicting evidence: {label} suggests "
                                    f"{category_label(rule.category)} (kept: {out.source})")
    os_name = (ev.os or "").lower()
    if os_name in ("unknown", ""):
        os_name = ""
    if os_name:
        out.platform = os_name
        out.vendor = out.vendor or OS_VENDOR.get(os_name)
        cat = _OS_CATEGORY.get(os_name)
        if cat and out.category == "unknown":
            out.category, out.confidence, out.source = cat, "MEDIUM", "device"
            out.evidence.append(f"operating system {_OS_LABEL.get(os_name, os_name)}")
    cap = capability_category(ev.capabilities)
    if cap:
        out.evidence.append(f"capabilities {' '.join(map(str, ev.capabilities))} suggest "
                            f"{category_label(cap)}")
        if out.category == "unknown":
            out.category, out.confidence, out.source = cap, "LOW", "capabilities"
    hint = hostname_hint(ev.hostname)
    if hint:
        agrees = hint == out.category
        out.evidence.append(f"hostname {ev.hostname!r} suggests {category_label(hint)} "
                            "(secondary evidence" + ("" if agrees else ", not used") + ")")
        if agrees and out.confidence == "LOW":
            out.confidence = "MEDIUM"
    return out


def classify_text(text: str | None) -> Classification:
    return classify(Evidence(cdp_platform=text))


def os_label(os_name: str | None) -> str | None:
    return _OS_LABEL.get(os_name or "", os_name)


# --------------------------------------------------------------------------- #
# User rules and manual classification
# --------------------------------------------------------------------------- #
_MANUAL_KEYS = {"category", "family", "vendor", "model", "platform"}


def register(rule: Rule) -> None:
    """Add a rule tried before the built-in ones."""
    re.compile(rule.pattern)
    _USER_RULES.append(rule)


def reset_user_rules() -> None:
    _USER_RULES.clear()


def load_rules(path: str | Path) -> dict[str, dict[str, str]]:
    """Register the rules of a classification YAML; returns its manual ``devices:``."""
    import yaml

    p = Path(path)
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8-sig")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise ValueError(f"{p}: cannot read the classification file: {exc}") from exc
    if not isinstance(data, Mapping) or set(data) - {"rules", "devices"}:
        raise ValueError(f"{p}: expected 'rules:' and/or 'devices:'")
    rules = []
    for i, r in enumerate(data.get("rules") or []):
        if not isinstance(r, Mapping) or not r.get("pattern") or \
                set(r) - {"pattern", "category", "family", "vendor", "platform"}:
            raise ValueError(f"{p}: rules[{i}]: needs 'pattern' and only category, family, "
                             "vendor or platform")
        try:
            re.compile(str(r["pattern"]))
        except re.error as exc:
            raise ValueError(f"{p}: rules[{i}]: invalid pattern: {exc}") from exc
        rules.append(Rule(str(r["pattern"]), category_slug(r["category"]) if r.get("category")
                          else None, r.get("family"), r.get("vendor"), r.get("platform")))
    manual: dict[str, dict[str, str]] = {}
    for name, v in (data.get("devices") or {}).items():
        if not isinstance(v, Mapping) or set(v) - _MANUAL_KEYS:
            raise ValueError(f"{p}: devices.{name}: only {', '.join(sorted(_MANUAL_KEYS))}")
        manual[str(name)] = {k: category_slug(x) if k == "category" else str(x)
                             for k, x in v.items()}
    _USER_RULES[:0] = rules
    return manual


__all__ = ["CATEGORIES", "ENDPOINTS", "INFRASTRUCTURE", "RULES", "Classification", "Evidence",
           "Rule", "capability_category", "category_label", "category_slug", "classify",
           "classify_text", "clean_model", "hostname_hint", "load_rules", "match_rule",
           "os_label", "register", "reset_user_rules", "slug"]

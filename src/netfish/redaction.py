"""Sensitive data protection: *original*, *redacted* and *sanitized* evidence.

* **Original** - the raw evidence in a snapshot, untouched. Protect it with
  file-system permissions; netfish never rewrites it.
* **Redacted** (:func:`redact`) - known secrets are masked: passwords, enable
  secrets, TACACS+/RADIUS keys, SNMP communities and SNMPv3 keys, local
  password hashes, BGP/OSPF/EIGRP/key-chain authentication keys, IPsec/ISAKMP
  pre-shared keys, API tokens and PEM private keys. Logs and every report are
  redacted.
* **Sanitized** (:class:`Sanitizer`) - redacted, *and* hostnames, IPv4/IPv6
  and MAC addresses and serial numbers are replaced by stable placeholders
  (``HOST-0001``, ``IPV4-0001`` ...), so a report can be shared outside the
  organization. The same value always gets the same placeholder within one
  report, so the evidence stays readable.

Limitations: redaction is pattern based. It covers the common Cisco IOS /
IOS-XE / NX-OS / EOS / Junos syntax, but it **cannot guarantee** that every
secret in every vendor's output is found (free-text descriptions, banners,
unusual syntax). Review sanitized output before sharing it.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Iterable, Mapping
from typing import Any, Literal

RedactionMode = Literal["redacted", "sanitized"]
MODES: tuple[str, ...] = ("redacted", "sanitized")

MASK = "***"

_SECRET_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # PEM private keys (whole block)
    (re.compile(r"-----BEGIN ([A-Z0-9 ]*)PRIVATE KEY-----.*?-----END \1PRIVATE KEY-----",
                re.DOTALL), r"-----BEGIN \1PRIVATE KEY-----***-----END \1PRIVATE KEY-----"),
    # HTTP bearer / token headers
    (re.compile(r"(?i)\b(authorization[ \t]*:[ \t]*(?:bearer|basic|token))[ \t]+\S+"),
     r"\1 ***"),
    # key=value / key: value pairs
    (re.compile(r"(?i)\b(password|passwd|secret|token|api[_-]?key|community|passphrase|"
                r"pre-shared-key|psk)([ \t]*[=:][ \t]*)(['\"]?)[^\s'\",;]+"), r"\1\2\3***"),
    # SNMPv3 users: "snmp-server user U G v3 auth sha AUTH priv aes 128 PRIV"
    (re.compile(r"(?i)\b(auth[ \t]+(?:md5|sha\S*))[ \t]+\S+"), r"\1 ***"),
    (re.compile(r"(?i)\b(priv[ \t]+(?:des\S*|3des|aes(?:[ \t]+\d+)?))[ \t]+\S+"), r"\1 ***"),
    # key strings of key chains, OSPF/IS-IS/EIGRP/HSRP authentication
    (re.compile(r"(?i)\b(key-string|authentication-key|authentication[ \t]+text)"
                r"([ \t]+\d{1,2})?[ \t]+\S+"), r"\1\2 ***"),
    (re.compile(r"(?i)\b(message-digest-key[ \t]+\d+[ \t]+md5)([ \t]+\d{1,2})?[ \t]+\S+"),
     r"\1\2 ***"),
    # IPsec / ISAKMP pre-shared keys
    (re.compile(r"(?i)\b(crypto[ \t]+isakmp[ \t]+key)([ \t]+\d{1,2})?[ \t]+\S+"), r"\1\2 ***"),
    (re.compile(r"(?i)\b(pre-shared-key(?:[ \t]+(?:local|remote))?)([ \t]+\d{1,2})?[ \t]+"
                r"(?!address\b)\S+"), r"\1\2 ***"),
    # TACACS+/RADIUS server keys, on the server line or indented in a server block
    (re.compile(r"(?im)^([ \t]*(?:tacacs-server|radius-server|tacacs[ \t]+server|"
                r"radius[ \t]+server|server-private)\b[^\n]*?\bkey)([ \t]+\d{1,2})?[ \t]+\S+"),
     r"\1\2 ***"),
    (re.compile(r"(?im)^([ \t]+key)([ \t]+[0-7])?[ \t]+(?!chain\b)(?!\d+[ \t]*$)\S+"),
     r"\1\2 ***"),
    # EOS named hash algorithms (do not expose the hash after the algorithm).
    (re.compile(r"(?i)\b(secret|password)([ \t]+(?:sha512|sha256|md5))[ \t]+\S+"),
     r"\1\2 ***"),
    # Plain line passwords (IOS line blocks).
    (re.compile(r"(?im)^([ \t]+password)[ \t]+(?!\d{1,2}[ \t])\S+"),
     r"\1 ***"),
    # Cisco config: "secret 9 $9$...", "password 7 0822...", "key 7 ..."
    (re.compile(r"(?i)(?<![\w-])(secret|password|key)([ \t]+\d{1,2})[ \t]+(?!\*\*\*)\S+"),
     r"\1\2 ***"),
    # "enable secret X", "username u ... password X" without an encryption type
    (re.compile(r"(?im)^([ \t]*(?:enable|username[ \t]+\S+[^\n]*?)[ \t]+(?:secret|password))"
                r"[ \t]+(?!\d{1,2}[ \t])\S+"), r"\1 ***"),
    # BGP neighbor passwords without type: "neighbor 10.0.0.1 password X"
    (re.compile(r"(?i)\b(neighbor[ \t]+\S+[ \t]+password)[ \t]+(?!\d{1,2}[ \t])\S+"),
     r"\1 ***"),
    # SNMP communities (IOS / NX-OS / EOS)
    (re.compile(r"(?i)\b(snmp-server[ \t]+community)[ \t]+\S+"), r"\1 ***"),
    # Junos quoted secrets
    (re.compile(r'(?i)\b(encrypted-password|secret|authentication-key)[ \t]+"[^"\n]*"'),
     r'\1 "***"'),
]


def redact(text: str) -> str:
    """Mask known secrets in ``text``. Pattern based: see the module limitations."""
    for pattern, repl in _SECRET_PATTERNS:
        text = pattern.sub(repl, text)
    return text


_IPV4 = re.compile(r"(?<![\w.])(\d{1,3}(?:\.\d{1,3}){3})(?![\w.]*\d)")
_IPV6 = re.compile(r"(?<![\w:])((?:[0-9A-Fa-f]{1,4}:){2,7}[0-9A-Fa-f]{0,4}|"
                   r"(?:[0-9A-Fa-f]{1,4}:){1,6}:[0-9A-Fa-f]{1,4}|::[0-9A-Fa-f]{1,4}"
                   r"(?::[0-9A-Fa-f]{1,4})*)(?![\w:])")
_MAC = re.compile(r"(?<![\w.:-])((?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}|"
                  r"(?:[0-9A-Fa-f]{4}\.){2}[0-9A-Fa-f]{4})(?![\w.:-])")
_SERIAL_LINES = re.compile(
    r"(?im)((?:processor board id|system serial number|serial number|serial num|"
    r"chassis serial number|sn)\s*[:#]?\s*)"
    r"(?!(?:SERIAL|HOST|IPV4|IPV6|MAC)-\d{4})([A-Z0-9][A-Z0-9-]{5,})")
_KEEP_V4 = {"0.0.0.0", "255.255.255.255", "127.0.0.1"}


def _is_mask(addr: str) -> bool:
    """Netmasks and wildcard masks carry no identity: keep them."""
    try:
        value = int(ipaddress.IPv4Address(addr))
    except ValueError:
        return False
    bits = f"{value:032b}"
    return "01" not in bits or "10" not in bits


class Sanitizer:
    """Replace identifying values with stable placeholders (after redaction)."""

    def __init__(self, hostnames: Iterable[str] = (), serials: Iterable[str] = ()) -> None:
        self._maps: dict[str, dict[str, str]] = {}
        self._hosts = sorted({h for h in hostnames if h and len(h) > 1}, key=len, reverse=True)
        self._serials = sorted({s for s in serials if s and len(s) > 3}, key=len, reverse=True)
        for h in self._hosts:
            self._token("HOST", h)
        for s in self._serials:
            self._token("SERIAL", s)

    def _token(self, kind: str, value: str) -> str:
        table = self._maps.setdefault(kind, {})
        key = value.lower() if kind in ("HOST", "MAC", "IPV6") else value
        if key not in table:
            table[key] = f"{kind}-{len(table) + 1:04d}"
        return table[key]

    def mapping(self) -> dict[str, dict[str, str]]:
        """placeholder tables (keep private: they undo the sanitization)."""
        return {k: dict(v) for k, v in self._maps.items()}

    def text(self, value: str) -> str:
        out = redact(value)
        for host in self._hosts:
            out = re.sub(rf"(?i)(?<![\w.-]){re.escape(host)}(?![\w-])",
                         self._token("HOST", host), out)
        for serial in self._serials:
            out = re.sub(rf"(?<![\w-]){re.escape(serial)}(?![\w-])",
                         self._token("SERIAL", serial), out)
        out = _SERIAL_LINES.sub(lambda m: m.group(1) + self._token("SERIAL", m.group(2)), out)
        out = _MAC.sub(lambda m: self._token("MAC", m.group(1)), out)
        out = _IPV4.sub(self._v4, out)
        out = _IPV6.sub(self._v6, out)
        return out

    def _v4(self, m: re.Match[str]) -> str:
        addr = m.group(1)
        try:
            ipaddress.IPv4Address(addr)
        except ValueError:
            return addr
        if addr in _KEEP_V4 or _is_mask(addr):
            return addr
        return self._token("IPV4", addr)

    def _v6(self, m: re.Match[str]) -> str:
        addr = m.group(1)
        try:
            ipaddress.IPv6Address(addr)
        except ValueError:
            return addr
        return self._token("IPV6", addr)


def scrub(value: Any, mode: RedactionMode = "redacted",
          sanitizer: Sanitizer | None = None) -> Any:
    """Redact (or sanitize) every string, and every key, of a JSON-like structure."""
    if mode not in MODES:
        raise ValueError(f"unknown redaction mode {mode!r}; use {', '.join(MODES)}")
    if mode == "sanitized" and sanitizer is None:
        sanitizer = Sanitizer()

    def clean(text: str) -> str:
        return sanitizer.text(text) if sanitizer is not None and mode == "sanitized" \
            else redact(text)

    def walk(v: Any) -> Any:
        if isinstance(v, str):
            return clean(v)
        if isinstance(v, Mapping):
            return {clean(str(k)) if mode == "sanitized" else str(k): walk(x)
                    for k, x in v.items()}
        if isinstance(v, (list, tuple)):
            return [walk(x) for x in v]
        return v

    return walk(value)


__all__ = ["MASK", "MODES", "RedactionMode", "Sanitizer", "redact", "scrub"]

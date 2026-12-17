"""Counter Delta Engine: PRE/POST interface counters with elapsed time and thresholds.

For every interface and counter present in PRE and POST it computes the PRE and
POST values, the delta, the elapsed time, the rate per second and evaluates the
threshold of the :class:`~netfish.semantic.policy.AssurancePolicy`.

Rules that keep the result honest:

* a counter that **decreased** is never an improvement: it is a reset (device
  reloaded, counters cleared) or a possible rollover, and the delta is not
  measurable -> ``UNVERIFIED`` (unless the POST value alone already exceeds the
  threshold: those events happened after the reset, inside the window);
* a counter missing on one side, or with values of different types/units, is
  ``UNVERIFIED``;
* counters without a threshold (packets, bytes...) are ``INFO``: reported, not
  judged.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .policy import AssurancePolicy
from .status import SemanticStatus

#: keys of a counters entry that are not counters
_NOT_COUNTERS = {"last_clearing"}
_U32 = 2 ** 32


@dataclass
class CounterDelta:
    device: str
    interface: str
    counter: str
    source: str
    pre: Any = None
    post: Any = None
    delta: int | None = None
    elapsed: float | None = None
    rate: float | None = None
    threshold: dict[str, Any] | None = None
    #: PASS, WARNING, FAIL, CHANGE, UNVERIFIED or INFO (no threshold)
    result: str = "INFO"
    #: RESET, REBOOT, ROLLOVER?, MISSING, UNITS or None
    condition: str | None = None
    note: str = ""

    @property
    def status(self) -> SemanticStatus:
        if self.result == "INFO":
            return SemanticStatus.NOT_APPLICABLE
        return SemanticStatus(self.result)

    def to_dict(self) -> dict[str, Any]:
        return {"device": self.device, "interface": self.interface, "counter": self.counter,
                "source": self.source, "pre": self.pre, "post": self.post,
                "delta": self.delta, "elapsed": None if self.elapsed is None else
                round(self.elapsed, 3), "rate": None if self.rate is None else
                round(self.rate, 6), "threshold": self.threshold, "result": self.result,
                "condition": self.condition, "note": self.note}


def _is_counter(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def counter_deltas(device: str, pre: Mapping[str, Mapping[str, Any]],
                   post: Mapping[str, Mapping[str, Any]], *, elapsed: float | None,
                   rebooted: bool | None, policy: AssurancePolicy,
                   source: str = "show interfaces") -> list[CounterDelta]:
    """Deltas of every counter of every interface (``interface -> counter -> value``)."""
    out: list[CounterDelta] = []
    for intf in sorted(set(pre) | set(post)):
        if policy.interface_ignored(intf):
            continue
        a, b = pre.get(intf), post.get(intf)
        if a is None or b is None:
            side = "POST" if b is None else "PRE"
            out.append(CounterDelta(device, intf, "*", source, result="UNVERIFIED",
                                    condition="MISSING",
                                    note=f"interface counters missing in {side}"))
            continue
        cleared = (a.get("last_clearing") or None) != (b.get("last_clearing") or None) and \
            b.get("last_clearing") not in (None, "never")
        for name in sorted((set(a) | set(b)) - _NOT_COUNTERS):
            th = policy.counter_threshold(intf, name)
            row = CounterDelta(device, intf, name, source, a.get(name), b.get(name),
                               elapsed=elapsed, threshold=th.to_dict() if th else None)
            out.append(row)
            va, vb = a.get(name), b.get(name)
            if va is None or vb is None:
                row.result, row.condition = "UNVERIFIED", "MISSING"
                row.note = f"counter missing in {'POST' if vb is None else 'PRE'}"
                continue
            if not (_is_counter(va) and _is_counter(vb)):
                row.result, row.condition = "UNVERIFIED", "UNITS"
                row.note = f"incompatible values/units ({type(va).__name__} vs " \
                           f"{type(vb).__name__})"
                continue
            reset = "REBOOT" if rebooted else "RESET" if cleared else None
            if reset is None and vb < va:
                if va < _U32 <= va * 2:  # large 32-bit value wrapping
                    row.condition = "ROLLOVER?"
                    row.note = (f"counter decreased; a 32-bit rollover would mean "
                                f"{vb + _U32 - va} events, but a reset cannot be ruled out")
                else:
                    row.condition = "RESET"
                    row.note = "counter decreased without a recorded reload or clear"
            elif reset is not None:
                row.condition = reset
                row.note = ("device reloaded during the window" if reset == "REBOOT" else
                            "counters were cleared during the window")
            if row.condition is not None:
                # delta not measurable; the POST value counts events since the reset
                if th is not None and th.max_delta is not None and vb > th.max_delta:
                    row.result = th.severity.value
                    row.note += f"; at least {vb} since the reset (limit {th.max_delta:g})"
                else:
                    row.result = "UNVERIFIED" if th is not None else "INFO"
                    row.note += "; delta not measurable"
                continue
            row.delta = vb - va
            if elapsed and elapsed > 0:
                row.rate = row.delta / elapsed
            if th is None:
                row.result = "INFO"
                continue
            exceeded = []
            if th.max_delta is not None and row.delta > th.max_delta:
                exceeded.append(f"delta {row.delta} > {th.max_delta:g}")
            if th.max_rate is not None:
                if row.rate is None:
                    row.result, row.note = "UNVERIFIED", "elapsed time unknown: no rate"
                    continue
                if row.rate > th.max_rate:
                    exceeded.append(f"rate {row.rate:.3f}/s > {th.max_rate:g}/s")
            row.result = th.severity.value if exceeded else "PASS"
            row.note = "; ".join(exceeded)
    return out


__all__ = ["CounterDelta", "counter_deltas"]

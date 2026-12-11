"""Diálogos: respuestas automáticas a preguntas del equipo.

Un :class:`Dialog` es una lista ordenada de :class:`Statement`. Mientras se
espera el prompt, si la salida coincide con el patrón de un statement se
ejecuta su acción (enviar texto o llamar a una función) y se sigue
esperando. Ejemplo::

    from netfish.session import Dialog, Statement

    reply = Dialog([
        Statement(r"Destination filename \\[.*\\]\\?", action=""),          # Enter
        Statement(r"Do you want to over write\\? \\[confirm\\]", action="y", eol=False),
    ])
    dev.execute("copy running-config flash:backup.cfg", reply=reply)

En el texto de ``action`` se pueden usar marcadores del contexto de la sesión:
``{username}``, ``{password}``, ``{enable_password}``, ``{hostname}``. Los
valores secretos nunca se escriben en el log.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Union, cast

if TYPE_CHECKING:
    from .session import CliSession

#: Acción: texto a enviar, ``None`` (sólo reconocer) o ``f(session, match)``.
#: Si la función devuelve un ``str`` se envía como línea.
Action = Union[str, None, Callable[["CliSession", "re.Match[str]"], Any]]  # noqa: UP007


@dataclass
class Statement:
    """Un par *patrón -> acción* dentro de un diálogo.

    * ``pattern``: regex que se busca en la salida pendiente.
    * ``action``: texto (con marcadores ``{...}``), ``None`` o función.
    * ``eol``: añadir fin de línea al texto enviado (``False`` para ``y`` sin Enter).
    * ``loop_continue``: tras responder, seguir esperando el prompt. Si es
      ``False`` el diálogo termina en cuanto aparece este patrón.
    * ``reset_timer``: reiniciar el timeout al responder (útil en procesos largos).
    * ``max_hits``: veces máximas que puede dispararse (evita bucles infinitos).
    * ``keep_match``: ``False`` elimina de la salida el texto que coincidió.
    """

    pattern: str | re.Pattern[str]
    action: Action = None
    eol: bool = True
    loop_continue: bool = True
    reset_timer: bool = True
    max_hits: int | None = 10
    name: str = ""
    #: ``False`` quita el texto que coincidió de la salida (p.ej. ``--More--``).
    keep_match: bool = True
    regex: re.Pattern[str] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self.regex = (
            self.pattern if isinstance(self.pattern, re.Pattern)
            else re.compile(self.pattern, re.IGNORECASE)
        )
        if not self.name:
            self.name = self.regex.pattern


class Dialog:
    """Conjunto ordenado de statements. Se combinan con ``+``.

    En una combinación ``a + b`` los statements de ``a`` tienen prioridad (se
    evalúan primero) y un statement de ``b`` con el mismo patrón se descarta.
    """

    def __init__(
        self, statements: Iterable[Statement | tuple[Any, ...] | dict[str, Any]] = ()
    ) -> None:
        self.statements: list[Statement] = []
        for st in statements:
            self.append(st)

    def append(self, st: Statement | tuple[Any, ...] | dict[str, Any]) -> Dialog:
        if isinstance(st, tuple):
            st = Statement(*st)
        elif isinstance(st, dict):
            st = Statement(**st)
        if all(s.regex.pattern != st.regex.pattern for s in self.statements):
            self.statements.append(st)
        return self

    def __add__(self, other: Dialog | None) -> Dialog:
        merged = Dialog(self.statements)
        if other is not None:
            for st in other.statements:
                merged.append(st)
        return merged

    def __radd__(self, other: Dialog | None) -> Dialog:
        return (other + self) if other is not None else Dialog(self.statements)

    def __iter__(self) -> Iterator[Statement]:
        return iter(self.statements)

    def __len__(self) -> int:
        return len(self.statements)

    def __repr__(self) -> str:
        return f"Dialog({[s.name for s in self.statements]})"

    @classmethod
    def from_replies(cls, replies: dict[str, str] | None) -> Dialog:
        """Atajo: ``{"patrón": "respuesta"}`` -> Dialog (útil desde YAML/CLI)."""
        return cls(Statement(p, action=a) for p, a in (replies or {}).items())


def as_dialog(reply: Dialog | dict[str, str] | Iterable[Any] | None) -> Dialog | None:
    """Acepta un Dialog, un dict ``{patrón: respuesta}`` o una lista de statements."""
    if reply is None or isinstance(reply, Dialog):
        return reply
    if isinstance(reply, dict):
        return Dialog.from_replies(reply)
    return Dialog(cast("Iterable[Statement]", reply))

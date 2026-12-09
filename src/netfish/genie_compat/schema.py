"""Motor de esquemas compatible con la *sintaxis* que usan los parsers de Genie.

Implementación propia (no deriva del código de pyATS). Soporta los
constructores que aparecen en ``genie.libs.parser``: ``Any``, ``Optional``,
``Or``, ``And``, ``Use``, ``Default``, ``ListOf`` y ``Schema``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any as _Any


class SchemaError(Exception):
    """Error base de validación."""


class SchemaTypeError(SchemaError, TypeError):
    pass


class SchemaMissingKeyError(SchemaError, KeyError):
    pass


class SchemaUnsupportedKeyError(SchemaError, KeyError):
    pass


class SchemaEmptyParserError(SchemaError):
    """El parser no devolvió datos."""


class _Wrapper:
    def __init__(self, *args: _Any, **kwargs: _Any) -> None:
        self.args = args
        self.kwargs = kwargs
        self.schema: _Any = args[0] if args else None

    def __repr__(self) -> str:
        return f"{type(self).__name__}({', '.join(map(repr, self.args))})"

    def __hash__(self) -> int:
        return hash((type(self).__name__, tuple(repr(a) for a in self.args)))

    def __eq__(self, other: object) -> bool:
        return type(self) is type(other) and repr(self) == repr(other)


class Any(_Wrapper):  # noqa: A001 - nombre exigido por la sintaxis de Genie
    """Comodín: como clave casa con cualquier clave; como valor, con cualquier valor."""


class Optional(_Wrapper):
    """Clave opcional: ``Optional('description'): str``."""


class Or(_Wrapper):
    pass


class And(_Wrapper):
    pass


class Use(_Wrapper):
    """Transforma el valor: ``Use(int)``."""


class Default(_Wrapper):
    """``Default(schema, valor)``: si falta la clave se usa ``valor``."""


class ListOf(_Wrapper):
    """Lista cuyos elementos cumplen ``schema``."""


class Schema(_Wrapper):
    def validate(self, data: _Any) -> _Any:
        return validate(self.schema, data)


def _key_matches(skey: _Any, key: _Any) -> bool:
    if isinstance(skey, Any):
        return True
    if isinstance(skey, Optional | Default):
        return _key_matches(skey.schema, key)
    if isinstance(skey, Or):
        return any(_key_matches(s, key) for s in skey.args)
    if isinstance(skey, type):
        return isinstance(key, skey)
    return bool(skey == key)


def validate(schema: _Any, data: _Any, path: str = "") -> _Any:  # noqa: C901
    where = path or "<raíz>"
    if isinstance(schema, Schema):
        return validate(schema.schema, data, path)
    if isinstance(schema, Any):
        return data
    if isinstance(schema, Optional | Default):
        return validate(schema.schema, data, path)
    if isinstance(schema, Use):
        try:
            return schema.schema(data)
        except Exception as exc:
            raise SchemaTypeError(f"{where}: Use({schema.schema!r}) falló: {exc}") from exc
    if isinstance(schema, Or):
        errors = []
        for s in schema.args:
            try:
                return validate(s, data, path)
            except SchemaError as exc:
                errors.append(str(exc))
        raise SchemaTypeError(f"{where}: ninguna opción de Or casó ({'; '.join(errors)})")
    if isinstance(schema, And):
        for s in schema.args:
            data = validate(s, data, path)
        return data
    if isinstance(schema, ListOf):
        if not isinstance(data, list):
            raise SchemaTypeError(f"{where}: se esperaba lista, llegó {type(data).__name__}")
        return [validate(schema.schema, item, f"{path}[{i}]") for i, item in enumerate(data)]
    if isinstance(schema, Mapping):
        return _validate_dict(schema, data, path)
    if isinstance(schema, list | tuple | set | frozenset):
        if not isinstance(data, type(schema)):
            raise SchemaTypeError(f"{where}: se esperaba {type(schema).__name__}")
        if not schema:
            return data
        out = []
        for i, item in enumerate(data):
            for s in schema:
                try:
                    out.append(validate(s, item, f"{path}[{i}]"))
                    break
                except SchemaError:
                    continue
            else:
                raise SchemaTypeError(f"{where}[{i}]: elemento {item!r} no cumple el esquema")
        return type(data)(out)
    if isinstance(schema, type):
        if schema is float and isinstance(data, int) and not isinstance(data, bool):
            return data
        if not isinstance(data, schema):
            raise SchemaTypeError(
                f"{where}: se esperaba {schema.__name__}, llegó {type(data).__name__} ({data!r})"
            )
        return data
    if isinstance(schema, Callable):  # type: ignore[arg-type]
        if not schema(data):
            raise SchemaTypeError(f"{where}: {schema!r}({data!r}) es falso")
        return data
    if schema != data:
        raise SchemaTypeError(f"{where}: se esperaba {schema!r}, llegó {data!r}")
    return data


def _validate_dict(schema: Mapping[_Any, _Any], data: _Any, path: str) -> dict[_Any, _Any]:
    if not isinstance(data, Mapping):
        raise SchemaTypeError(f"{path or '<raíz>'}: se esperaba dict, llegó {type(data).__name__}")
    literal = [k for k in schema if not isinstance(k, Any | Optional | Default | Or)
               and not isinstance(k, type)]
    optional = [k for k in schema if isinstance(k, Optional | Default | Or)]
    wildcard = [k for k in schema if isinstance(k, Any | type)]
    out: dict[_Any, _Any] = {}
    for key, value in data.items():
        sub = f"{path}.{key}" if path else str(key)
        for group in (literal, optional, wildcard):
            match = next((k for k in group if _key_matches(k, key)), None)
            if match is not None:
                out[key] = validate(schema[match], value, sub)
                break
        else:
            raise SchemaUnsupportedKeyError(f"{sub}: clave no permitida por el esquema")
    for k in literal:
        if k not in data:
            raise SchemaMissingKeyError(f"{path}.{k}" if path else str(k))
    for k in optional:
        if isinstance(k, Default) and len(k.args) > 1 and k.schema not in out:
            out[k.schema] = k.args[1]
    return out

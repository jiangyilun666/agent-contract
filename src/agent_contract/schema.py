"""Schema validation for JSON contract documents.

The validator is deliberately hand-written (no pydantic/jsonschema) and emits
every problem it can find, each with a JSON Pointer into the original document.
Unknown fields are rejected unless they start with ``x-``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .expressions import ExpressionError, SafeExpression
from .model import (
    SCHEMA_VERSION,
    AgentContract,
    MessageSpec,
    ParameterSpec,
    TimingAssumption,
    canonical_digest,
)
from .scopes import ScopeError, parse_scope

CONTRACT_FIELDS = frozenset({"schema_version", "name", "version", "description", "messages"})
MESSAGE_FIELDS = frozenset(
    {
        "name",
        "semantic_key",
        "direction",
        "idempotent",
        "side_effects",
        "description",
        "side_effect_scopes",
        "failure_semantics",
        "timing",
        "preconditions",
        "postconditions",
        "parameters",
    }
)
PARAMETER_FIELDS = frozenset({"name", "type", "required", "nullable", "description", "enum"})
TIMING_FIELDS = frozenset({"expected_max_seconds", "min_response_seconds"})

#: A dotted name such as ``order`` or ``order.item``.  Empty segments and
#: whitespace are rejected so that overlap checks cannot be fooled by
#: ``order..item`` or ``order. item``.  Parsing and intersection live in
#: :mod:`agent_contract.scopes`; this module only validates the selector text.
_MISSING = object()

_DIRECTION_VALUES = ("provide", "consume")
_SIDE_EFFECT_VALUES = ("none", "read", "write", "append")
_FAILURE_VALUES = ("retryable", "terminal", "partial")


@dataclass(frozen=True)
class SchemaIssue:
    """One schema violation, located by a JSON Pointer."""

    code: str
    pointer: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "pointer": self.pointer, "message": self.message}


class _Collector:
    """Accumulates issues so one run can report every independent problem."""

    def __init__(self) -> None:
        self.issues: list[SchemaIssue] = []

    def add(self, code: str, pointer: str, message: str) -> None:
        self.issues.append(SchemaIssue(code=code, pointer=pointer, message=message))


def _pointer(base: str, token: str | int) -> str:
    escaped = str(token).replace("~", "~0").replace("/", "~1")
    return f"{base}/{escaped}"


def _type_name(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def _unknown_fields(
    obj: dict[str, Any],
    allowed: frozenset[str],
    base: str,
    issues: _Collector,
) -> None:
    for key in obj:
        if key in allowed or key.startswith("x-"):
            continue
        issues.add(
            "unknown_field",
            _pointer(base, key),
            f"unknown field {key!r}; extension fields must start with 'x-'",
        )


def _optional_string(
    obj: dict[str, Any],
    key: str,
    base: str,
    issues: _Collector,
) -> str:
    if key not in obj:
        return ""
    pointer = _pointer(base, key)
    value = obj[key]
    if not isinstance(value, str):
        issues.add("type", pointer, f"expected string, got {_type_name(value)}")
        return ""
    return value


def _optional_bool(
    obj: dict[str, Any],
    key: str,
    base: str,
    issues: _Collector,
    *,
    default: bool,
) -> bool:
    if key not in obj:
        return default
    pointer = _pointer(base, key)
    value = obj[key]
    if not isinstance(value, bool):
        issues.add("type", pointer, f"expected boolean, got {_type_name(value)}")
        return default
    return value


def _string_field(
    obj: dict[str, Any],
    key: str,
    base: str,
    issues: _Collector,
) -> str | None:
    pointer = _pointer(base, key)
    if key not in obj:
        issues.add("required", pointer, "required field is missing")
        return None
    value = obj[key]
    if not isinstance(value, str):
        issues.add("type", pointer, f"expected string, got {_type_name(value)}")
        return None
    if not value.strip():
        issues.add("value", pointer, "must not be an empty string")
        return None
    return value


def _enum_field(
    obj: dict[str, Any],
    key: str,
    base: str,
    issues: _Collector,
    allowed: tuple[str, ...],
) -> str | None:
    pointer = _pointer(base, key)
    if key not in obj:
        issues.add("required", pointer, "required field is missing")
        return None
    value = obj[key]
    if not isinstance(value, str):
        issues.add("type", pointer, f"expected string, got {_type_name(value)}")
        return None
    if value not in allowed:
        expected = ", ".join(repr(item) for item in allowed)
        issues.add("enum", pointer, f"expected one of {expected}; got {value!r}")
        return None
    return value


def _bool_field(
    obj: dict[str, Any],
    key: str,
    base: str,
    issues: _Collector,
) -> bool | None:
    pointer = _pointer(base, key)
    if key not in obj:
        issues.add("required", pointer, "required field is missing")
        return None
    value = obj[key]
    if not isinstance(value, bool):
        issues.add("type", pointer, f"expected boolean, got {_type_name(value)}")
        return None
    return value


def _string_list_field(
    obj: dict[str, Any],
    key: str,
    base: str,
    issues: _Collector,
) -> tuple[str, ...]:
    if key not in obj:
        return ()
    pointer = _pointer(base, key)
    value = obj[key]
    if not isinstance(value, list):
        issues.add("type", pointer, f"expected array, got {_type_name(value)}")
        return ()
    result: list[str] = []
    for index, item in enumerate(value):
        item_pointer = _pointer(pointer, index)
        if not isinstance(item, str):
            issues.add("type", item_pointer, f"expected string, got {_type_name(item)}")
            continue
        if not item.strip():
            issues.add("value", item_pointer, "must not be an empty string")
            continue
        result.append(item)
    return tuple(result)


def _optional_seconds(
    obj: dict[str, Any],
    key: str,
    base: str,
    issues: _Collector,
) -> int | None:
    if key not in obj:
        return None
    pointer = _pointer(base, key)
    value = obj[key]
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        issues.add("type", pointer, f"expected integer or null, got {_type_name(value)}")
        return None
    if value < 0:
        issues.add("range", pointer, "must be greater than or equal to 0")
        return None
    return value


def _scalar_list_field(
    obj: dict[str, Any],
    key: str,
    base: str,
    issues: _Collector,
) -> tuple[Any, ...]:
    if key not in obj:
        return ()
    pointer = _pointer(base, key)
    value = obj[key]
    if not isinstance(value, list):
        issues.add("type", pointer, f"expected array, got {_type_name(value)}")
        return ()
    result: list[Any] = []
    for index, item in enumerate(value):
        item_pointer = _pointer(pointer, index)
        if not isinstance(item, (str, int, float, bool)) and item is not None:
            issues.add(
                "type",
                item_pointer,
                "enum values must be strings, numbers, booleans or null",
            )
            continue
        result.append(item)
    return tuple(result)


def _parse_parameters(value: Any, base: str, issues: _Collector) -> tuple[ParameterSpec, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        issues.add("type", base, f"expected array, got {_type_name(value)}")
        return ()
    result: list[ParameterSpec] = []
    for index, raw in enumerate(value):
        pointer = _pointer(base, index)
        if not isinstance(raw, dict):
            issues.add("type", pointer, f"expected object, got {_type_name(raw)}")
            continue
        _unknown_fields(raw, PARAMETER_FIELDS, pointer, issues)
        name = _string_field(raw, "name", pointer, issues)
        parameter_type = _optional_string(raw, "type", pointer, issues) or "any"
        required = _optional_bool(raw, "required", pointer, issues, default=False)
        nullable = _optional_bool(raw, "nullable", pointer, issues, default=False)
        description = _optional_string(raw, "description", pointer, issues)
        enum_values = _scalar_list_field(raw, "enum", pointer, issues)
        if name is None:
            continue
        result.append(
            ParameterSpec(
                name=name,
                type=parameter_type,
                required=required,
                nullable=nullable,
                description=description,
                enum=enum_values,
            )
        )
    return tuple(result)


def _check_expressions(
    expressions: tuple[str, ...],
    base: str,
    phase: str,
    issues: _Collector,
) -> None:
    for index, expression in enumerate(expressions):
        pointer = _pointer(_pointer(base, phase), index)
        try:
            SafeExpression.parse(expression)
        except ExpressionError as error:
            issues.add("expression", pointer, str(error))


def _parse_timing(value: Any, pointer: str, issues: _Collector) -> TimingAssumption:
    if not isinstance(value, dict):
        issues.add("type", pointer, f"expected object, got {_type_name(value)}")
        return TimingAssumption()
    _unknown_fields(value, TIMING_FIELDS, pointer, issues)
    expected_max = _optional_seconds(value, "expected_max_seconds", pointer, issues)
    min_response = _optional_seconds(value, "min_response_seconds", pointer, issues)
    return TimingAssumption(
        expected_max_seconds=expected_max,
        min_response_seconds=min_response,
    )


def _parse_message(
    raw: Any,
    base: str,
    issues: _Collector,
    seen: dict[tuple[str, str], int],
    index: int,
) -> MessageSpec | None:
    if not isinstance(raw, dict):
        issues.add("type", base, f"expected object, got {_type_name(raw)}")
        return None

    _unknown_fields(raw, MESSAGE_FIELDS, base, issues)

    name = _string_field(raw, "name", base, issues)
    semantic_key = _string_field(raw, "semantic_key", base, issues)
    direction = _enum_field(raw, "direction", base, issues, _DIRECTION_VALUES)
    idempotent = _bool_field(raw, "idempotent", base, issues)
    side_effects = _enum_field(raw, "side_effects", base, issues, _SIDE_EFFECT_VALUES)
    description = _optional_string(raw, "description", base, issues)

    before_scopes = len(issues.issues)
    scopes = _string_list_field(raw, "side_effect_scopes", base, issues)
    scopes_valid = len(issues.issues) == before_scopes
    for scope_index, scope in enumerate(scopes):
        try:
            parse_scope(scope)
        except ScopeError:
            issues.add(
                "value",
                _pointer(_pointer(base, "side_effect_scopes"), scope_index),
                "scope must be a dotted name without empty or whitespace segments",
            )

    failure_semantics = _enum_field(raw, "failure_semantics", base, issues, _FAILURE_VALUES)

    if "timing" in raw:
        timing = _parse_timing(raw["timing"], _pointer(base, "timing"), issues)
    else:
        timing = TimingAssumption()

    preconditions = _string_list_field(raw, "preconditions", base, issues)
    postconditions = _string_list_field(raw, "postconditions", base, issues)
    _check_expressions(preconditions, base, "preconditions", issues)
    _check_expressions(postconditions, base, "postconditions", issues)

    if "parameters" in raw:
        parameters = _parse_parameters(raw["parameters"], _pointer(base, "parameters"), issues)
    else:
        parameters = ()

    if direction is not None and semantic_key is not None:
        identity = (direction, semantic_key)
        if identity in seen:
            first = seen[identity]
            issues.add(
                "duplicate",
                _pointer(base, "semantic_key"),
                "duplicate (direction, semantic_key) pair "
                f"({direction!r}, {semantic_key!r}); "
                f"first declared at /messages/{first}/semantic_key",
            )
        else:
            seen[identity] = index

    if side_effects is not None and scopes_valid:
        if side_effects in ("write", "append") and not scopes:
            issues.add(
                "constraint",
                _pointer(base, "side_effect_scopes"),
                f"side_effect_scopes must not be empty when side_effects is {side_effects!r}",
            )
        elif side_effects == "none" and scopes:
            issues.add(
                "constraint",
                _pointer(base, "side_effect_scopes"),
                "side_effect_scopes must be empty when side_effects is 'none'",
            )

    required = (name, semantic_key, direction, idempotent, side_effects, failure_semantics)
    if any(value is None for value in required):
        return None

    return MessageSpec(
        name=name,  # type: ignore[arg-type]
        semantic_key=semantic_key,  # type: ignore[arg-type]
        direction=direction,  # type: ignore[arg-type]
        idempotent=idempotent,  # type: ignore[arg-type]
        side_effects=side_effects,  # type: ignore[arg-type]
        description=description,
        side_effect_scopes=scopes,
        failure_semantics=failure_semantics,  # type: ignore[arg-type]
        timing=timing,
        preconditions=preconditions,
        postconditions=postconditions,
        parameters=parameters,
        source_path=base,
    )


def parse_contract(
    document: Any,
    *,
    source_ref: str,
) -> tuple[AgentContract | None, tuple[SchemaIssue, ...]]:
    """Validate ``document`` and build an :class:`AgentContract` when clean.

    Returns ``(contract, issues)``.  ``contract`` is ``None`` whenever at least
    one schema issue exists, so callers never see a partially valid contract.
    """

    issues = _Collector()

    if not isinstance(document, dict):
        issues.add(
            "type",
            "",
            f"contract document must be a JSON object, got {_type_name(document)}",
        )
        return None, tuple(issues.issues)

    _unknown_fields(document, CONTRACT_FIELDS, "", issues)

    schema_version = document.get("schema_version", _MISSING)
    if schema_version is _MISSING:
        issues.add("required", "/schema_version", "required field is missing")
    elif not isinstance(schema_version, str):
        issues.add(
            "type",
            "/schema_version",
            f"expected string, got {_type_name(schema_version)}",
        )
    elif schema_version != SCHEMA_VERSION:
        issues.add(
            "value",
            "/schema_version",
            f"unsupported schema_version {schema_version!r}; "
            f"this build supports {SCHEMA_VERSION!r}",
        )

    name = _string_field(document, "name", "", issues)
    version = _string_field(document, "version", "", issues)

    if "description" not in document:
        description = ""
    else:
        description_value = document["description"]
        if isinstance(description_value, str):
            description = description_value
        else:
            issues.add(
                "type",
                "/description",
                f"expected string, got {_type_name(description_value)}",
            )
            description = ""

    messages: list[MessageSpec] = []
    if "messages" not in document:
        issues.add("required", "/messages", "required field is missing")
        raw_messages: list[Any] = []
    elif not isinstance(document["messages"], list):
        issues.add(
            "type",
            "/messages",
            f"expected array, got {_type_name(document['messages'])}",
        )
        raw_messages = []
    else:
        raw_messages = document["messages"]

    seen: dict[tuple[str, str], int] = {}
    for index, raw_message in enumerate(raw_messages):
        message = _parse_message(raw_message, _pointer("/messages", index), issues, seen, index)
        if message is not None:
            messages.append(message)

    if issues.issues:
        return None, tuple(issues.issues)

    contract = AgentContract(
        name=name,  # type: ignore[arg-type]
        version=version,  # type: ignore[arg-type]
        description=description,
        messages=tuple(messages),
        source_ref=source_ref,
        digest=canonical_digest(document),
    )
    return contract, ()

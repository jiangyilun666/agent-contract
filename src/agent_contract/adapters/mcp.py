"""Model Context Protocol (MCP) tool-definition adapter.

MCP tool definitions (``tools/list`` results, server manifests, or a single tool
object) are mapped onto the internal :class:`AgentContract` model.  Standard
``annotations`` hints are honoured first; an explicit ``x-mcp-annotations``
object can override every inferred field.  When no hints exist, conservative
name heuristics are used and documented in the README.

The adapter never guesses silently about an invalid override: malformed MCP
input becomes :class:`MCPAdapterError` with a JSON Pointer.
"""

from __future__ import annotations

import keyword
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ..loader import LoadError, read_json
from ..model import (
    SCHEMA_VERSION,
    AgentContract,
    ParameterSpec,
    TimingAssumption,
)
from ..schema import SchemaIssue, parse_contract

_READ_VERBS = frozenset(
    {
        "get",
        "list",
        "read",
        "search",
        "query",
        "fetch",
        "find",
        "describe",
        "status",
        "check",
        "lookup",
        "retrieve",
        "inspect",
        "show",
        "view",
        "count",
        "resolve",
        "preview",
        "download",
    }
)
_WRITE_VERBS = frozenset(
    {
        "create",
        "add",
        "insert",
        "update",
        "set",
        "delete",
        "remove",
        "send",
        "post",
        "put",
        "write",
        "reserve",
        "capture",
        "pay",
        "refund",
        "cancel",
        "close",
        "open",
        "start",
        "stop",
        "run",
        "execute",
        "invoke",
        "call",
        "upload",
        "submit",
        "approve",
        "reject",
        "destroy",
        "purge",
        "wipe",
        "drop",
        "clear",
        "reset",
        "truncate",
        "kill",
        "terminate",
        "revoke",
        "disable",
        "enable",
        "grant",
        "ban",
        "unban",
        "archive",
        "restore",
        "rotate",
        "import",
    }
)
_APPEND_VERBS = frozenset({"append", "push", "enqueue", "log", "emit", "publish"})
_ALL_VERBS = _READ_VERBS | _WRITE_VERBS | _APPEND_VERBS
_GENERIC_TOKENS = frozenset(
    {
        "tool",
        "api",
        "server",
        "mcp",
        "v1",
        "v2",
        "v3",
        "and",
        "or",
        "then",
        "with",
        "for",
        "to",
        "from",
        "by",
        "via",
        "of",
        "the",
        "a",
        "an",
    }
)
_ANNOTATION_FIELDS = frozenset(
    {
        "semantic_key",
        "description",
        "side_effects",
        "idempotent",
        "failure_semantics",
        "scopes",
        "side_effect_scopes",
        "preconditions",
        "postconditions",
        "timing",
    }
)
_INPUT_SCHEMA_KEYS = ("inputSchema", "input_schema", "schema")


class MCPAdapterError(ValueError):
    """The MCP document could not be adapted into a contract."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "mcp",
        pointer: str = "",
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.pointer = pointer

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "pointer": self.pointer, "message": self.message}


@dataclass(frozen=True)
class MCPToolMapping:
    """A readable record of how one MCP tool became one message."""

    tool_name: str
    semantic_key: str
    source_pointer: str
    side_effects: str
    idempotent: bool
    failure_semantics: str
    side_effect_scopes: tuple[str, ...]
    parameters: tuple[ParameterSpec, ...]
    preconditions: tuple[str, ...]
    postconditions: tuple[str, ...]
    annotations: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "tool_name": self.tool_name,
            "semantic_key": self.semantic_key,
            "source_pointer": self.source_pointer,
            "side_effects": self.side_effects,
            "idempotent": self.idempotent,
            "failure_semantics": self.failure_semantics,
            "side_effect_scopes": list(self.side_effect_scopes),
            "parameters": [parameter.to_dict() for parameter in self.parameters],
            "preconditions": list(self.preconditions),
            "postconditions": list(self.postconditions),
            "annotations": dict(self.annotations),
        }


@dataclass(frozen=True)
class MCPAdaptation:
    """The adapted contract plus a mapping table for diagnostics."""

    contract: AgentContract
    tools: tuple[MCPToolMapping, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract": contract_to_document(self.contract),
            "tools": [tool.to_dict() for tool in self.tools],
        }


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


def _string_value(value: Any, pointer: str, field: str, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise MCPAdapterError(
            f"{field} must be a string, got {_type_name(value)}",
            code="type",
            pointer=pointer,
        )
    if not allow_empty and not value.strip():
        raise MCPAdapterError(f"{field} must not be empty", code="value", pointer=pointer)
    return value


def _optional_bool(value: Any, pointer: str, field: str) -> bool | None:
    if value is None:
        return None
    if not isinstance(value, bool):
        raise MCPAdapterError(
            f"{field} must be a boolean, got {_type_name(value)}",
            code="type",
            pointer=pointer,
        )
    return value


def _string_list(value: Any, pointer: str, field: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise MCPAdapterError(
            f"{field} must be an array, got {_type_name(value)}",
            code="type",
            pointer=pointer,
        )
    result: list[str] = []
    for index, item in enumerate(value):
        result.append(_string_value(item, _pointer(pointer, index), f"{field}[{index}]"))
    return tuple(result)


def _extract_tools(
    document: Any,
) -> tuple[list[Any], str, dict[str, Any]]:
    """Return ``(tools, base_pointer, metadata)`` for supported MCP shapes."""

    if isinstance(document, list):
        return document, "", {}
    if not isinstance(document, dict):
        raise MCPAdapterError(
            "MCP document must be an object or an array of tools",
            code="type",
            pointer="",
        )

    result = document.get("result")
    if isinstance(result, dict) and isinstance(result.get("tools"), list):
        return result["tools"], "/result/tools", result

    if isinstance(document.get("tools"), list):
        return document["tools"], "/tools", document

    if isinstance(document.get("mcpServers"), dict):
        candidates: list[tuple[str, dict[str, Any]]] = []
        for server_name, server in document["mcpServers"].items():
            if (
                isinstance(server, dict)
                and isinstance(server.get("tools"), list)
                and server["tools"]
            ):
                candidates.append((server_name, server))
        if len(candidates) > 1:
            raise MCPAdapterError(
                "multiple mcpServers entries contain tools; adapt one server "
                "at a time so tool ownership is unambiguous",
                code="ambiguous_servers",
                pointer="/mcpServers",
            )
        if candidates:
            server_name, server = candidates[0]
            metadata = dict(server)
            if not isinstance(metadata.get("name"), str) or not metadata["name"].strip():
                metadata["name"] = server_name
            return (
                server["tools"],
                f"/mcpServers/{_pointer('', server_name).lstrip('/')}/tools",
                metadata,
            )
        raise MCPAdapterError(
            "mcpServers entries contain no tool definitions; this is a client "
            "launch configuration, not a tools/list response",
            code="no_tools",
            pointer="/mcpServers",
        )

    schema_keys = set(_INPUT_SCHEMA_KEYS)
    if "name" in document and schema_keys.intersection(document):
        return [document], "", {}

    raise MCPAdapterError(
        "no MCP tool definitions found (expected 'tools', a JSON-RPC 'result', "
        "a single tool object, or mcpServers entries with tools)",
        code="no_tools",
        pointer="",
    )


def _metadata(
    document: Any,
    metadata: Mapping[str, Any],
    explicit_name: str | None,
    explicit_version: str | None,
    explicit_description: str | None,
) -> tuple[str, str, str]:
    server_info = metadata.get("serverInfo")
    if not isinstance(server_info, dict):
        server_info = metadata.get("server")
    if not isinstance(server_info, dict):
        server_info = metadata

    def pick(key: str, explicit: str | None, default: str) -> str:
        if explicit is not None:
            return explicit
        for source in (server_info, metadata):
            value = source.get(key) if isinstance(source, dict) else None
            if isinstance(value, str) and value.strip():
                return value
        return default

    name = pick("name", explicit_name, "mcp-server")
    version = pick("version", explicit_version, "0.0.0")
    description = pick("description", explicit_description, "")
    return name, version, description


def _tokenize(name: str) -> list[str]:
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name)
    return [token.lower() for token in re.split(r"[^A-Za-z0-9]+", spaced) if token]


def _inferred_side_effects(name: str) -> str:
    tokens = set(_tokenize(name))
    if tokens & _APPEND_VERBS:
        return "append"
    # A mixed read/write name must be treated as mutating.  ``get_or_create``
    # is not read-only: it may create a resource.
    if tokens & _WRITE_VERBS:
        return "write"
    if tokens & _READ_VERBS:
        return "read"
    return "write"


def _inferred_scopes(name: str) -> tuple[str, ...]:
    tokens = _tokenize(name)
    resource = [
        token for token in tokens if token not in _ALL_VERBS and token not in _GENERIC_TOKENS
    ]
    if not resource:
        return ("tool",)
    return (".".join(resource),)


def _parameter_type(property_schema: Mapping[str, Any], pointer: str) -> tuple[str, bool]:
    raw_type = property_schema.get("type")
    nullable = False
    if raw_type is None:
        return "any", False
    if isinstance(raw_type, str):
        if not raw_type.strip():
            raise MCPAdapterError(
                "parameter type must not be empty",
                code="value",
                pointer=f"{pointer}/type",
            )
        return raw_type, False
    if isinstance(raw_type, list):
        if not raw_type or not all(isinstance(item, str) and item.strip() for item in raw_type):
            raise MCPAdapterError(
                "parameter type array must contain non-empty strings",
                code="type",
                pointer=f"{pointer}/type",
            )
        types = list(raw_type)
        nullable = "null" in types
        non_null = [item for item in types if item != "null"]
        parameter_type = (
            "|".join(non_null) if len(non_null) > 1 else (non_null[0] if non_null else "any")
        )
        return parameter_type or "any", nullable
    raise MCPAdapterError(
        "parameter type must be a string or an array of strings",
        code="type",
        pointer=f"{pointer}/type",
    )


def _parse_parameters(input_schema: Any, tool_pointer: str) -> tuple[ParameterSpec, ...]:
    if isinstance(input_schema, bool) or input_schema is None:
        return ()
    if not isinstance(input_schema, dict):
        raise MCPAdapterError(
            "inputSchema must be an object",
            code="type",
            pointer=f"{tool_pointer}/inputSchema",
        )
    properties = input_schema.get("properties", {})
    if not isinstance(properties, dict):
        raise MCPAdapterError(
            "inputSchema.properties must be an object",
            code="type",
            pointer=f"{tool_pointer}/inputSchema/properties",
        )
    required_raw = input_schema.get("required", [])
    if not isinstance(required_raw, list):
        raise MCPAdapterError(
            "inputSchema.required must be an array",
            code="type",
            pointer=f"{tool_pointer}/inputSchema/required",
        )
    required: set[str] = set()
    for index, item in enumerate(required_raw):
        if not isinstance(item, str) or not item.strip():
            raise MCPAdapterError(
                "inputSchema.required entries must be non-empty strings",
                code="type",
                pointer=f"{tool_pointer}/inputSchema/required/{index}",
            )
        required.add(item)
    missing = sorted(required - set(properties))
    if missing:
        raise MCPAdapterError(
            "inputSchema.required names are not declared in properties: " + ", ".join(missing),
            code="invalid_schema",
            pointer=f"{tool_pointer}/inputSchema/required",
        )
    parameters: list[ParameterSpec] = []
    for name, property_schema in properties.items():
        pointer = f"{tool_pointer}/inputSchema/properties/{_pointer('', name).lstrip('/')}"
        if not isinstance(property_schema, dict):
            raise MCPAdapterError(
                f"parameter {name!r} schema must be an object",
                code="type",
                pointer=pointer,
            )
        parameter_type, nullable = _parameter_type(property_schema, pointer)
        description = property_schema.get("description", "")
        if not isinstance(description, str):
            raise MCPAdapterError(
                f"parameter {name!r} description must be a string",
                code="type",
                pointer=f"{pointer}/description",
            )
        enum_raw = property_schema.get("enum", [])
        if not isinstance(enum_raw, list):
            raise MCPAdapterError(
                f"parameter {name!r} enum must be an array",
                code="type",
                pointer=f"{pointer}/enum",
            )
        enum_values: list[Any] = []
        for enum_index, item in enumerate(enum_raw):
            if not isinstance(item, (str, int, float, bool)) and item is not None:
                raise MCPAdapterError(
                    f"parameter {name!r} enum values must be scalars",
                    code="type",
                    pointer=f"{pointer}/enum/{enum_index}",
                )
            enum_values.append(item)
        parameters.append(
            ParameterSpec(
                name=name,
                type=parameter_type,
                required=name in required,
                nullable=nullable,
                description=description,
                enum=tuple(enum_values),
            )
        )
    return tuple(parameters)


def _x_annotations(tool: Mapping[str, Any], tool_pointer: str) -> dict[str, Any]:
    raw = tool.get("x-mcp-annotations")
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise MCPAdapterError(
            "x-mcp-annotations must be an object",
            code="type",
            pointer=f"{tool_pointer}/x-mcp-annotations",
        )
    for key in raw:
        if key in _ANNOTATION_FIELDS or key.startswith("x-"):
            continue
        raise MCPAdapterError(
            f"unknown x-mcp-annotations field {key!r}",
            code="unknown_field",
            pointer=f"{tool_pointer}/x-mcp-annotations/{key}",
        )
    return dict(raw)


def _annotations(tool: Mapping[str, Any], tool_pointer: str) -> dict[str, Any]:
    raw = tool.get("annotations", {})
    if not isinstance(raw, dict):
        raise MCPAdapterError(
            "annotations must be an object",
            code="type",
            pointer=f"{tool_pointer}/annotations",
        )
    for key in ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"):
        if key in raw:
            _optional_bool(
                raw[key],
                f"{tool_pointer}/annotations/{key}",
                key,
            )
    return dict(raw)


def _resolve_side_effects(
    name: str,
    annotations: Mapping[str, Any],
    x_annotations: Mapping[str, Any],
    pointer: str,
) -> str:
    explicit = x_annotations.get("side_effects")
    if explicit is not None:
        if explicit not in ("none", "read", "write", "append"):
            raise MCPAdapterError(
                "x-mcp-annotations.side_effects must be one of none/read/write/append",
                code="value",
                pointer=f"{pointer}/side_effects",
            )
        return explicit
    read_only = annotations.get("readOnlyHint")
    destructive = annotations.get("destructiveHint")
    if read_only is True:
        return "read"
    if read_only is False or destructive is not None:
        return "write"
    return _inferred_side_effects(name)


def _resolve_idempotent(
    side_effects: str,
    annotations: Mapping[str, Any],
    x_annotations: Mapping[str, Any],
    pointer: str,
) -> bool:
    explicit = x_annotations.get("idempotent")
    if explicit is not None:
        if not isinstance(explicit, bool):
            raise MCPAdapterError(
                "x-mcp-annotations.idempotent must be a boolean",
                code="type",
                pointer=f"{pointer}/idempotent",
            )
        return explicit
    hinted = annotations.get("idempotentHint")
    if isinstance(hinted, bool):
        return hinted
    return side_effects in ("none", "read")


def _resolve_scopes(
    name: str,
    side_effects: str,
    x_annotations: Mapping[str, Any],
    pointer: str,
) -> tuple[str, ...]:
    explicit = x_annotations.get("side_effect_scopes", x_annotations.get("scopes"))
    if explicit is not None:
        scopes = _string_list(explicit, f"{pointer}/scopes", "scopes")
        return scopes
    if side_effects == "none":
        return ()
    return _inferred_scopes(name)


def _resolve_timing(x_annotations: Mapping[str, Any], pointer: str) -> TimingAssumption:
    raw = x_annotations.get("timing")
    if raw is None:
        return TimingAssumption()
    if not isinstance(raw, dict):
        raise MCPAdapterError(
            "x-mcp-annotations.timing must be an object",
            code="type",
            pointer=f"{pointer}/timing",
        )
    for key in raw:
        if key not in ("expected_max_seconds", "min_response_seconds") and not key.startswith("x-"):
            raise MCPAdapterError(
                f"unknown x-mcp-annotations.timing field {key!r}",
                code="unknown_field",
                pointer=f"{pointer}/timing/{key}",
            )
    values: dict[str, int | None] = {}
    for key in ("expected_max_seconds", "min_response_seconds"):
        value = raw.get(key)
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, int) or value < 0
        ):
            raise MCPAdapterError(
                f"x-mcp-annotations.timing.{key} must be a non-negative integer or null",
                code="value",
                pointer=f"{pointer}/timing/{key}",
            )
        values[key] = value
    return TimingAssumption(
        expected_max_seconds=values["expected_max_seconds"],
        min_response_seconds=values["min_response_seconds"],
    )


def _resolve_conditions(
    parameters: tuple[ParameterSpec, ...],
    x_annotations: Mapping[str, Any],
    pointer: str,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    derived_preconditions = tuple(
        f"{parameter.name} is not None"
        for parameter in parameters
        if parameter.required
        and parameter.name.isidentifier()
        and not keyword.iskeyword(parameter.name)
    )
    explicit_pre = x_annotations.get("preconditions")
    custom_preconditions = (
        _string_list(explicit_pre, f"{pointer}/preconditions", "preconditions")
        if explicit_pre is not None
        else ()
    )
    # Explicit conditions augment, not replace, required-parameter checks.
    preconditions = tuple(dict.fromkeys(derived_preconditions + custom_preconditions))
    explicit_post = x_annotations.get("postconditions")
    postconditions = (
        _string_list(explicit_post, f"{pointer}/postconditions", "postconditions")
        if explicit_post is not None
        else ()
    )
    return preconditions, postconditions


def _adapt_tool(
    tool: Any,
    tool_pointer: str,
    direction: str,
) -> tuple[dict[str, Any], MCPToolMapping]:
    if not isinstance(tool, dict):
        raise MCPAdapterError(
            f"tool must be an object, got {_type_name(tool)}",
            code="type",
            pointer=tool_pointer,
        )
    name_pointer = f"{tool_pointer}/name"
    if "name" not in tool:
        raise MCPAdapterError("tool name is required", code="required", pointer=name_pointer)
    name = _string_value(tool["name"], name_pointer, "tool name")
    annotations = _annotations(tool, tool_pointer)
    x_annotations = _x_annotations(tool, tool_pointer)
    annotation_pointer = f"{tool_pointer}/x-mcp-annotations"

    semantic_key = x_annotations.get("semantic_key", name)
    if not isinstance(semantic_key, str) or not semantic_key.strip():
        raise MCPAdapterError(
            "x-mcp-annotations.semantic_key must be a non-empty string",
            code="value",
            pointer=f"{annotation_pointer}/semantic_key",
        )
    description = x_annotations.get("description", tool.get("description", ""))
    if not isinstance(description, str):
        raise MCPAdapterError(
            "description must be a string",
            code="type",
            pointer=f"{tool_pointer}/description",
        )

    input_schema = None
    for key in _INPUT_SCHEMA_KEYS:
        if key in tool:
            input_schema = tool[key]
            break
    parameters = _parse_parameters(input_schema, tool_pointer)

    side_effects = _resolve_side_effects(name, annotations, x_annotations, annotation_pointer)
    idempotent = _resolve_idempotent(side_effects, annotations, x_annotations, annotation_pointer)
    scopes = _resolve_scopes(name, side_effects, x_annotations, annotation_pointer)
    failure_semantics = x_annotations.get(
        "failure_semantics", "retryable" if idempotent else "terminal"
    )
    if failure_semantics not in ("retryable", "terminal", "partial"):
        raise MCPAdapterError(
            "x-mcp-annotations.failure_semantics must be retryable/terminal/partial",
            code="value",
            pointer=f"{annotation_pointer}/failure_semantics",
        )
    timing = _resolve_timing(x_annotations, annotation_pointer)
    preconditions, postconditions = _resolve_conditions(
        parameters, x_annotations, annotation_pointer
    )

    message = {
        "name": name,
        "semantic_key": semantic_key,
        "direction": direction,
        "idempotent": idempotent,
        "side_effects": side_effects,
        "description": description,
        "side_effect_scopes": list(scopes),
        "failure_semantics": failure_semantics,
        "timing": timing.to_dict(),
        "preconditions": list(preconditions),
        "postconditions": list(postconditions),
        "parameters": [parameter.to_dict() for parameter in parameters],
    }
    mapping = MCPToolMapping(
        tool_name=name,
        semantic_key=semantic_key,
        source_pointer=tool_pointer,
        side_effects=side_effects,
        idempotent=idempotent,
        failure_semantics=failure_semantics,
        side_effect_scopes=scopes,
        parameters=parameters,
        preconditions=preconditions,
        postconditions=postconditions,
        annotations={**annotations, **x_annotations},
    )
    return message, mapping


def adapt_mcp_document(
    document: Any,
    *,
    source_ref: str = "<mcp>",
    direction: str = "provide",
    name: str | None = None,
    version: str | None = None,
    description: str | None = None,
) -> MCPAdaptation:
    """Adapt an MCP document (or tool list) into a validated contract."""

    if direction not in ("provide", "consume"):
        raise MCPAdapterError(
            f"direction must be 'provide' or 'consume', got {direction!r}",
            code="value",
            pointer="",
        )
    tools, base_pointer, metadata = _extract_tools(document)
    if not tools:
        raise MCPAdapterError(
            "MCP document contains no tools", code="no_tools", pointer=base_pointer
        )

    contract_name, contract_version, contract_description = _metadata(
        document, metadata, name, version, description
    )
    messages: list[dict[str, Any]] = []
    mappings: list[MCPToolMapping] = []
    for index, tool in enumerate(tools):
        tool_pointer = (
            f"{base_pointer}/{index}"
            if base_pointer
            else (f"/{index}" if isinstance(document, list) else "")
        )
        message, mapping = _adapt_tool(tool, tool_pointer, direction)
        messages.append(message)
        mappings.append(mapping)

    internal_document = {
        "schema_version": SCHEMA_VERSION,
        "name": contract_name,
        "version": contract_version,
        "description": contract_description,
        "messages": messages,
    }
    contract, issues = parse_contract(internal_document, source_ref=source_ref)
    if contract is None:
        issue = issues[0] if issues else SchemaIssue("mcp", "", "unknown schema error")
        raise MCPAdapterError(
            f"adapted MCP contract is invalid at {issue.pointer}: {issue.message}",
            code="schema",
            pointer=issue.pointer,
        )
    return MCPAdaptation(contract=contract, tools=tuple(mappings))


def contract_to_document(contract: AgentContract) -> dict[str, Any]:
    """Serialize a contract back to the JSON schema (without ``source_path``)."""

    messages = []
    for message in contract.messages:
        payload = message.to_dict()
        payload.pop("source_path", None)
        messages.append(payload)
    return {
        "schema_version": SCHEMA_VERSION,
        "name": contract.name,
        "version": contract.version,
        "description": contract.description,
        "messages": messages,
    }


def load_mcp_contract(
    path: str | os.PathLike[str],
    *,
    direction: str = "provide",
    name: str | None = None,
    version: str | None = None,
    description: str | None = None,
) -> MCPAdaptation:
    """Read and adapt an MCP JSON file from disk."""

    source_ref = os.fspath(path)
    try:
        document = read_json(source_ref)
    except LoadError as error:
        raise MCPAdapterError(error.message, code=error.code, pointer=error.pointer) from error
    return adapt_mcp_document(
        document,
        source_ref=source_ref,
        direction=direction,
        name=name,
        version=version,
        description=description,
    )


__all__ = [
    "MCPAdaptation",
    "MCPAdapterError",
    "MCPToolMapping",
    "adapt_mcp_document",
    "contract_to_document",
    "load_mcp_contract",
]

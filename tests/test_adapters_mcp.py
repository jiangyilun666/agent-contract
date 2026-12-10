from __future__ import annotations

from pathlib import Path

import pytest

from agent_contract.adapters.mcp import (
    MCPAdapterError,
    adapt_mcp_document,
    contract_to_document,
    load_mcp_contract,
)
from agent_contract.schema import parse_contract

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
MCP_EXAMPLE = EXAMPLES / "mcp" / "weather-server.json"


def weather_document() -> dict:
    return {
        "serverInfo": {
            "name": "weather-mcp",
            "version": "1.2.0",
            "description": "Weather tools",
        },
        "tools": [
            {
                "name": "get_weather",
                "description": "Forecast",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "city": {"type": "string", "description": "City"},
                        "days": {"type": "integer"},
                    },
                    "required": ["city"],
                },
                "annotations": {"readOnlyHint": True},
            }
        ],
    }


def test_adapt_reference_mcp_file() -> None:
    adaptation = load_mcp_contract(MCP_EXAMPLE)
    contract = adaptation.contract
    assert contract.name == "weather-mcp"
    assert contract.version == "1.2.0"
    assert contract.description == "Reference MCP server used by the V3 adapter demo."
    assert len(contract.messages) == 2
    assert [tool.semantic_key for tool in adaptation.tools] == [
        "get_weather",
        "alert.create",
    ]

    weather = next(
        message for message in contract.provides if message.semantic_key == "get_weather"
    )
    assert weather.side_effects == "read"
    assert weather.idempotent is True
    assert weather.side_effect_scopes == ("weather",)
    assert weather.failure_semantics == "retryable"
    assert [parameter.name for parameter in weather.parameters] == ["city", "days"]
    assert weather.parameters[0].type == "string"
    assert weather.parameters[0].required is True
    assert weather.parameters[1].type == "integer"
    assert weather.parameters[1].required is False
    assert weather.preconditions == ("city is not None",)

    alert = next(message for message in contract.provides if message.semantic_key == "alert.create")
    assert alert.semantic_key == "alert.create"
    assert alert.side_effects == "write"
    assert alert.idempotent is False
    assert alert.side_effect_scopes == ("alert",)
    assert alert.failure_semantics == "terminal"
    assert alert.preconditions == (
        "city is not None",
        "severity is not None",
        "user.role == 'admin'",
    )
    assert alert.postconditions == ("alert.count >= 1",)
    assert alert.timing.expected_max_seconds is None


def test_tools_list_shape_uses_name_heuristics() -> None:
    adaptation = adapt_mcp_document(
        {
            "tools": [
                {"name": "create_order"},
                {"name": "append_log"},
            ]
        },
        source_ref="tools.json",
    )
    create_order, append_log = adaptation.contract.messages
    assert create_order.side_effects == "write"
    assert create_order.idempotent is False
    assert create_order.side_effect_scopes == ("order",)
    assert create_order.failure_semantics == "terminal"
    assert append_log.side_effects == "append"
    assert append_log.idempotent is False


def test_json_rpc_result_shape() -> None:
    adaptation = adapt_mcp_document(
        {"jsonrpc": "2.0", "id": 1, "result": weather_document()},
        source_ref="rpc.json",
    )
    assert adaptation.contract.name == "weather-mcp"
    assert adaptation.tools[0].source_pointer == "/result/tools/0"


def test_single_tool_object_shape() -> None:
    adaptation = adapt_mcp_document(
        {
            "name": "get_status",
            "description": "Read status",
            "inputSchema": {"type": "object", "properties": {}},
            "annotations": {"readOnlyHint": True},
        },
        source_ref="tool.json",
    )
    assert len(adaptation.contract.messages) == 1
    assert adaptation.contract.name == "mcp-server"
    assert adaptation.contract.version == "0.0.0"
    assert adaptation.tools[0].source_pointer == ""


def test_mcp_servers_shape_with_tools() -> None:
    adaptation = adapt_mcp_document(
        {
            "mcpServers": {
                "weather": {
                    "name": "weather-server",
                    "version": "2.0.0",
                    "tools": [{"name": "get_weather"}],
                }
            }
        },
        source_ref="client.json",
    )
    assert adaptation.contract.name == "weather-server"
    assert adaptation.contract.version == "2.0.0"
    assert adaptation.tools[0].source_pointer == "/mcpServers/weather/tools/0"


def test_metadata_overrides() -> None:
    adaptation = adapt_mcp_document(
        weather_document(),
        name="custom",
        version="9.0.0",
        description="Custom description",
    )
    assert adaptation.contract.name == "custom"
    assert adaptation.contract.version == "9.0.0"
    assert adaptation.contract.description == "Custom description"


@pytest.mark.parametrize(
    "document",
    [
        {},
        {"tools": []},
        {"mcpServers": {"empty": {"command": "npx"}}},
        {"unrelated": True},
    ],
)
def test_documents_without_tools_are_rejected(document: dict) -> None:
    with pytest.raises(MCPAdapterError) as excinfo:
        adapt_mcp_document(document)
    assert excinfo.value.code == "no_tools"


def test_non_object_document_is_rejected() -> None:
    with pytest.raises(MCPAdapterError) as excinfo:
        adapt_mcp_document(42)
    assert excinfo.value.code == "type"


def test_empty_tool_list_has_a_pointer() -> None:
    with pytest.raises(MCPAdapterError) as excinfo:
        adapt_mcp_document({"tools": []})
    assert excinfo.value.pointer == "/tools"
    assert excinfo.value.to_dict()["pointer"] == "/tools"


def test_annotations_are_honoured() -> None:
    adaptation = adapt_mcp_document(
        {
            "tools": [
                {
                    "name": "mutate",
                    "annotations": {
                        "readOnlyHint": False,
                        "destructiveHint": True,
                        "idempotentHint": False,
                    },
                },
                {
                    "name": "lookup",
                    "annotations": {"readOnlyHint": True},
                },
            ]
        }
    )
    mutate, lookup = adaptation.contract.messages
    assert mutate.side_effects == "write"
    assert mutate.idempotent is False
    assert lookup.side_effects == "read"
    assert lookup.idempotent is True


def test_x_annotations_override_everything() -> None:
    adaptation = adapt_mcp_document(
        {
            "tools": [
                {
                    "name": "raw_tool",
                    "description": "raw",
                    "inputSchema": {
                        "type": "object",
                        "properties": {
                            "order_id": {"type": "string"},
                            "dry_run": {"type": "boolean"},
                        },
                        "required": ["order_id"],
                    },
                    "x-mcp-annotations": {
                        "semantic_key": "order.update",
                        "description": "Updated description",
                        "side_effects": "write",
                        "idempotent": True,
                        "failure_semantics": "retryable",
                        "scopes": ["order.item"],
                        "preconditions": ["order_id is not None"],
                        "postconditions": ["order.updated == True"],
                        "timing": {
                            "expected_max_seconds": 3,
                            "min_response_seconds": 1,
                        },
                    },
                }
            ]
        }
    )
    message = adaptation.contract.messages[0]
    assert message.semantic_key == "order.update"
    assert message.description == "Updated description"
    assert message.side_effects == "write"
    assert message.idempotent is True
    assert message.failure_semantics == "retryable"
    assert message.side_effect_scopes == ("order.item",)
    assert message.preconditions == ("order_id is not None",)
    assert message.postconditions == ("order.updated == True",)
    assert message.timing.expected_max_seconds == 3


@pytest.mark.parametrize(
    ("field", "value", "code"),
    [
        ("side_effects", "destroy", "value"),
        ("idempotent", "yes", "type"),
        ("failure_semantics", "maybe", "value"),
        ("scopes", "order", "type"),
        ("preconditions", "x == 1", "type"),
        ("timing", [], "type"),
        ("semantic_key", "", "value"),
    ],
)
def test_invalid_x_annotations(field: str, value: object, code: str) -> None:
    tool = {"name": "t", "x-mcp-annotations": {field: value}}
    with pytest.raises(MCPAdapterError) as excinfo:
        adapt_mcp_document({"tools": [tool]})
    assert excinfo.value.code == code


def test_unknown_x_annotation_field_is_rejected() -> None:
    tool = {"name": "t", "x-mcp-annotations": {"bad": 1}}
    with pytest.raises(MCPAdapterError) as excinfo:
        adapt_mcp_document({"tools": [tool]})
    assert excinfo.value.code == "unknown_field"
    assert excinfo.value.pointer.endswith("/x-mcp-annotations/bad")


def test_x_prefixed_unknown_annotation_is_allowed() -> None:
    adaptation = adapt_mcp_document(
        {"tools": [{"name": "get_x", "x-mcp-annotations": {"x-extra": 1}}]}
    )
    assert adaptation.contract.messages[0].semantic_key == "get_x"


def test_invalid_tool_shapes() -> None:
    with pytest.raises(MCPAdapterError) as excinfo:
        adapt_mcp_document({"tools": ["not an object"]})
    assert excinfo.value.code == "type"

    with pytest.raises(MCPAdapterError) as excinfo:
        adapt_mcp_document({"tools": [{}]})
    assert excinfo.value.code == "required"

    with pytest.raises(MCPAdapterError) as excinfo:
        adapt_mcp_document({"tools": [{"name": 5}]})
    assert excinfo.value.code == "type"


def test_invalid_annotations_types() -> None:
    with pytest.raises(MCPAdapterError) as excinfo:
        adapt_mcp_document({"tools": [{"name": "t", "annotations": []}]})
    assert excinfo.value.code == "type"
    with pytest.raises(MCPAdapterError) as excinfo:
        adapt_mcp_document({"tools": [{"name": "t", "annotations": {"readOnlyHint": "yes"}}]})
    assert excinfo.value.code == "type"


def test_invalid_input_schema_shapes() -> None:
    invalid_schemas = [
        [],
        {"properties": []},
        {"properties": {}, "required": "city"},
        {"properties": {"city": "string"}},
        {"properties": {"city": {"description": 5}}},
    ]
    for schema in invalid_schemas:
        with pytest.raises(MCPAdapterError):
            adapt_mcp_document({"tools": [{"name": "t", "inputSchema": schema}]})


def test_parameter_type_union_and_nullable() -> None:
    adaptation = adapt_mcp_document(
        {
            "tools": [
                {
                    "name": "t",
                    "inputSchema": {
                        "type": "object",
                        "properties": {
                            "value": {"type": ["string", "null"]},
                            "anything": {},
                        },
                    },
                }
            ]
        }
    )
    parameters = adaptation.contract.messages[0].parameters
    assert parameters[0].type == "string"
    assert parameters[0].nullable is True
    assert parameters[1].type == "any"


def test_required_parameter_preconditions_skip_non_identifiers() -> None:
    adaptation = adapt_mcp_document(
        {
            "tools": [
                {
                    "name": "t",
                    "inputSchema": {
                        "type": "object",
                        "properties": {
                            "order-id": {"type": "string"},
                            "class": {"type": "string"},
                            "order_id": {"type": "string"},
                        },
                        "required": ["order-id", "class", "order_id"],
                    },
                }
            ]
        }
    )
    assert adaptation.contract.messages[0].preconditions == ("order_id is not None",)


def test_boolean_input_schema() -> None:
    adaptation = adapt_mcp_document({"tools": [{"name": "t", "inputSchema": True}]})
    assert adaptation.contract.messages[0].parameters == ()


def test_invalid_expression_from_annotations_is_a_schema_error() -> None:
    with pytest.raises(MCPAdapterError) as excinfo:
        adapt_mcp_document(
            {
                "tools": [
                    {
                        "name": "t",
                        "x-mcp-annotations": {"preconditions": ["not valid !!"]},
                    }
                ]
            }
        )
    assert excinfo.value.code == "schema"
    assert excinfo.value.pointer == "/messages/0/preconditions/0"


def test_duplicate_semantic_keys_are_a_schema_error() -> None:
    with pytest.raises(MCPAdapterError) as excinfo:
        adapt_mcp_document(
            {
                "tools": [
                    {"name": "t", "x-mcp-annotations": {"semantic_key": "same"}},
                    {"name": "u", "x-mcp-annotations": {"semantic_key": "same"}},
                ]
            }
        )
    assert excinfo.value.code == "schema"
    assert excinfo.value.pointer == "/messages/1/semantic_key"


def test_invalid_direction() -> None:
    with pytest.raises(MCPAdapterError) as excinfo:
        adapt_mcp_document({"tools": [{"name": "t"}]}, direction="both")
    assert excinfo.value.code == "value"


def test_contract_to_document_round_trips() -> None:
    adaptation = load_mcp_contract(MCP_EXAMPLE)
    document = contract_to_document(adaptation.contract)
    assert parse_contract(document, source_ref="roundtrip.json")[1] == ()
    assert "source_path" not in document["messages"][0]
    assert document["messages"][0]["parameters"][0]["name"] == "city"


def test_mcp_adaptation_serialization() -> None:
    adaptation = load_mcp_contract(MCP_EXAMPLE)
    payload = adaptation.to_dict()
    assert payload["contract"]["name"] == "weather-mcp"
    assert payload["tools"][0]["tool_name"] == "get_weather"
    assert payload["tools"][1]["annotations"]["side_effects"] == "write"


def test_load_mcp_contract_errors(tmp_path: Path) -> None:
    with pytest.raises(MCPAdapterError) as excinfo:
        load_mcp_contract(tmp_path / "missing.json")
    assert excinfo.value.code == "io"

    duplicate = tmp_path / "duplicate.json"
    duplicate.write_text('{"tools": [{"name": "a", "name": "b"}]}', encoding="utf-8")
    with pytest.raises(MCPAdapterError) as excinfo:
        load_mcp_contract(duplicate)
    assert excinfo.value.code == "duplicate_key"


def test_tools_array_document_shape() -> None:
    adaptation = adapt_mcp_document(
        [{"name": "get_weather", "annotations": {"readOnlyHint": True}}],
        source_ref="array.json",
    )
    assert adaptation.contract.name == "mcp-server"
    assert adaptation.tools[0].source_pointer == "/0"


@pytest.mark.parametrize(
    ("name", "expected_type"),
    [
        (None, "null"),
        (1.5, "number"),
        ([], "array"),
        ({}, "object"),
        (True, "boolean"),
    ],
)
def test_invalid_tool_name_types(name: object, expected_type: str) -> None:
    with pytest.raises(MCPAdapterError) as excinfo:
        adapt_mcp_document({"tools": [{"name": name}]})
    assert excinfo.value.code == "type"
    assert expected_type in excinfo.value.message


def test_empty_tool_name_is_rejected() -> None:
    with pytest.raises(MCPAdapterError) as excinfo:
        adapt_mcp_document({"tools": [{"name": "  "}]})
    assert excinfo.value.code == "value"


def test_annotations_with_null_hint_are_ignored() -> None:
    adaptation = adapt_mcp_document(
        {"tools": [{"name": "get_weather", "annotations": {"readOnlyHint": None}}]}
    )
    assert adaptation.contract.messages[0].side_effects == "read"


def test_x_annotations_must_be_an_object() -> None:
    with pytest.raises(MCPAdapterError) as excinfo:
        adapt_mcp_document({"tools": [{"name": "t", "x-mcp-annotations": []}]})
    assert excinfo.value.code == "type"


def test_side_effects_none_has_no_scopes() -> None:
    adaptation = adapt_mcp_document(
        {"tools": [{"name": "ping", "x-mcp-annotations": {"side_effects": "none"}}]}
    )
    assert adaptation.contract.messages[0].side_effect_scopes == ()


@pytest.mark.parametrize(
    "timing",
    [
        {"expected_max_seconds": -1},
        {"min_response_seconds": True},
        {"expected_max_seconds": "1"},
    ],
)
def test_invalid_timing_values(timing: dict) -> None:
    with pytest.raises(MCPAdapterError) as excinfo:
        adapt_mcp_document({"tools": [{"name": "t", "x-mcp-annotations": {"timing": timing}}]})
    assert excinfo.value.code == "value"


def test_tool_description_must_be_a_string() -> None:
    with pytest.raises(MCPAdapterError) as excinfo:
        adapt_mcp_document({"tools": [{"name": "t", "description": 5}]})
    assert excinfo.value.code == "type"


def test_mixed_read_write_verbs_are_mutating() -> None:
    adaptation = adapt_mcp_document(
        {
            "tools": [
                {"name": "get_or_create_user"},
                {"name": "delete_and_list_orders"},
                {"name": "read_then_delete"},
            ]
        }
    )
    messages = adaptation.contract.messages
    assert [message.side_effects for message in messages] == ["write", "write", "write"]
    assert [message.idempotent for message in messages] == [False, False, False]
    assert messages[0].side_effect_scopes == ("user",)
    assert messages[1].side_effect_scopes == ("orders",)
    assert messages[2].side_effect_scopes == ("tool",)


def test_mcp_servers_multiple_tool_owners_are_rejected() -> None:
    with pytest.raises(MCPAdapterError) as excinfo:
        adapt_mcp_document(
            {
                "mcpServers": {
                    "a": {"tools": [{"name": "get_a"}]},
                    "b": {"tools": [{"name": "get_b"}]},
                }
            }
        )
    assert excinfo.value.code == "ambiguous_servers"
    assert excinfo.value.pointer == "/mcpServers"


def test_mcp_servers_empty_first_entry_is_skipped() -> None:
    adaptation = adapt_mcp_document(
        {
            "mcpServers": {
                "empty": {"tools": []},
                "weather": {"tools": [{"name": "get_weather"}]},
            }
        }
    )
    assert adaptation.contract.name == "weather"
    assert adaptation.tools[0].source_pointer == "/mcpServers/weather/tools/0"


def test_required_names_must_be_declared_and_strings() -> None:
    with pytest.raises(MCPAdapterError) as excinfo:
        adapt_mcp_document(
            {
                "tools": [
                    {
                        "name": "t",
                        "inputSchema": {
                            "type": "object",
                            "properties": {"a": {"type": "string"}},
                            "required": ["a", "ghost"],
                        },
                    }
                ]
            }
        )
    assert excinfo.value.code == "invalid_schema"

    with pytest.raises(MCPAdapterError) as excinfo:
        adapt_mcp_document(
            {
                "tools": [
                    {
                        "name": "t",
                        "inputSchema": {
                            "type": "object",
                            "properties": {"a": {"type": "string"}},
                            "required": ["a", 5],
                        },
                    }
                ]
            }
        )
    assert excinfo.value.code == "type"


def test_parameter_type_must_be_string_or_string_array() -> None:
    for raw_type in (5, [], ["string", 5], ""):
        with pytest.raises(MCPAdapterError):
            adapt_mcp_document(
                {
                    "tools": [
                        {
                            "name": "t",
                            "inputSchema": {
                                "type": "object",
                                "properties": {"a": {"type": raw_type}},
                            },
                        }
                    ]
                }
            )


def test_timing_rejects_unknown_fields() -> None:
    with pytest.raises(MCPAdapterError) as excinfo:
        adapt_mcp_document(
            {
                "tools": [
                    {
                        "name": "t",
                        "x-mcp-annotations": {"timing": {"bogus": 1}},
                    }
                ]
            }
        )
    assert excinfo.value.code == "unknown_field"
    assert excinfo.value.pointer.endswith("/timing/bogus")


def test_destructive_verbs_win_over_read_verbs() -> None:
    adaptation = adapt_mcp_document(
        {
            "tools": [
                {"name": "search_and_destroy"},
                {"name": "get_and_purge_cache"},
                {"name": "reset_state"},
            ]
        }
    )
    messages = adaptation.contract.messages
    assert [message.side_effects for message in messages] == ["write", "write", "write"]
    assert messages[1].side_effect_scopes == ("cache",)


def test_mcp_enum_values_are_preserved() -> None:
    adaptation = adapt_mcp_document(
        {
            "tools": [
                {
                    "name": "set_mode",
                    "inputSchema": {
                        "type": "object",
                        "properties": {
                            "mode": {
                                "type": "string",
                                "enum": ["fast", "safe"],
                            }
                        },
                    },
                }
            ]
        }
    )
    parameter = adaptation.contract.messages[0].parameters[0]
    assert parameter.enum == ("fast", "safe")
    assert parameter.to_dict()["enum"] == ["fast", "safe"]


def test_invalid_mcp_enum_is_rejected() -> None:
    with pytest.raises(MCPAdapterError) as excinfo:
        adapt_mcp_document(
            {
                "tools": [
                    {
                        "name": "set_mode",
                        "inputSchema": {
                            "type": "object",
                            "properties": {"mode": {"type": "string", "enum": "fast"}},
                        },
                    }
                ]
            }
        )
    assert excinfo.value.code == "type"

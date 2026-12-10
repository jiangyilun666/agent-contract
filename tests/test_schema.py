from __future__ import annotations

from collections.abc import Iterable

from agent_contract.model import TimingAssumption, canonical_digest
from agent_contract.schema import SchemaIssue, parse_contract
from conftest import minimal_document, valid_document


def parse(document: object) -> tuple[object, tuple[SchemaIssue, ...]]:
    return parse_contract(document, source_ref="test.json")


def codes_by_pointer(issues: Iterable[SchemaIssue]) -> dict[str, str]:
    return {issue.pointer: issue.code for issue in issues}


def test_valid_document_accepts_extensions_and_builds_contract() -> None:
    document = valid_document()
    document["x-generator"] = {"name": "handwritten"}
    document["messages"][0]["x-owner"] = "orders-team"

    contract, issues = parse(document)

    assert issues == ()
    assert contract is not None
    assert contract.name == "order-service"
    assert contract.version == "1.0.0"
    assert contract.description == "provider"
    assert contract.source_ref == "test.json"
    assert contract.digest == canonical_digest(document)
    assert [message.semantic_key for message in contract.provides] == ["order.create"]
    assert contract.consumes == ()
    message = contract.messages[0]
    assert message.source_path == "/messages/0"
    assert message.side_effect_scopes == ("order",)
    assert message.preconditions == ("authenticated",)
    assert message.postconditions == ("order.count == 1",)
    assert message.timing == TimingAssumption(5, 1)


def test_minimal_document_uses_defaults() -> None:
    contract, issues = parse(minimal_document())
    assert issues == ()
    assert contract is not None
    assert contract.description == ""
    message = contract.messages[0]
    assert message.side_effect_scopes == ()
    assert message.preconditions == ()
    assert message.postconditions == ()
    assert message.timing == TimingAssumption()


def test_read_side_effect_may_declare_no_scopes() -> None:
    document = minimal_document()
    document["messages"][0]["side_effects"] = "read"
    document["messages"][0]["side_effect_scopes"] = []

    contract, issues = parse(document)
    assert issues == ()
    assert contract is not None
    assert contract.messages[0].side_effect_scopes == ()


def test_empty_messages_array_is_schema_valid() -> None:
    document = minimal_document()
    document["messages"] = []
    contract, issues = parse(document)
    assert issues == ()
    assert contract is not None
    assert contract.messages == ()


def test_non_object_document_is_rejected() -> None:
    contract, issues = parse([1, 2, 3])
    assert contract is None
    assert len(issues) == 1
    assert issues[0].pointer == ""
    assert issues[0].code == "type"
    assert "JSON object" in issues[0].message
    assert issues[0].to_dict() == {
        "code": "type",
        "pointer": "",
        "message": issues[0].message,
    }


def test_exotic_python_values_use_type_name_fallback() -> None:
    contract, issues = parse((1, 2))
    assert contract is None
    assert issues[0].message.endswith("got tuple")


def test_missing_top_level_required_fields_are_all_reported() -> None:
    contract, issues = parse({})
    assert contract is None
    assert set(codes_by_pointer(issues)) == {
        "/schema_version",
        "/name",
        "/version",
        "/messages",
    }
    assert all(issue.code == "required" for issue in issues)


def test_schema_version_must_be_supported_string() -> None:
    document = valid_document()
    document["schema_version"] = "0.2"
    contract, issues = parse(document)
    assert contract is None
    assert codes_by_pointer(issues)["/schema_version"] == "value"

    document["schema_version"] = 0.1
    _, issues = parse(document)
    assert codes_by_pointer(issues)["/schema_version"] == "type"


def test_unknown_fields_are_rejected_but_x_prefix_is_allowed() -> None:
    document = valid_document()
    document["extra"] = 1
    document["x-ok"] = True
    document["messages"][0]["weird~key/x"] = 1
    document["messages"][0]["x-note"] = "fine"
    document["messages"][0]["timing"]["bogus"] = 1

    contract, issues = parse(document)
    assert contract is None
    assert codes_by_pointer(issues) == {
        "/extra": "unknown_field",
        "/messages/0/weird~0key~1x": "unknown_field",
        "/messages/0/timing/bogus": "unknown_field",
    }


def test_messages_must_be_an_array_of_objects() -> None:
    document = valid_document()
    document["messages"] = {"not": "an array"}
    _, issues = parse(document)
    assert codes_by_pointer(issues)["/messages"] == "type"

    document = valid_document()
    document["messages"] = ["not-an-object"]
    _, issues = parse(document)
    assert codes_by_pointer(issues)["/messages/0"] == "type"


def test_missing_message_required_fields_are_reported() -> None:
    document = valid_document()
    document["messages"] = [{}]
    contract, issues = parse(document)
    assert contract is None
    assert set(codes_by_pointer(issues)) == {
        "/messages/0/name",
        "/messages/0/semantic_key",
        "/messages/0/direction",
        "/messages/0/idempotent",
        "/messages/0/side_effects",
        "/messages/0/failure_semantics",
    }


def test_scalar_types_and_empty_names_are_strict() -> None:
    document = valid_document()
    document["name"] = 5
    document["version"] = None
    document["description"] = []
    document["messages"][0]["name"] = 7
    document["messages"][0]["semantic_key"] = ""
    contract, issues = parse(document)
    assert contract is None
    pointers = codes_by_pointer(issues)
    assert pointers["/name"] == "type"
    assert pointers["/version"] == "type"
    assert pointers["/description"] == "type"
    assert pointers["/messages/0/name"] == "type"
    assert pointers["/messages/0/semantic_key"] == "value"


def test_idempotent_requires_a_real_boolean() -> None:
    document = valid_document()
    document["messages"][0]["idempotent"] = "yes"
    _, issues = parse(document)
    assert codes_by_pointer(issues)["/messages/0/idempotent"] == "type"
    assert "got string" in issues[0].message

    document = valid_document()
    document["messages"][0]["idempotent"] = 1
    _, issues = parse(document)
    assert codes_by_pointer(issues)["/messages/0/idempotent"] == "type"
    assert "got integer" in issues[0].message


def test_enum_fields_reject_unknown_values() -> None:
    document = valid_document()
    document["messages"][0]["direction"] = "both"
    document["messages"][0]["side_effects"] = "destroy"
    document["messages"][0]["failure_semantics"] = "maybe"
    _, issues = parse(document)
    pointers = codes_by_pointer(issues)
    assert pointers["/messages/0/direction"] == "enum"
    assert pointers["/messages/0/side_effects"] == "enum"
    assert pointers["/messages/0/failure_semantics"] == "enum"


def test_enum_fields_reject_non_string_values() -> None:
    document = valid_document()
    document["messages"][0]["direction"] = 5
    document["messages"][0]["side_effects"] = []
    document["messages"][0]["failure_semantics"] = None
    _, issues = parse(document)
    pointers = codes_by_pointer(issues)
    assert pointers["/messages/0/direction"] == "type"
    assert pointers["/messages/0/side_effects"] == "type"
    assert pointers["/messages/0/failure_semantics"] == "type"


def test_side_effect_scope_constraints() -> None:
    for side_effects in ("write", "append"):
        document = valid_document()
        document["messages"][0]["side_effects"] = side_effects
        document["messages"][0]["side_effect_scopes"] = []
        _, issues = parse(document)
        assert codes_by_pointer(issues)["/messages/0/side_effect_scopes"] == "constraint"

    document = valid_document()
    document["messages"][0]["side_effects"] = "none"
    document["messages"][0]["side_effect_scopes"] = ["order"]
    _, issues = parse(document)
    assert codes_by_pointer(issues)["/messages/0/side_effect_scopes"] == "constraint"


def test_side_effect_scopes_require_dotted_names() -> None:
    document = valid_document()
    document["messages"][0]["side_effect_scopes"] = [
        "order..item",
        ".order",
        "order item",
        "order.item",
        "order\n",
    ]
    contract, issues = parse(document)
    assert contract is None
    pointers = codes_by_pointer(issues)
    assert pointers["/messages/0/side_effect_scopes/0"] == "value"
    assert pointers["/messages/0/side_effect_scopes/1"] == "value"
    assert pointers["/messages/0/side_effect_scopes/2"] == "value"
    assert pointers["/messages/0/side_effect_scopes/4"] == "value"
    assert "/messages/0/side_effect_scopes/3" not in pointers


def test_side_effect_scopes_allow_resource_wildcards() -> None:
    document = valid_document()
    document["messages"][0]["side_effect_scopes"] = ["order.*", "order.**"]
    contract, issues = parse(document)
    assert issues == ()
    assert contract is not None
    assert contract.messages[0].side_effect_scopes == ("order.*", "order.**")


def test_side_effect_scopes_reject_non_arrays_and_non_strings() -> None:
    document = valid_document()
    document["messages"][0]["side_effect_scopes"] = "order"
    _, issues = parse(document)
    assert codes_by_pointer(issues)["/messages/0/side_effect_scopes"] == "type"

    document = valid_document()
    document["messages"][0]["side_effect_scopes"] = ["order", 3, ""]
    _, issues = parse(document)
    pointers = codes_by_pointer(issues)
    assert pointers["/messages/0/side_effect_scopes/1"] == "type"
    assert pointers["/messages/0/side_effect_scopes/2"] == "value"


def test_preconditions_and_postconditions_are_string_arrays() -> None:
    document = valid_document()
    document["messages"][0]["preconditions"] = "authenticated"
    document["messages"][0]["postconditions"] = ["", 5]
    _, issues = parse(document)
    pointers = codes_by_pointer(issues)
    assert pointers["/messages/0/preconditions"] == "type"
    assert pointers["/messages/0/postconditions/0"] == "value"
    assert pointers["/messages/0/postconditions/1"] == "type"


def test_timing_values_are_non_negative_integers_or_null() -> None:
    document = valid_document()
    document["messages"][0]["timing"] = {
        "expected_max_seconds": -1,
        "min_response_seconds": True,
    }
    _, issues = parse(document)
    pointers = codes_by_pointer(issues)
    assert pointers["/messages/0/timing/expected_max_seconds"] == "range"
    assert pointers["/messages/0/timing/min_response_seconds"] == "type"

    document = valid_document()
    document["messages"][0]["timing"] = {
        "expected_max_seconds": "5",
        "min_response_seconds": 1.5,
    }
    _, issues = parse(document)
    pointers = codes_by_pointer(issues)
    assert pointers["/messages/0/timing/expected_max_seconds"] == "type"
    assert pointers["/messages/0/timing/min_response_seconds"] == "type"


def test_timing_null_values_and_non_object_timing() -> None:
    document = valid_document()
    document["messages"][0]["timing"] = {
        "expected_max_seconds": None,
        "min_response_seconds": None,
    }
    contract, issues = parse(document)
    assert issues == ()
    assert contract is not None
    assert contract.messages[0].timing == TimingAssumption()

    document["messages"][0]["timing"] = []
    _, issues = parse(document)
    assert codes_by_pointer(issues)["/messages/0/timing"] == "type"


def test_duplicate_direction_and_semantic_key_is_rejected() -> None:
    document = valid_document()
    duplicate = dict(document["messages"][0])
    document["messages"].append(duplicate)
    contract, issues = parse(document)
    assert contract is None
    assert codes_by_pointer(issues)["/messages/1/semantic_key"] == "duplicate"
    assert "/messages/0/semantic_key" in issues[0].message


def test_same_semantic_key_is_allowed_across_directions() -> None:
    document = valid_document()
    consumed = dict(document["messages"][0])
    consumed["direction"] = "consume"
    document["messages"].append(consumed)
    contract, issues = parse(document)
    assert issues == ()
    assert contract is not None
    assert len(contract.provides) == 1
    assert len(contract.consumes) == 1


def test_message_description_and_parameters_round_trip() -> None:
    document = valid_document()
    document["messages"][0]["description"] = "Create one order"
    document["messages"][0]["parameters"] = [
        {
            "name": "order_id",
            "type": "string",
            "required": True,
            "nullable": False,
            "description": "Order id",
            "enum": ["A", "B"],
        },
        {"name": "dry_run"},
    ]
    contract, issues = parse(document)
    assert issues == ()
    assert contract is not None
    message = contract.messages[0]
    assert message.description == "Create one order"
    assert [parameter.name for parameter in message.parameters] == [
        "order_id",
        "dry_run",
    ]
    assert message.parameters[0].type == "string"
    assert message.parameters[0].required is True
    assert message.parameters[0].enum == ("A", "B")
    assert message.parameters[1].type == "any"
    assert message.parameters[1].required is False


def test_parameter_validation_errors() -> None:
    document = valid_document()
    message = document["messages"][0]
    message["parameters"] = [
        "not-an-object",
        {},
        {
            "name": "ok",
            "type": 5,
            "required": "yes",
            "nullable": 1,
            "description": 3,
            "unknown": True,
        },
    ]
    contract, issues = parse(document)
    assert contract is None
    pointers = codes_by_pointer(issues)
    assert pointers["/messages/0/parameters/0"] == "type"
    assert pointers["/messages/0/parameters/1/name"] == "required"
    assert pointers["/messages/0/parameters/2/type"] == "type"
    assert pointers["/messages/0/parameters/2/required"] == "type"
    assert pointers["/messages/0/parameters/2/nullable"] == "type"
    assert pointers["/messages/0/parameters/2/description"] == "type"
    assert pointers["/messages/0/parameters/2/unknown"] == "unknown_field"


def test_parameter_enum_must_be_an_array_of_scalars() -> None:
    document = valid_document()
    document["messages"][0]["parameters"] = [
        {"name": "mode", "enum": "fast"},
    ]
    _, issues = parse(document)
    assert codes_by_pointer(issues)["/messages/0/parameters/0/enum"] == "type"

    document = valid_document()
    document["messages"][0]["parameters"] = [
        {"name": "mode", "enum": ["fast", ["nested"]]},
    ]
    _, issues = parse(document)
    assert codes_by_pointer(issues)["/messages/0/parameters/0/enum/1"] == "type"


def test_parameters_must_be_an_array_or_null() -> None:
    document = valid_document()
    document["messages"][0]["parameters"] = "not-an-array"
    _, issues = parse(document)
    assert codes_by_pointer(issues)["/messages/0/parameters"] == "type"

    document = valid_document()
    document["messages"][0]["parameters"] = None
    contract, issues = parse(document)
    assert issues == ()
    assert contract is not None
    assert contract.messages[0].parameters == ()


def test_message_description_must_be_a_string() -> None:
    document = valid_document()
    document["messages"][0]["description"] = 5
    _, issues = parse(document)
    assert codes_by_pointer(issues)["/messages/0/description"] == "type"


def test_multiple_independent_errors_are_aggregated() -> None:
    document = valid_document()
    document["messages"][0]["idempotent"] = "yes"
    document["messages"][0]["direction"] = "sideways"
    document["messages"][0]["unknown"] = 1
    contract, issues = parse(document)
    assert contract is None
    assert len(issues) >= 3
    assert set(codes_by_pointer(issues)) >= {
        "/messages/0/idempotent",
        "/messages/0/direction",
        "/messages/0/unknown",
    }

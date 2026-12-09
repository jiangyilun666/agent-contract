from __future__ import annotations

import re

import pytest

from agent_contract.interceptor import (
    ContractGuard,
    GuardDecision,
    RuntimeViolation,
)
from agent_contract.observability import Tracer
from conftest import make_contract, make_message


def provider_contract(preconditions=("order.status == 'pending'",)):
    return make_contract(
        [
            make_message(
                "order.create",
                name="CreateOrder",
                preconditions=preconditions,
                side_effects="write",
                scopes=("order",),
            )
        ],
        name="provider",
    )


def consumer_contract():
    return make_contract(
        [
            make_message(
                "order.create",
                direction="consume",
                side_effects="write",
                scopes=("order",),
            )
        ],
        name="consumer",
        source_ref="consumer.json",
    )


def test_guard_allows_valid_payload() -> None:
    guard = ContractGuard(provider_contract())
    decision = guard.guard_request("order.create", {"order": {"status": "pending"}})
    assert isinstance(decision, GuardDecision)
    assert decision.allowed is True
    assert decision.message_name == "CreateOrder"
    assert decision.evaluated == ("order.status == 'pending'",)
    assert re.fullmatch(r"00-[0-9a-f]{32}-[0-9a-f]{16}-01", decision.traceparent)
    assert guard.tracer.spans[0].status == "OK"


def test_guard_blocks_violating_payload_without_calling_handler() -> None:
    guard = ContractGuard(provider_contract())
    calls: list[dict] = []

    def handler(payload):
        calls.append(dict(payload))
        return "executed"

    wrapped = guard.wrap(handler, "order.create")
    with pytest.raises(RuntimeViolation) as excinfo:
        wrapped({"order": {"status": "paid"}})
    violation = excinfo.value
    assert calls == []
    assert violation.code == "precondition_failed"
    assert violation.expression == "order.status == 'pending'"
    assert violation.payload_keys == ("order",)
    assert violation.traceparent is not None
    assert "order.status == 'pending'" in str(violation)
    assert violation.to_dict()["error"] == "runtime_violation"

    span = guard.tracer.spans[0]
    assert span.status == "ERROR"
    assert span.events[0]["name"] == "runtime.violation"


def test_guard_wrap_executes_handler_when_valid() -> None:
    guard = ContractGuard(provider_contract())
    wrapped = guard.wrap(lambda payload: payload["order"]["status"], "order.create")
    assert wrapped({"order": {"status": "pending"}}) == "pending"


def test_guard_unknown_operation() -> None:
    guard = ContractGuard(provider_contract())
    with pytest.raises(RuntimeViolation) as excinfo:
        guard.guard_request("order.missing", {})
    assert excinfo.value.code == "unknown_operation"
    assert "does not provide" in excinfo.value.message


def test_guard_rejects_non_mapping_payload() -> None:
    guard = ContractGuard(provider_contract(preconditions=()))
    with pytest.raises(RuntimeViolation) as excinfo:
        guard.guard_request("order.create", ["not", "a", "mapping"])  # type: ignore[arg-type]
    assert excinfo.value.code == "payload_not_object"


def test_guard_checks_optional_consumer() -> None:
    guard = ContractGuard(provider_contract(), consumer=consumer_contract())
    guard.guard_request("order.create", {"order": {"status": "pending"}})

    other_consumer = make_contract(
        [make_message("other", direction="consume")],
        name="consumer",
    )
    mismatch = ContractGuard(provider_contract(), consumer=other_consumer)
    with pytest.raises(RuntimeViolation) as excinfo:
        mismatch.guard_request("order.create", {"order": {"status": "pending"}})
    assert excinfo.value.code == "consumer_mismatch"


def test_guard_treats_evaluation_errors_as_violations() -> None:
    guard = ContractGuard(provider_contract(preconditions=("1 / order.amount > 0",)))
    with pytest.raises(RuntimeViolation) as excinfo:
        guard.guard_request("order.create", {"order": {"amount": 0}})
    assert excinfo.value.code == "precondition_failed"
    assert "division by zero" in excinfo.value.message


def test_guard_treats_invalid_expression_as_violation() -> None:
    contract = make_contract(
        [
            make_message(
                "order.create",
                preconditions=("not valid syntax !!",),
            )
        ],
        name="provider",
    )
    guard = ContractGuard(contract)
    with pytest.raises(RuntimeViolation) as excinfo:
        guard.guard_request("order.create", {})
    assert excinfo.value.code == "precondition_failed"
    assert "invalid expression" in excinfo.value.message


def test_guard_with_no_preconditions_allows_everything() -> None:
    guard = ContractGuard(provider_contract(preconditions=()))
    decision = guard.guard_request("order.create", {})
    assert decision.allowed is True
    assert decision.evaluated == ()


def test_guard_uses_supplied_tracer() -> None:
    tracer = Tracer(service_name="custom")
    guard = ContractGuard(provider_contract(), tracer=tracer)
    guard.guard_request("order.create", {"order": {"status": "pending"}})
    assert guard.tracer is tracer
    assert tracer.spans[0].name == "agent_contract.runtime.guard"


def test_intercept_alias_and_decision_serialization() -> None:
    guard = ContractGuard(provider_contract())
    decision = guard.intercept("order.create", {"order": {"status": "pending"}})
    assert decision.to_dict() == {
        "allowed": True,
        "semantic_key": "order.create",
        "message_name": "CreateOrder",
        "traceparent": decision.traceparent,
        "evaluated": ["order.status == 'pending'"],
    }
    assert isinstance(guard.tracer.spans, list)


def test_guard_missing_field_fails_precondition() -> None:
    guard = ContractGuard(provider_contract())
    with pytest.raises(RuntimeViolation):
        guard.guard_request("order.create", {})


def test_mcp_required_parameters_are_enforced_with_custom_preconditions() -> None:
    from agent_contract.adapters.mcp import load_mcp_contract

    contract = load_mcp_contract("examples/mcp/weather-server.json").contract
    guard = ContractGuard(contract)
    with pytest.raises(RuntimeViolation) as excinfo:
        guard.guard_request("alert.create", {"user": {"role": "admin"}})
    assert excinfo.value.code == "precondition_failed"
    assert "city is not None" in str(excinfo.value)

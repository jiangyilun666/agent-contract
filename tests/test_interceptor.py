from __future__ import annotations

import re
import time
from collections.abc import Mapping
from typing import Any

import pytest

from agent_contract.interceptor import (
    ContractGuard,
    GuardDecision,
    HandlerTimeoutError,
    RuntimeViolation,
)
from agent_contract.model import TimingAssumption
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
    with pytest.raises(RuntimeViolation) as excinfo:
        guard.guard_request("order.create", {})
    assert excinfo.value.code == "missing_field"


def test_mcp_required_parameters_are_enforced_with_custom_preconditions() -> None:
    from agent_contract.adapters.mcp import load_mcp_contract

    contract = load_mcp_contract("examples/mcp/weather-server.json").contract
    guard = ContractGuard(contract)
    with pytest.raises(RuntimeViolation) as excinfo:
        guard.guard_request("alert.create", {"user": {"role": "admin"}})
    assert excinfo.value.code == "missing_field"
    assert "city is not None" in str(excinfo.value)


def response_contract(postconditions=("order.count == 1",), side_effects="none"):
    return make_contract(
        [
            make_message(
                "order.create",
                name="CreateOrder",
                preconditions=(),
                postconditions=postconditions,
                side_effects=side_effects,
                scopes=("order",) if side_effects in ("write", "append") else (),
            )
        ],
        name="provider",
    )


def test_wrap_validates_postconditions_and_blocks_bad_response() -> None:
    guard = ContractGuard(response_contract())
    calls: list[object] = []

    def handler(payload):
        calls.append(payload)
        return {"order": {"count": 1}}

    wrapped = guard.wrap(handler, "order.create")
    assert wrapped({"order": {"status": "pending"}}) == {"order": {"count": 1}}
    assert len(calls) == 1

    bad = guard.wrap(lambda payload: {"order": {"count": 0}}, "order.create")
    with pytest.raises(RuntimeViolation) as excinfo:
        bad({})
    assert excinfo.value.code == "postcondition_failed"
    assert "order.count == 1" in str(excinfo.value)


def test_postcondition_missing_field_and_non_mapping_are_blocked() -> None:
    guard = ContractGuard(response_contract())
    with pytest.raises(RuntimeViolation) as excinfo:
        guard.guard_response("order.create", {})
    assert excinfo.value.code == "missing_field"

    with pytest.raises(RuntimeViolation) as excinfo:
        guard.guard_response("order.create", "not-a-mapping")
    assert excinfo.value.code == "invalid_response"


def test_guard_response_side_effect_mismatch() -> None:
    guard = ContractGuard(
        response_contract(postconditions=(), side_effects="read"),
        side_effects_extractor=lambda result: result.get("observed"),
    )
    with pytest.raises(RuntimeViolation) as excinfo:
        guard.guard_response("order.create", {"observed": "write"})
    assert excinfo.value.code == "side_effect_mismatch"
    assert excinfo.value.declared_side_effects == "read"
    assert excinfo.value.observed_side_effects == "write"


def test_guard_response_rejects_invalid_side_effects() -> None:
    guard = ContractGuard(response_contract(postconditions=(), side_effects="read"))
    with pytest.raises(RuntimeViolation) as excinfo:
        guard.guard_response("order.create", {}, observed_side_effects="destroy")
    assert excinfo.value.code == "invalid_side_effects"


def test_guard_response_accepts_matching_side_effects_and_decision() -> None:
    guard = ContractGuard(response_contract(postconditions=(), side_effects="read"))
    decision = guard.guard_response("order.create", {}, observed_side_effects="read")
    assert decision.allowed is True
    assert decision.observed_side_effects == "read"
    assert decision.to_dict()["postconditions"] == []
    assert len(guard.tracer.spans) == 1


def test_present_makes_optional_field_intent_explicit() -> None:
    contract = make_contract(
        [
            make_message(
                "order.create",
                preconditions=("present(order.cancelled) and not order.cancelled",),
            )
        ],
        name="provider",
    )
    guard = ContractGuard(contract)
    with pytest.raises(RuntimeViolation):
        guard.guard_request("order.create", {"order": {}})
    decision = guard.guard_request("order.create", {"order": {"cancelled": False}})
    assert decision.allowed is True


def test_guard_response_reads_observed_side_effects_convention() -> None:
    guard = ContractGuard(response_contract(postconditions=(), side_effects="read"))
    with pytest.raises(RuntimeViolation) as excinfo:
        guard.guard_response("order.create", {"observed_side_effects": "write"})
    assert excinfo.value.code == "side_effect_mismatch"


def test_guard_response_reads_side_effects_convention() -> None:
    guard = ContractGuard(response_contract(postconditions=(), side_effects="read"))
    with pytest.raises(RuntimeViolation) as excinfo:
        guard.guard_response("order.create", {"side_effects": "write"})
    assert excinfo.value.code == "side_effect_mismatch"


def test_wrap_caches_by_request_id_and_skips_second_handler_call() -> None:
    guard = ContractGuard(response_contract(postconditions=()))
    calls: list[Mapping[str, Any]] = []

    def handler(payload):
        calls.append(payload)
        return {"ok": len(calls)}

    wrapped = guard.wrap(handler, "order.create")
    first = wrapped({"request_id": "req-1", "value": 1})
    second = wrapped({"request_id": "req-1", "value": 2})
    assert first == {"ok": 1}
    assert second == first
    assert len(calls) == 1
    assert guard.cache_hits == 1

    third = wrapped({"request_id": "req-2"})
    assert third == {"ok": 2}
    assert len(calls) == 2

    guard.clear_idempotency_cache()
    wrapped({"request_id": "req-2"})
    assert len(calls) == 3


def test_idempotency_cache_can_be_disabled() -> None:
    guard = ContractGuard(response_contract(postconditions=()), idempotency_cache_size=0)
    calls: list[int] = []

    def handler(payload):
        calls.append(1)
        return {"ok": len(calls)}

    wrapped = guard.wrap(handler, "order.create")
    wrapped({"request_id": "same"})
    wrapped({"request_id": "same"})
    assert len(calls) == 2
    assert guard.cache_hits == 0


def test_handler_timeout_terminal_and_retryable() -> None:
    terminal = make_contract(
        [
            make_message(
                "order.create",
                preconditions=(),
                timing=TimingAssumption(expected_max_seconds=0),
                failure_semantics="terminal",
            )
        ],
        name="provider",
    )
    guard = ContractGuard(terminal)

    def slow(payload):
        time.sleep(0.05)
        return {"ok": True}

    with pytest.raises(HandlerTimeoutError) as excinfo:
        guard.wrap(slow, "order.create")({})
    assert isinstance(excinfo.value, TimeoutError)
    assert excinfo.value.code == "timeout"
    assert excinfo.value.retryable is False
    assert excinfo.value.timeout_seconds == 0

    retryable = make_contract(
        [
            make_message(
                "order.create",
                preconditions=(),
                timing=TimingAssumption(expected_max_seconds=0),
                failure_semantics="retryable",
            )
        ],
        name="provider",
    )
    with pytest.raises(HandlerTimeoutError) as excinfo:
        ContractGuard(retryable).wrap(slow, "order.create")({})
    assert excinfo.value.retryable is True


def test_no_timeout_configured_runs_handler_normally() -> None:
    guard = ContractGuard(response_contract(postconditions=()))
    wrapped = guard.wrap(lambda payload: {"ok": True}, "order.create")
    assert wrapped({"request_id": "no-timeout"}) == {"ok": True}


def test_handler_exception_propagates_through_timeout_wrapper() -> None:
    contract = make_contract(
        [
            make_message(
                "order.create",
                preconditions=(),
                timing=TimingAssumption(expected_max_seconds=5),
            )
        ],
        name="provider",
    )
    guard = ContractGuard(contract)

    def boom(payload):
        raise ValueError("boom")

    with pytest.raises(ValueError, match="boom"):
        guard.wrap(boom, "order.create")({})


def test_timeout_error_serialization_and_guard_response_unknown() -> None:
    contract = make_contract(
        [
            make_message(
                "order.create",
                preconditions=(),
                timing=TimingAssumption(expected_max_seconds=0),
                failure_semantics="retryable",
            )
        ],
        name="provider",
    )
    guard = ContractGuard(contract)

    def slow(payload):
        time.sleep(0.05)
        return {"ok": True}

    with pytest.raises(HandlerTimeoutError) as excinfo:
        guard.wrap(slow, "order.create")({})
    payload = excinfo.value.to_dict()
    assert payload["retryable"] is True
    assert payload["timeout_seconds"] == 0

    with pytest.raises(RuntimeViolation) as missing:
        guard.guard_response("order.missing", {})
    assert missing.value.code == "unknown_operation"


def test_postcondition_evaluation_error_is_a_violation() -> None:
    contract = make_contract(
        [
            make_message(
                "order.create",
                preconditions=(),
                postconditions=("1 / order.amount > 0",),
                side_effects="none",
            )
        ],
        name="provider",
    )
    guard = ContractGuard(contract)
    with pytest.raises(RuntimeViolation) as excinfo:
        guard.guard_response("order.create", {"order": {"amount": 0}})
    assert excinfo.value.code == "postcondition_failed"


def test_idempotency_cache_eviction() -> None:
    guard = ContractGuard(response_contract(postconditions=()), idempotency_cache_size=1)
    calls: list[int] = []

    def handler(payload):
        calls.append(1)
        return {"call": len(calls)}

    wrapped = guard.wrap(handler, "order.create")
    wrapped({"request_id": "one"})
    wrapped({"request_id": "two"})
    wrapped({"request_id": "one"})
    assert len(calls) == 3

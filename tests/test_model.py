from __future__ import annotations

from agent_contract.model import (
    AgentContract,
    MatchedMessagePair,
    MessageSpec,
    TimingAssumption,
    canonical_digest,
)
from conftest import make_contract, make_message


def test_timing_assumption_defaults_and_serialization() -> None:
    timing = TimingAssumption()
    assert timing.expected_max_seconds is None
    assert timing.min_response_seconds is None
    assert timing.to_dict() == {
        "expected_max_seconds": None,
        "min_response_seconds": None,
    }

    explicit = TimingAssumption(expected_max_seconds=3, min_response_seconds=1)
    assert explicit.to_dict() == {
        "expected_max_seconds": 3,
        "min_response_seconds": 1,
    }


def test_message_spec_to_dict_round_trips_all_fields() -> None:
    message = MessageSpec(
        name="CreateOrder",
        semantic_key="order.create",
        direction="provide",
        idempotent=True,
        side_effects="append",
        side_effect_scopes=("order", "order.item"),
        failure_semantics="partial",
        timing=TimingAssumption(5, 2),
        preconditions=("authenticated",),
        postconditions=("order exists",),
        source_path="/messages/7",
    )
    payload = message.to_dict()
    assert payload == {
        "name": "CreateOrder",
        "semantic_key": "order.create",
        "direction": "provide",
        "idempotent": True,
        "side_effects": "append",
        "description": "",
        "side_effect_scopes": ["order", "order.item"],
        "failure_semantics": "partial",
        "timing": {"expected_max_seconds": 5, "min_response_seconds": 2},
        "preconditions": ["authenticated"],
        "postconditions": ["order exists"],
        "parameters": [],
        "source_path": "/messages/7",
    }


def test_contract_derives_sorted_provides_and_consumes() -> None:
    messages = (
        make_message("b.provide", source_path="/messages/0"),
        make_message("a.provide", source_path="/messages/1"),
        make_message("z.consume", direction="consume", source_path="/messages/2"),
        make_message("y.consume", direction="consume", source_path="/messages/3"),
    )
    contract = make_contract(messages)
    assert [message.semantic_key for message in contract.provides] == [
        "a.provide",
        "b.provide",
    ]
    assert [message.semantic_key for message in contract.consumes] == [
        "y.consume",
        "z.consume",
    ]


def test_contract_with_no_messages_has_empty_indexes() -> None:
    contract = AgentContract(
        name="empty",
        version="1.0.0",
        description="",
        messages=(),
        source_ref="empty.json",
        digest="sha256:abc",
    )
    assert contract.provides == ()
    assert contract.consumes == ()
    assert contract.messages == ()


def test_canonical_digest_ignores_whitespace_and_key_order() -> None:
    left = {"b": 2, "a": [1, {"d": 4, "c": 3}]}
    right = {"a": [1, {"c": 3, "d": 4}], "b": 2}
    assert canonical_digest(left) == canonical_digest(right)
    assert canonical_digest(left).startswith("sha256:")
    assert len(canonical_digest(left)) == len("sha256:") + 64


def test_canonical_digest_is_order_sensitive_for_arrays() -> None:
    assert canonical_digest([1, 2]) != canonical_digest([2, 1])


def test_matched_message_pair_serialization() -> None:
    provider = make_message("order.create", name="CreateOrder")
    consumer = make_message("order.create", name="CreateOrderCall", direction="consume")
    pair = MatchedMessagePair(
        semantic_key="order.create",
        provider_side="order-service",
        provider_message=provider,
        consumer_message=consumer,
    )
    assert pair.to_dict() == {
        "semantic_key": "order.create",
        "provider_side": "order-service",
        "provider_message": "CreateOrder",
        "consumer_message": "CreateOrderCall",
    }

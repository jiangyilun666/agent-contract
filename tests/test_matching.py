from __future__ import annotations

from agent_contract.matching import match_contracts
from conftest import make_contract, make_message


def test_matching_joins_provide_to_consume_and_reports_both_differences() -> None:
    provider = make_contract(
        [
            make_message("order.create", name="CreateOrder"),
            make_message("order.get", name="GetOrder", side_effects="read", scopes=()),
            make_message("order.cancel", direction="consume", name="CancelOrder"),
        ],
        name="order-service",
    )
    consumer = make_contract(
        [
            make_message("order.get", direction="consume", name="FetchOrder", side_effects="read"),
            make_message("order.list", direction="consume", name="ListOrders"),
            make_message("order.create", direction="provide", name="Ignored"),
        ],
        name="checkout-agent",
        source_ref="consumer.json",
    )

    match = match_contracts(provider, consumer)

    assert [pair.semantic_key for pair in match.pairs] == ["order.get"]
    pair = match.pairs[0]
    assert pair.provider_side == "order-service"
    assert pair.provider_message.name == "GetOrder"
    assert pair.consumer_message.name == "FetchOrder"

    assert [message.semantic_key for message in match.unmatched_provider] == ["order.create"]
    assert [message.semantic_key for message in match.unmatched_consumer] == ["order.list"]


def test_matching_ignores_wrong_directions_on_both_sides() -> None:
    provider = make_contract(
        [
            make_message("a", direction="consume"),
            make_message("b", direction="provide"),
        ],
        name="provider",
    )
    consumer = make_contract(
        [
            make_message("a", direction="provide"),
            make_message("b", direction="consume"),
        ],
        name="consumer",
        source_ref="consumer.json",
    )

    match = match_contracts(provider, consumer)

    assert [pair.semantic_key for pair in match.pairs] == ["b"]
    assert [message.semantic_key for message in match.unmatched_provider] == []
    assert [message.semantic_key for message in match.unmatched_consumer] == []


def test_matching_empty_contracts() -> None:
    provider = make_contract([], name="p")
    consumer = make_contract([], name="c", source_ref="c.json")
    match = match_contracts(provider, consumer)
    assert match.pairs == ()
    assert match.unmatched_provider == ()
    assert match.unmatched_consumer == ()
    assert match.provider is provider
    assert match.consumer is consumer


def test_pairs_are_sorted_by_semantic_key() -> None:
    provider = make_contract(
        [
            make_message("zeta"),
            make_message("alpha"),
            make_message("mu"),
        ]
    )
    consumer = make_contract(
        [
            make_message("mu", direction="consume"),
            make_message("zeta", direction="consume"),
            make_message("alpha", direction="consume"),
        ],
        source_ref="consumer.json",
    )
    match = match_contracts(provider, consumer)
    assert [pair.semantic_key for pair in match.pairs] == ["alpha", "mu", "zeta"]

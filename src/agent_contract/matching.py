"""Match provider ``provide`` messages with consumer ``consume`` messages."""

from __future__ import annotations

from dataclasses import dataclass

from .model import AgentContract, MatchedMessagePair, MessageSpec


@dataclass(frozen=True)
class MatchResult:
    """The symmetric difference of two contracts' semantic surfaces."""

    provider: AgentContract
    consumer: AgentContract
    pairs: tuple[MatchedMessagePair, ...]
    unmatched_provider: tuple[MessageSpec, ...]
    unmatched_consumer: tuple[MessageSpec, ...]


def match_contracts(provider: AgentContract, consumer: AgentContract) -> MatchResult:
    """Join the contracts on ``semantic_key``.

    Only the provider's ``provide`` messages and the consumer's ``consume``
    messages participate.  Both sides are schema-checked to contain unique
    ``(direction, semantic_key)`` pairs before this function is called.
    """

    provider_by_key = {message.semantic_key: message for message in provider.provides}
    consumer_by_key = {message.semantic_key: message for message in consumer.consumes}

    matched_keys = sorted(provider_by_key.keys() & consumer_by_key.keys())
    pairs = tuple(
        MatchedMessagePair(
            semantic_key=key,
            provider_side=provider.name,
            provider_message=provider_by_key[key],
            consumer_message=consumer_by_key[key],
        )
        for key in matched_keys
    )

    unmatched_provider = tuple(
        provider_by_key[key] for key in sorted(provider_by_key.keys() - consumer_by_key.keys())
    )
    unmatched_consumer = tuple(
        consumer_by_key[key] for key in sorted(consumer_by_key.keys() - provider_by_key.keys())
    )

    return MatchResult(
        provider=provider,
        consumer=consumer,
        pairs=pairs,
        unmatched_provider=unmatched_provider,
        unmatched_consumer=unmatched_consumer,
    )

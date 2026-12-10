"""Immutable data model for agent semantic contracts.

Everything in this module is a frozen dataclass: a loaded contract cannot be
mutated after parsing, so findings always refer to the exact bytes that were
validated.  ``provides`` and ``consumes`` are derived indexes maintained by
``AgentContract.__post_init__``.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

SCHEMA_VERSION = "0.1"

DIRECTIONS = ("provide", "consume")
SIDE_EFFECTS = ("none", "read", "write", "append")
FAILURE_SEMANTICS = ("retryable", "terminal", "partial")

WRITE_SIDE_EFFECTS = frozenset({"write", "append"})

SEVERITY_ERROR = "error"
SEVERITY_WARNING = "warning"


def canonical_digest(document: Any) -> str:
    """Return a stable ``sha256:`` digest for a parsed JSON document.

    Keys are sorted and whitespace is removed, so reformatting a contract does
    not change its identity.  Message order is significant and is preserved.
    """

    payload = json.dumps(
        document,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class TimingAssumption:
    """Timing expectations, both expressed in whole seconds.

    ``expected_max_seconds`` is how long the consumer is willing to wait for a
    response.  ``min_response_seconds`` is the provider's declared lower bound
    before an answer can possibly be produced.
    """

    expected_max_seconds: int | None = None
    min_response_seconds: int | None = None

    def to_dict(self) -> dict[str, int | None]:
        return {
            "expected_max_seconds": self.expected_max_seconds,
            "min_response_seconds": self.min_response_seconds,
        }


@dataclass(frozen=True)
class ParameterSpec:
    """One declared tool parameter, extracted from MCP ``inputSchema``."""

    name: str
    type: str = "any"
    required: bool = False
    nullable: bool = False
    description: str = ""
    enum: tuple[Any, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "type": self.type,
            "required": self.required,
            "nullable": self.nullable,
            "description": self.description,
            "enum": list(self.enum),
        }


@dataclass(frozen=True)
class MessageSpec:
    """One declared message (an operation) in a contract."""

    name: str
    semantic_key: str
    direction: str
    idempotent: bool
    side_effects: str
    description: str = ""
    side_effect_scopes: tuple[str, ...] = ()
    failure_semantics: str = "terminal"
    timing: TimingAssumption = field(default_factory=TimingAssumption)
    preconditions: tuple[str, ...] = ()
    postconditions: tuple[str, ...] = ()
    parameters: tuple[ParameterSpec, ...] = ()
    source_path: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "semantic_key": self.semantic_key,
            "direction": self.direction,
            "idempotent": self.idempotent,
            "side_effects": self.side_effects,
            "description": self.description,
            "side_effect_scopes": list(self.side_effect_scopes),
            "failure_semantics": self.failure_semantics,
            "timing": self.timing.to_dict(),
            "preconditions": list(self.preconditions),
            "postconditions": list(self.postconditions),
            "parameters": [parameter.to_dict() for parameter in self.parameters],
            "source_path": self.source_path,
        }


@dataclass(frozen=True)
class AgentContract:
    """A validated contract plus its provenance and derived message indexes."""

    name: str
    version: str
    description: str
    messages: tuple[MessageSpec, ...]
    source_ref: str
    digest: str
    provides: tuple[MessageSpec, ...] = field(init=False, default=(), repr=False)
    consumes: tuple[MessageSpec, ...] = field(init=False, default=(), repr=False)

    def __post_init__(self) -> None:
        provides = tuple(
            sorted(
                (message for message in self.messages if message.direction == "provide"),
                key=lambda message: (message.semantic_key, message.source_path),
            )
        )
        consumes = tuple(
            sorted(
                (message for message in self.messages if message.direction == "consume"),
                key=lambda message: (message.semantic_key, message.source_path),
            )
        )
        object.__setattr__(self, "provides", provides)
        object.__setattr__(self, "consumes", consumes)


@dataclass(frozen=True)
class MatchedMessagePair:
    """A provider message and the consumer message claiming the same semantics."""

    semantic_key: str
    provider_side: str
    provider_message: MessageSpec
    consumer_message: MessageSpec

    def to_dict(self) -> dict[str, str]:
        return {
            "semantic_key": self.semantic_key,
            "provider_side": self.provider_side,
            "provider_message": self.provider_message.name,
            "consumer_message": self.consumer_message.name,
        }

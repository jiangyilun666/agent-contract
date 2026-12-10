from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from agent_contract.model import (
    AgentContract,
    MessageSpec,
    ParameterSpec,
    TimingAssumption,
    canonical_digest,
)


def make_message(
    semantic_key: str = "order.create",
    *,
    name: str | None = None,
    direction: str = "provide",
    idempotent: bool = True,
    side_effects: str = "write",
    scopes: tuple[str, ...] = ("order",),
    failure_semantics: str = "retryable",
    timing: TimingAssumption | None = None,
    preconditions: tuple[str, ...] = (),
    postconditions: tuple[str, ...] = (),
    parameters: tuple[ParameterSpec, ...] = (),
    source_path: str = "/messages/0",
) -> MessageSpec:
    return MessageSpec(
        name=name or semantic_key.replace(".", "_"),
        semantic_key=semantic_key,
        direction=direction,
        idempotent=idempotent,
        side_effects=side_effects,
        side_effect_scopes=scopes,
        failure_semantics=failure_semantics,
        timing=timing or TimingAssumption(),
        preconditions=preconditions,
        postconditions=postconditions,
        parameters=parameters,
        source_path=source_path,
    )


def make_contract(
    messages: list[MessageSpec] | tuple[MessageSpec, ...],
    *,
    name: str = "provider",
    version: str = "1.0.0",
    description: str = "test contract",
    source_ref: str = "provider.json",
) -> AgentContract:
    document = {
        "name": name,
        "version": version,
        "description": description,
        "messages": [message.to_dict() for message in messages],
    }
    return AgentContract(
        name=name,
        version=version,
        description=description,
        messages=tuple(messages),
        source_ref=source_ref,
        digest=canonical_digest(document),
    )


def write_json(tmp_path: Path, name: str, document: Any) -> str:
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document), encoding="utf-8")
    return str(path)


def valid_document() -> dict[str, Any]:
    return {
        "schema_version": "0.1",
        "name": "order-service",
        "version": "1.0.0",
        "description": "provider",
        "messages": [
            {
                "name": "CreateOrder",
                "semantic_key": "order.create",
                "direction": "provide",
                "idempotent": True,
                "side_effects": "write",
                "side_effect_scopes": ["order"],
                "failure_semantics": "retryable",
                "timing": {
                    "expected_max_seconds": 5,
                    "min_response_seconds": 1,
                },
                "preconditions": ["authenticated"],
                "postconditions": ["order.count == 1"],
            }
        ],
    }


def minimal_document() -> dict[str, Any]:
    return {
        "schema_version": "0.1",
        "name": "minimal",
        "version": "0.0.1",
        "messages": [
            {
                "name": "Ping",
                "semantic_key": "ping",
                "direction": "provide",
                "idempotent": True,
                "side_effects": "none",
                "failure_semantics": "terminal",
            }
        ],
    }

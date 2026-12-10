"""The compatibility rule engine.

Rules run in a fixed order (see :data:`RULES`).  Compatibility rules are
errors; formal-coverage gaps are warnings.  By default, unmatched semantic
keys are errors (strict fail-closed handshake), and an empty intersection is
always an error.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .formal import find_formal_analysis
from .matching import MatchResult
from .model import (
    SEVERITY_ERROR,
    SEVERITY_WARNING,
    WRITE_SIDE_EFFECTS,
    AgentContract,
    MatchedMessagePair,
    MessageSpec,
    ParameterSpec,
)
from .scopes import scope_overlaps


@dataclass(frozen=True)
class RuleSpec:
    """Machine- and human-readable documentation for one rule."""

    rule_id: str
    title: str
    severity: str
    summary: str
    rationale: str
    detection: str
    example: str

    def to_dict(self) -> dict[str, str]:
        return {
            "id": self.rule_id,
            "title": self.title,
            "severity": self.severity,
            "summary": self.summary,
            "rationale": self.rationale,
            "detection": self.detection,
            "example": self.example,
        }


@dataclass(frozen=True)
class Location:
    """A JSON Pointer into one side of a check."""

    contract: str
    pointer: str

    def to_dict(self) -> dict[str, str]:
        return {"contract": self.contract, "pointer": self.pointer}


@dataclass(frozen=True)
class Finding:
    """One rule or warning result, ready for JSON or terminal rendering."""

    rule: str
    severity: str
    semantic_key: str | None
    message: str
    locations: tuple[Location, ...]
    details: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule": self.rule,
            "severity": self.severity,
            "semantic_key": self.semantic_key,
            "message": self.message,
            "locations": [location.to_dict() for location in self.locations],
            "details": self.details,
        }


def _pointer(message: MessageSpec, field: str) -> str:
    return f"{message.source_path}/{field}"


def overlapping_scope_pairs(
    provider_scopes: tuple[str, ...], consumer_scopes: tuple[str, ...]
) -> list[tuple[str, str]]:
    """All overlapping provider/consumer scope pairs, in declaration order."""

    return [
        (provider_scope, consumer_scope)
        for provider_scope in provider_scopes
        for consumer_scope in consumer_scopes
        if scope_overlaps(provider_scope, consumer_scope)
    ]


_TYPE_ALIASES = {
    "int": "integer",
    "float": "number",
    "str": "string",
    "bool": "boolean",
    "dict": "object",
    "list": "array",
    "none": "null",
}


def _type_tokens(parameter_type: str) -> tuple[str, ...]:
    tokens = []
    for raw in parameter_type.split("|"):
        token = raw.strip().lower()
        token = _TYPE_ALIASES.get(token, token)
        if token:
            tokens.append(token)
    return tuple(tokens)


def _scalar_equal(left: Any, right: Any) -> bool:
    if isinstance(left, bool) != isinstance(right, bool):
        return False
    return bool(left == right)


def _enum_subset(provider: ParameterSpec, consumer: ParameterSpec) -> bool:
    if not provider.enum:
        return True
    if not consumer.enum:
        return False
    return all(
        any(_scalar_equal(candidate, allowed) for allowed in provider.enum)
        for candidate in consumer.enum
    )


def _assignable_type(provider_type: str, consumer_type: str) -> bool:
    if provider_type == consumer_type:
        return True
    # A number parameter accepts integer input, but not vice versa.
    return provider_type == "number" and consumer_type == "integer"


def _types_compatible(provider: ParameterSpec, consumer: ParameterSpec) -> bool:
    provider_tokens = tuple(token for token in _type_tokens(provider.type) if token != "null")
    consumer_tokens = tuple(token for token in _type_tokens(consumer.type) if token != "null")
    if not provider_tokens or not consumer_tokens:
        return False
    if "any" in provider_tokens:
        return True
    if "any" in consumer_tokens:
        return False
    return all(
        any(_assignable_type(provider_type, consumer_type) for provider_type in provider_tokens)
        for consumer_type in consumer_tokens
    )


def _parameter_payload(parameter: ParameterSpec | None) -> dict[str, Any] | None:
    return parameter.to_dict() if parameter is not None else None


def _parameter_contract_mismatch(pair: MatchedMessagePair) -> Finding | None:
    provider_message = pair.provider_message
    consumer_message = pair.consumer_message
    provider_parameters = {parameter.name: parameter for parameter in provider_message.parameters}
    consumer_parameters = {parameter.name: parameter for parameter in consumer_message.parameters}
    issues: list[dict[str, Any]] = []
    for name in sorted(provider_parameters.keys() | consumer_parameters.keys()):
        provider = provider_parameters.get(name)
        consumer = consumer_parameters.get(name)
        if provider is None:
            issues.append(
                {
                    "parameter": name,
                    "reason": "provider does not declare a parameter the consumer declares",
                    "provider": None,
                    "consumer": _parameter_payload(consumer),
                }
            )
            continue
        if consumer is None:
            issues.append(
                {
                    "parameter": name,
                    "reason": "consumer does not declare a parameter the provider declares",
                    "provider": _parameter_payload(provider),
                    "consumer": None,
                }
            )
            continue
        if provider.required != consumer.required:
            issues.append(
                {
                    "parameter": name,
                    "reason": "required flag differs",
                    "provider": _parameter_payload(provider),
                    "consumer": _parameter_payload(consumer),
                }
            )
        consumer_nullable = consumer.nullable or "null" in _type_tokens(consumer.type)
        provider_nullable = provider.nullable or "null" in _type_tokens(provider.type)
        if consumer_nullable and not provider_nullable:
            issues.append(
                {
                    "parameter": name,
                    "reason": "consumer may send null but provider is not nullable",
                    "provider": _parameter_payload(provider),
                    "consumer": _parameter_payload(consumer),
                }
            )
        if not _types_compatible(provider, consumer):
            issues.append(
                {
                    "parameter": name,
                    "reason": (
                        f"incompatible types: provider={provider.type!r}, "
                        f"consumer={consumer.type!r}"
                    ),
                    "provider": _parameter_payload(provider),
                    "consumer": _parameter_payload(consumer),
                }
            )
        if not _enum_subset(provider, consumer):
            issues.append(
                {
                    "parameter": name,
                    "reason": "consumer enum is not a subset of provider enum",
                    "provider": _parameter_payload(provider),
                    "consumer": _parameter_payload(consumer),
                }
            )

    if not issues:
        return None

    provider_indices = {
        parameter.name: index for index, parameter in enumerate(provider_message.parameters)
    }
    consumer_indices = {
        parameter.name: index for index, parameter in enumerate(consumer_message.parameters)
    }
    locations: list[Location] = []
    for issue in issues:
        name = issue["parameter"]
        if name in provider_indices:
            locations.append(
                Location(
                    "provider",
                    f"{provider_message.source_path}/parameters/{provider_indices[name]}",
                )
            )
        if name in consumer_indices:
            locations.append(
                Location(
                    "consumer",
                    f"{consumer_message.source_path}/parameters/{consumer_indices[name]}",
                )
            )
    unique_locations = tuple(dict.fromkeys(locations))
    summary = "; ".join(f"{issue['parameter']}: {issue['reason']}" for issue in issues[:3])
    if len(issues) > 3:
        summary += f"; +{len(issues) - 3} more"
    return Finding(
        rule="parameter_contract_mismatch",
        severity=SEVERITY_ERROR,
        semantic_key=pair.semantic_key,
        message=(f"parameter contract mismatch on {pair.semantic_key!r}: {summary}"),
        locations=unique_locations,
        details={"issues": issues},
    )


def _idempotency_conflict(pair: MatchedMessagePair) -> Finding | None:
    provider = pair.provider_message
    consumer = pair.consumer_message
    if provider.idempotent == consumer.idempotent:
        return None
    return Finding(
        rule="idempotency_conflict",
        severity=SEVERITY_ERROR,
        semantic_key=pair.semantic_key,
        message=(
            f"idempotency mismatch on {pair.semantic_key!r}: "
            f"provider.idempotent={provider.idempotent}, "
            f"consumer.idempotent={consumer.idempotent}"
        ),
        locations=(
            Location("provider", _pointer(provider, "idempotent")),
            Location("consumer", _pointer(consumer, "idempotent")),
        ),
        details={
            "provider": provider.idempotent,
            "consumer": consumer.idempotent,
        },
    )


def _side_effect_overlap(pair: MatchedMessagePair) -> Finding | None:
    provider = pair.provider_message
    consumer = pair.consumer_message
    read_write = (
        provider.side_effects == "read" and consumer.side_effects in WRITE_SIDE_EFFECTS
    ) or (consumer.side_effects == "read" and provider.side_effects in WRITE_SIDE_EFFECTS)
    if not read_write:
        return None

    overlap_pairs = overlapping_scope_pairs(
        provider.side_effect_scopes, consumer.side_effect_scopes
    )
    if not overlap_pairs:
        return None

    return Finding(
        rule="side_effect_overlap",
        severity=SEVERITY_ERROR,
        semantic_key=pair.semantic_key,
        message=(
            f"side_effect scope overlap on {pair.semantic_key!r}: "
            f"provider {provider.side_effects} {list(provider.side_effect_scopes)} "
            f"vs consumer {consumer.side_effects} "
            f"{list(consumer.side_effect_scopes)}"
        ),
        locations=(
            Location("provider", _pointer(provider, "side_effect_scopes")),
            Location("consumer", _pointer(consumer, "side_effect_scopes")),
        ),
        details={
            "provider_side_effects": provider.side_effects,
            "consumer_side_effects": consumer.side_effects,
            "provider_scopes": list(provider.side_effect_scopes),
            "consumer_scopes": list(consumer.side_effect_scopes),
            "overlapping_scopes": [
                {"provider": provider_scope, "consumer": consumer_scope}
                for provider_scope, consumer_scope in overlap_pairs
            ],
        },
    )


def _failure_semantics_mismatch(pair: MatchedMessagePair) -> Finding | None:
    provider = pair.provider_message
    consumer = pair.consumer_message
    if {provider.failure_semantics, consumer.failure_semantics} != {
        "retryable",
        "terminal",
    }:
        return None
    return Finding(
        rule="failure_semantics_mismatch",
        severity=SEVERITY_ERROR,
        semantic_key=pair.semantic_key,
        message=(
            f"failure_semantics mismatch on {pair.semantic_key!r}: "
            f"provider={provider.failure_semantics}, "
            f"consumer={consumer.failure_semantics}"
        ),
        locations=(
            Location("provider", _pointer(provider, "failure_semantics")),
            Location("consumer", _pointer(consumer, "failure_semantics")),
        ),
        details={
            "provider": provider.failure_semantics,
            "consumer": consumer.failure_semantics,
        },
    )


def _timeout_assumption_conflict(pair: MatchedMessagePair) -> Finding | None:
    provider = pair.provider_message
    consumer = pair.consumer_message
    consumer_max = consumer.timing.expected_max_seconds
    provider_min = provider.timing.min_response_seconds
    if consumer_max is None or provider_min is None:
        return None
    if consumer_max >= provider_min:
        return None
    return Finding(
        rule="timeout_assumption_conflict",
        severity=SEVERITY_ERROR,
        semantic_key=pair.semantic_key,
        message=(
            f"timeout assumption conflict on {pair.semantic_key!r}: "
            f"consumer accepts at most {consumer_max}s but provider needs "
            f"at least {provider_min}s"
        ),
        locations=(
            Location("provider", _pointer(provider, "timing/min_response_seconds")),
            Location("consumer", _pointer(consumer, "timing/expected_max_seconds")),
        ),
        details={
            "provider_min_response_seconds": provider_min,
            "consumer_expected_max_seconds": consumer_max,
        },
    )


_CHECKERS: dict[str, Callable[[MatchedMessagePair], Finding | None]] = {
    "idempotency_conflict": _idempotency_conflict,
    "parameter_contract_mismatch": _parameter_contract_mismatch,
    "side_effect_overlap": _side_effect_overlap,
    "failure_semantics_mismatch": _failure_semantics_mismatch,
    "timeout_assumption_conflict": _timeout_assumption_conflict,
}

RULES: tuple[RuleSpec, ...] = (
    RuleSpec(
        rule_id="idempotency_conflict",
        title="Idempotency contract mismatch",
        severity=SEVERITY_ERROR,
        summary=(
            "Provider and consumer disagree about whether the same semantic "
            "operation is safe to repeat."
        ),
        rationale=(
            "Retries and failover are only safe when both sides agree on "
            "idempotency; otherwise a retry can duplicate a real-world effect."
        ),
        detection=(
            "For every matched semantic_key, compare provider.idempotent with "
            "consumer.idempotent. Any difference is an error."
        ),
        example=("provider idempotent=true vs consumer idempotent=false -> idempotency_conflict"),
    ),
    RuleSpec(
        rule_id="parameter_contract_mismatch",
        title="Parameter contract mismatch",
        severity=SEVERITY_ERROR,
        summary=(
            "Provider and consumer disagree about parameter presence, required "
            "status, nullability, type or enum values."
        ),
        rationale=(
            "A handshake that routes calls with the wrong argument shape fails "
            "at runtime; static parameter compatibility catches it before "
            "connection."
        ),
        detection=(
            "Compare ParameterSpec entries by name. Report required/nullability "
            "differences, missing parameters, incompatible types (integer vs "
            "string, unsafe number-to-integer, non-subset enums)."
        ),
        example=(
            "provider order_id: integer vs consumer order_id: string -> parameter_contract_mismatch"
        ),
    ),
    RuleSpec(
        rule_id="side_effect_overlap",
        title="Read/write resource overlap",
        severity=SEVERITY_ERROR,
        summary=(
            "One side only reads a resource while the other side writes or "
            "appends to an overlapping resource scope."
        ),
        rationale=(
            "Reading a resource that another participant mutates creates stale "
            "reads and race conditions that the reader did not agree to."
        ),
        detection=(
            "If one side declares side_effects='read' and the other side declares "
            "'write' or 'append', compare side_effect_scopes. Equal scopes, or "
            "dotted prefixes such as order and order.item, overlap."
        ),
        example=(
            "read scope 'order' vs write scope 'order.item' -> overlap; "
            "'order' vs 'orders' -> no overlap"
        ),
    ),
    RuleSpec(
        rule_id="failure_semantics_mismatch",
        title="Retry versus terminal failure semantics",
        severity=SEVERITY_ERROR,
        summary=(
            "One side allows retries while the other side treats the same failure as terminal."
        ),
        rationale=(
            "Retrying a failure that the provider considers terminal can repeat "
            "non-idempotent work or hide a permanent fault."
        ),
        detection=(
            "For matched messages, report an error when failure_semantics is "
            "retryable on one side and terminal on the other."
        ),
        example=(
            "provider failure_semantics=retryable vs consumer "
            "failure_semantics=terminal -> mismatch"
        ),
    ),
    RuleSpec(
        rule_id="timeout_assumption_conflict",
        title="Timeout budget below provider minimum",
        severity=SEVERITY_ERROR,
        summary=(
            "The consumer's patience is shorter than the provider's declared minimum response time."
        ),
        rationale=(
            "The consumer will abandon the call before the provider can answer, "
            "producing false failures, retries and duplicated load."
        ),
        detection=(
            "When both values are present: consumer.timing.expected_max_seconds "
            "< provider.timing.min_response_seconds is an error."
        ),
        example=(
            "consumer expected_max_seconds=1 vs provider min_response_seconds=2 "
            "-> timeout_assumption_conflict"
        ),
    ),
    RuleSpec(
        rule_id="no_matched_messages",
        title="No compatible semantic keys",
        severity=SEVERITY_ERROR,
        summary=(
            "The two contracts have no semantic_key in common, so the handshake "
            "cannot route a single operation."
        ),
        rationale=(
            "A handshake that matches zero methods is not a compatible "
            "connection; it is two unrelated contracts."
        ),
        detection=(
            "After matching provider provide messages with consumer consume "
            "messages, report an error when the matched set is empty."
        ),
        example=(
            "provider provides order.create, consumer consumes payment.charge "
            "-> no_matched_messages"
        ),
    ),
    RuleSpec(
        rule_id="unverified_condition",
        title="Condition not formally verified",
        severity=SEVERITY_WARNING,
        summary=(
            "A provider/consumer condition pair uses a construct outside the "
            "DNF/domain solver, so no contradiction proof is possible."
        ),
        rationale=(
            "Silently treating an unsupported condition as compatible gives a "
            "false green result. The checker reports the coverage gap."
        ),
        detection=(
            "If either side of a condition pair contains unsupported arithmetic, "
            "chained comparisons, present() calls or other constructs outside "
            "the solver, report it in unverified_conditions. It is an error by "
            "default (CI gate) and a warning when --no-fail-on-unverified is set."
        ),
        example=(
            "provider (price * quantity) <= budget vs consumer "
            "(price * quantity) > 999999 -> unverified_condition"
        ),
    ),
    RuleSpec(
        rule_id="logical_contradiction",
        title="Unsatisfiable precondition/postcondition pair",
        severity=SEVERITY_ERROR,
        summary=(
            "The provider and consumer conditions cannot both be true under the "
            "same variable bindings."
        ),
        rationale=(
            "A handshake that requires status == 'A' while the other side "
            "guarantees status == 'B' can never succeed. String comparison misses "
            "this; the formal checker proves it from the expression ASTs."
        ),
        detection=(
            "Safe expressions are converted to DNF. Provider preconditions are "
            "compared with consumer preconditions, provider preconditions with "
            "consumer postconditions, and the two postcondition sets. A pair is "
            "reported only when its conjunction is provably unsatisfiable."
        ),
        example=(
            "provider precondition status == 'A' vs consumer postcondition "
            "status == 'B' -> logical_contradiction"
        ),
    ),
)

RULES_BY_ID: dict[str, RuleSpec] = {rule.rule_id: rule for rule in RULES}


def explain_rule(rule_id: str) -> RuleSpec | None:
    """Return the documentation for ``rule_id`` or ``None`` when unknown."""

    return RULES_BY_ID.get(rule_id)


def _unmatched_finding(
    message: MessageSpec,
    side: str,
    contract_name: str,
    *,
    severity: str,
) -> Finding:
    return Finding(
        rule="unmatched_message",
        severity=severity,
        semantic_key=message.semantic_key,
        message=(
            f"{side} message {message.name!r} ({message.semantic_key!r}) has "
            f"no {('consumer' if side == 'provider' else 'provider')} counterpart"
        ),
        locations=(Location(side, message.source_path),),
        details={
            "side": side,
            "contract": contract_name,
            "message": message.name,
            "direction": message.direction,
        },
    )


def evaluate_rules(
    provider: AgentContract,
    consumer: AgentContract,
    match: MatchResult,
    *,
    strict_unmatched: bool = True,
    fail_on_unverified: bool = True,
) -> tuple[Finding, ...]:
    """Run all rules, then structural and coverage findings.

    ``strict_unmatched`` defaults to ``True``: any declared message without a
    counterpart is an error.  A matched set of zero is always an error.
    ``fail_on_unverified`` defaults to ``True``: a formal-coverage gap is an
    error for CI gating; pass ``False`` to keep it as a warning.
    """

    findings: list[Finding] = []
    analysis = find_formal_analysis(provider, consumer, match)
    for spec in RULES:
        if spec.rule_id == "logical_contradiction":
            for contradiction in analysis.contradictions:
                findings.append(
                    Finding(
                        rule="logical_contradiction",
                        severity=SEVERITY_ERROR,
                        semantic_key=contradiction.semantic_key,
                        message=(
                            f"logical contradiction on {contradiction.semantic_key!r}: "
                            f"provider {contradiction.provider_phase} "
                            f"{contradiction.provider_expression!r} conflicts with "
                            f"consumer {contradiction.consumer_phase} "
                            f"{contradiction.consumer_expression!r}"
                        ),
                        locations=(
                            Location("provider", contradiction.provider_pointer),
                            Location("consumer", contradiction.consumer_pointer),
                        ),
                        details=contradiction.to_dict(),
                    )
                )
            continue
        if spec.rule_id == "no_matched_messages":
            if not match.pairs:
                findings.append(
                    Finding(
                        rule="no_matched_messages",
                        severity=SEVERITY_ERROR,
                        semantic_key=None,
                        message=(
                            "provider and consumer have no semantic_key in "
                            "common; the handshake cannot route any operation"
                        ),
                        locations=(),
                        details={
                            "provider": provider.name,
                            "consumer": consumer.name,
                            "matched_count": 0,
                        },
                    )
                )
            continue
        if spec.rule_id == "unverified_condition":
            for unverified in analysis.unverified:
                findings.append(
                    Finding(
                        rule="unverified_condition",
                        severity=(SEVERITY_ERROR if fail_on_unverified else SEVERITY_WARNING),
                        semantic_key=unverified.semantic_key,
                        message=(
                            f"condition not formally verified "
                            f"({unverified.side} {unverified.phase}): "
                            f"{unverified.expression!r} ({unverified.reason})"
                        ),
                        locations=(Location(unverified.side, unverified.pointer),),
                        details=unverified.to_dict(),
                    )
                )
            continue
        checker = _CHECKERS[spec.rule_id]
        for pair in match.pairs:
            finding = checker(pair)
            if finding is not None:
                findings.append(finding)

    unmatched_severity = SEVERITY_ERROR if strict_unmatched else SEVERITY_WARNING
    for message in match.unmatched_provider:
        findings.append(
            _unmatched_finding(
                message,
                "provider",
                provider.name,
                severity=unmatched_severity,
            )
        )
    for message in match.unmatched_consumer:
        findings.append(
            _unmatched_finding(
                message,
                "consumer",
                consumer.name,
                severity=unmatched_severity,
            )
        )

    return tuple(findings)

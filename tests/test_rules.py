from __future__ import annotations

import pytest

from agent_contract.matching import match_contracts
from agent_contract.model import ParameterSpec, TimingAssumption
from agent_contract.rules import (
    RULES,
    evaluate_rules,
    explain_rule,
    overlapping_scope_pairs,
    scope_overlaps,
)
from conftest import make_contract, make_message


def run(
    provider_kwargs: dict | None = None,
    consumer_kwargs: dict | None = None,
) -> tuple:
    provider_kwargs = dict(provider_kwargs or {})
    consumer_kwargs = dict(consumer_kwargs or {})
    semantic_key = provider_kwargs.setdefault("semantic_key", "order.create")
    consumer_kwargs.setdefault("semantic_key", semantic_key)
    consumer_kwargs["direction"] = "consume"

    provider = make_contract([make_message(**provider_kwargs)], name="provider")
    consumer = make_contract(
        [make_message(**consumer_kwargs)],
        name="consumer",
        source_ref="consumer.json",
    )
    match = match_contracts(provider, consumer)
    return evaluate_rules(provider, consumer, match)


@pytest.mark.parametrize(
    ("left", "right", "expected"),
    [
        ("order", "order", True),
        ("order", "order.item", True),
        ("order.item", "order", True),
        ("order", "orders", False),
        ("orders", "order", False),
        ("order.item", "order.other", False),
        ("a.b.c", "a.b", True),
        ("", "order", False),
        ("order", "", False),
        ("order.", "order", False),
        ("order", "order.", False),
        ("order\n", "order", False),
    ],
)
def test_scope_overlap_boundaries(left: str, right: str, expected: bool) -> None:
    assert scope_overlaps(left, right) is expected
    assert scope_overlaps(right, left) is expected


def test_overlapping_scope_pairs_reports_each_pair() -> None:
    pairs = overlapping_scope_pairs(
        ("order", "order.item", "other"),
        ("order.item", "orders"),
    )
    assert pairs == [("order", "order.item"), ("order.item", "order.item")]


def test_rule_registry_order_and_explanations() -> None:
    assert [rule.rule_id for rule in RULES] == [
        "idempotency_conflict",
        "parameter_contract_mismatch",
        "side_effect_overlap",
        "failure_semantics_mismatch",
        "timeout_assumption_conflict",
        "no_matched_messages",
        "unverified_condition",
        "logical_contradiction",
    ]
    for rule in RULES:
        explained = explain_rule(rule.rule_id)
        assert explained is rule
        assert explained.to_dict()["id"] == rule.rule_id
        assert explained.severity in ("error", "warning")

    assert explain_rule("does_not_exist") is None


def test_idempotency_conflict_positive_and_negative() -> None:
    findings = run(
        {"idempotent": True},
        {"idempotent": False},
    )
    assert len(findings) == 1
    finding = findings[0]
    assert finding.rule == "idempotency_conflict"
    assert finding.severity == "error"
    assert finding.semantic_key == "order.create"
    assert finding.details == {"provider": True, "consumer": False}
    assert [location.to_dict() for location in finding.locations] == [
        {"contract": "provider", "pointer": "/messages/0/idempotent"},
        {"contract": "consumer", "pointer": "/messages/0/idempotent"},
    ]

    assert run({"idempotent": True}, {"idempotent": True}) == ()


def test_side_effect_overlap_detects_read_write_in_both_directions() -> None:
    read_then_write = run(
        {"side_effects": "read", "scopes": ("order",)},
        {"side_effects": "write", "scopes": ("order.item",)},
    )
    assert [finding.rule for finding in read_then_write] == ["side_effect_overlap"]
    details = read_then_write[0].details
    assert details["provider_side_effects"] == "read"
    assert details["consumer_side_effects"] == "write"
    assert details["overlapping_scopes"] == [{"provider": "order", "consumer": "order.item"}]

    write_then_read = run(
        {"side_effects": "append", "scopes": ("order.item",)},
        {"side_effects": "read", "scopes": ("order",)},
    )
    assert [finding.rule for finding in write_then_read] == ["side_effect_overlap"]


def test_side_effect_overlap_ignores_non_overlapping_prefixes() -> None:
    assert (
        run(
            {"side_effects": "read", "scopes": ("order",)},
            {"side_effects": "write", "scopes": ("orders",)},
        )
        == ()
    )
    assert (
        run(
            {"side_effects": "read", "scopes": ()},
            {"side_effects": "write", "scopes": ("order",)},
        )
        == ()
    )
    assert (
        run(
            {"side_effects": "write", "scopes": ("order",)},
            {"side_effects": "append", "scopes": ("order",)},
        )
        == ()
    )
    assert (
        run(
            {"side_effects": "read", "scopes": ("order",)},
            {"side_effects": "read", "scopes": ("order",)},
        )
        == ()
    )


def test_failure_semantics_mismatch_positive_and_negative() -> None:
    findings = run(
        {"failure_semantics": "retryable"},
        {"failure_semantics": "terminal"},
    )
    assert [finding.rule for finding in findings] == ["failure_semantics_mismatch"]
    assert findings[0].details == {"provider": "retryable", "consumer": "terminal"}

    assert (
        run(
            {"failure_semantics": "terminal"},
            {"failure_semantics": "retryable"},
        )[0].rule
        == "failure_semantics_mismatch"
    )
    assert (
        run(
            {"failure_semantics": "partial"},
            {"failure_semantics": "retryable"},
        )
        == ()
    )
    assert (
        run(
            {"failure_semantics": "terminal"},
            {"failure_semantics": "terminal"},
        )
        == ()
    )


def test_timeout_conflict_boundaries() -> None:
    findings = run(
        {"timing": TimingAssumption(expected_max_seconds=10, min_response_seconds=5)},
        {"timing": TimingAssumption(expected_max_seconds=1)},
    )
    assert [finding.rule for finding in findings] == ["timeout_assumption_conflict"]
    assert findings[0].details == {
        "provider_min_response_seconds": 5,
        "consumer_expected_max_seconds": 1,
    }
    assert findings[0].locations[0].pointer == "/messages/0/timing/min_response_seconds"
    assert findings[0].locations[1].pointer == "/messages/0/timing/expected_max_seconds"

    assert (
        run(
            {"timing": TimingAssumption(min_response_seconds=5)},
            {"timing": TimingAssumption(expected_max_seconds=5)},
        )
        == ()
    )
    assert (
        run(
            {"timing": TimingAssumption(min_response_seconds=5)},
            {"timing": TimingAssumption(expected_max_seconds=6)},
        )
        == ()
    )
    assert (
        run(
            {"timing": TimingAssumption()},
            {"timing": TimingAssumption(expected_max_seconds=1)},
        )
        == ()
    )


def test_rules_run_in_declared_order_for_one_pair() -> None:
    findings = run(
        {
            "idempotent": True,
            "side_effects": "read",
            "scopes": ("order",),
            "failure_semantics": "retryable",
            "timing": TimingAssumption(min_response_seconds=5),
        },
        {
            "idempotent": False,
            "side_effects": "write",
            "scopes": ("order.item",),
            "failure_semantics": "terminal",
            "timing": TimingAssumption(expected_max_seconds=1),
        },
    )
    assert [finding.rule for finding in findings] == [
        "idempotency_conflict",
        "side_effect_overlap",
        "failure_semantics_mismatch",
        "timeout_assumption_conflict",
    ]


def test_unmatched_messages_become_warnings_after_errors() -> None:
    provider = make_contract(
        [
            make_message("order.create", idempotent=True),
            make_message("order.missing", idempotent=True, source_path="/messages/1"),
        ],
        name="provider",
    )
    consumer = make_contract(
        [
            make_message("order.create", direction="consume", idempotent=False),
            make_message(
                "order.unmatched",
                direction="consume",
                idempotent=True,
                source_path="/messages/1",
            ),
        ],
        name="consumer",
        source_ref="consumer.json",
    )
    match = match_contracts(provider, consumer)
    strict_findings = evaluate_rules(provider, consumer, match)
    assert [finding.rule for finding in strict_findings] == [
        "idempotency_conflict",
        "unmatched_message",
        "unmatched_message",
    ]
    assert all(finding.severity == "error" for finding in strict_findings[1:])

    findings = evaluate_rules(provider, consumer, match, strict_unmatched=False)
    assert [finding.rule for finding in findings] == [
        "idempotency_conflict",
        "unmatched_message",
        "unmatched_message",
    ]
    provider_warning = findings[1]
    assert provider_warning.severity == "warning"
    assert provider_warning.semantic_key == "order.missing"
    assert provider_warning.details["side"] == "provider"
    assert provider_warning.locations[0].pointer == "/messages/1"

    consumer_warning = findings[2]
    assert consumer_warning.details["side"] == "consumer"
    assert consumer_warning.semantic_key == "order.unmatched"
    assert "no provider counterpart" in consumer_warning.message


def test_finding_serialization_contains_locations_and_details() -> None:
    finding = run(
        {"idempotent": True},
        {"idempotent": False},
    )[0]
    payload = finding.to_dict()
    assert payload["rule"] == "idempotency_conflict"
    assert payload["severity"] == "error"
    assert payload["semantic_key"] == "order.create"
    assert isinstance(payload["locations"], list)
    assert payload["locations"][0] == {
        "contract": "provider",
        "pointer": "/messages/0/idempotent",
    }
    assert payload["details"] == {"provider": True, "consumer": False}


def test_evaluate_rules_returns_empty_tuple_when_compatible() -> None:
    findings = run(
        {"idempotent": True, "side_effects": "write"},
        {"idempotent": True, "side_effects": "write"},
    )
    assert findings == ()


def test_parameter_type_contract_mismatch() -> None:
    findings = run(
        {"parameters": (ParameterSpec(name="order_id", type="integer", required=True),)},
        {"parameters": (ParameterSpec(name="order_id", type="string", required=True),)},
    )
    assert [finding.rule for finding in findings] == ["parameter_contract_mismatch"]
    finding = findings[0]
    assert finding.severity == "error"
    assert finding.details["issues"][0]["parameter"] == "order_id"
    assert "incompatible types" in finding.details["issues"][0]["reason"]
    assert finding.locations[0].contract == "provider"
    assert finding.locations[1].contract == "consumer"


def test_parameter_required_flag_mismatch() -> None:
    findings = run(
        {"parameters": (ParameterSpec(name="order_id", type="string", required=True),)},
        {"parameters": (ParameterSpec(name="order_id", type="string", required=False),)},
    )
    assert [finding.rule for finding in findings] == ["parameter_contract_mismatch"]
    assert "required flag differs" in findings[0].details["issues"][0]["reason"]


def test_parameter_missing_on_either_side() -> None:
    findings = run(
        {"parameters": (ParameterSpec(name="a", type="string"),)},
        {"parameters": (ParameterSpec(name="b", type="string"),)},
    )
    assert [finding.rule for finding in findings] == ["parameter_contract_mismatch"]
    reasons = {issue["reason"] for issue in findings[0].details["issues"]}
    assert len(reasons) == 2


def test_parameter_enum_subset_compatibility() -> None:
    safe = run(
        {
            "parameters": (
                ParameterSpec(
                    name="mode",
                    type="string",
                    enum=("fast", "safe"),
                ),
            )
        },
        {
            "parameters": (
                ParameterSpec(
                    name="mode",
                    type="string",
                    enum=("safe",),
                ),
            )
        },
    )
    assert safe == ()

    unsafe = run(
        {
            "parameters": (
                ParameterSpec(
                    name="mode",
                    type="string",
                    enum=("fast", "safe"),
                ),
            )
        },
        {
            "parameters": (
                ParameterSpec(
                    name="mode",
                    type="string",
                    enum=("turbo",),
                ),
            )
        },
    )
    assert [finding.rule for finding in unsafe] == ["parameter_contract_mismatch"]
    assert "enum is not a subset" in unsafe[0].details["issues"][0]["reason"]


def test_parameter_nullability_and_numeric_covariance() -> None:
    nullable = run(
        {"parameters": (ParameterSpec(name="x", type="string"),)},
        {"parameters": (ParameterSpec(name="x", type="string", nullable=True),)},
    )
    assert "consumer may send null" in nullable[0].details["issues"][0]["reason"]

    safe = run(
        {"parameters": (ParameterSpec(name="x", type="number"),)},
        {"parameters": (ParameterSpec(name="x", type="integer"),)},
    )
    assert safe == ()

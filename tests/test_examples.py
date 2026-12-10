from __future__ import annotations

from pathlib import Path

from agent_contract.loader import load_contract
from agent_contract.matching import match_contracts
from agent_contract.rules import evaluate_rules

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def test_compatible_example_is_clean() -> None:
    provider = load_contract(EXAMPLES / "compatible" / "provider.json")
    consumer = load_contract(EXAMPLES / "compatible" / "consumer.json")
    assert provider.contract is not None
    assert consumer.contract is not None
    match = match_contracts(provider.contract, consumer.contract)
    findings = evaluate_rules(provider.contract, consumer.contract, match)
    assert match.unmatched_provider == ()
    assert match.unmatched_consumer == ()
    assert findings == ()


def test_conflict_example_triggers_every_rule_once() -> None:
    provider = load_contract(EXAMPLES / "conflict" / "provider.json")
    consumer = load_contract(EXAMPLES / "conflict" / "consumer.json")
    assert provider.contract is not None
    assert consumer.contract is not None
    match = match_contracts(provider.contract, consumer.contract)
    findings = evaluate_rules(provider.contract, consumer.contract, match)
    assert [finding.rule for finding in findings] == [
        "idempotency_conflict",
        "side_effect_overlap",
        "failure_semantics_mismatch",
        "timeout_assumption_conflict",
    ]
    assert all(finding.severity == "error" for finding in findings)


def test_type_error_example_is_schema_invalid() -> None:
    provider = load_contract(EXAMPLES / "type_error" / "provider.json")
    consumer = load_contract(EXAMPLES / "type_error" / "consumer.json")
    assert provider.valid is True
    assert consumer.valid is False
    assert consumer.contract is None
    assert consumer.issues[0].pointer == "/messages/0/idempotent"
    assert consumer.issues[0].code == "type"


def test_logical_conflict_example_is_detected() -> None:
    provider = load_contract(EXAMPLES / "logical_conflict" / "provider.json")
    consumer = load_contract(EXAMPLES / "logical_conflict" / "consumer.json")
    assert provider.contract is not None
    assert consumer.contract is not None
    match = match_contracts(provider.contract, consumer.contract)
    findings = evaluate_rules(provider.contract, consumer.contract, match)
    assert [finding.rule for finding in findings] == ["logical_contradiction"]
    assert findings[0].semantic_key == "order.create"
    assert findings[0].details["provider_phase"] == "preconditions"
    assert findings[0].details["consumer_phase"] == "postconditions"


def test_all_example_json_files_exist() -> None:
    expected = {
        "conflict/provider.json",
        "conflict/consumer.json",
        "compatible/provider.json",
        "compatible/consumer.json",
        "logical_conflict/provider.json",
        "logical_conflict/consumer.json",
        "mcp/weather-server.json",
        "type_error/provider.json",
        "type_error/consumer.json",
        "unverified/provider.json",
        "unverified/consumer.json",
    }
    found = {path.relative_to(EXAMPLES).as_posix() for path in EXAMPLES.rglob("*.json")}
    assert found == expected


def test_unverified_example_reports_coverage_gap() -> None:
    provider = load_contract(EXAMPLES / "unverified" / "provider.json")
    consumer = load_contract(EXAMPLES / "unverified" / "consumer.json")
    assert provider.contract is not None
    assert consumer.contract is not None
    match = match_contracts(provider.contract, consumer.contract)
    findings = evaluate_rules(provider.contract, consumer.contract, match)
    assert [finding.rule for finding in findings] == [
        "unverified_condition",
        "unverified_condition",
    ]
    assert all(finding.severity == "error" for finding in findings)

    warnings = evaluate_rules(provider.contract, consumer.contract, match, fail_on_unverified=False)
    assert all(finding.severity == "warning" for finding in warnings)

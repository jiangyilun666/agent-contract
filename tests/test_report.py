from __future__ import annotations

from pathlib import Path

from agent_contract.loader import LoadError, load_contract
from agent_contract.matching import match_contracts
from agent_contract.report import (
    build_check_error_report,
    build_check_report,
    build_explain_report,
    build_validate_error_report,
    build_validate_report,
    format_check,
    format_explain,
    format_validate,
    load_problem,
    schema_problem,
)
from agent_contract.rules import evaluate_rules
from agent_contract.schema import SchemaIssue
from conftest import make_contract, make_message

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def compatible_check_report() -> dict:
    provider = load_contract(EXAMPLES / "compatible" / "provider.json").contract
    consumer = load_contract(EXAMPLES / "compatible" / "consumer.json").contract
    assert provider is not None
    assert consumer is not None
    match = match_contracts(provider, consumer)
    findings = evaluate_rules(provider, consumer, match)
    return build_check_report(
        match,
        findings,
        "provider.json",
        "consumer.json",
    )


def test_validate_report_for_valid_contract() -> None:
    loaded = load_contract(EXAMPLES / "compatible" / "provider.json")
    report = build_validate_report(loaded)

    assert report["tool"] == "agent-contract"
    assert report["command"] == "validate"
    assert report["schema_version"] == "0.1"
    assert report["status"] == "valid"
    assert report["valid"] is True
    assert report["exit_code"] == 0
    assert report["errors"] == []
    assert report["warnings"] == []
    assert report["contract"]["name"] == "order-service"
    assert report["contract"]["message_count"] == 2
    assert report["contract"]["provides"] == ["order.create", "order.get"]


def test_validate_report_for_schema_invalid_contract() -> None:
    loaded = load_contract(EXAMPLES / "type_error" / "consumer.json")
    report = build_validate_report(loaded)

    assert report["status"] == "invalid"
    assert report["valid"] is False
    assert report["exit_code"] == 2
    assert report["contract"] is None
    assert len(report["errors"]) == 1
    problem = report["errors"][0]
    assert problem["rule"] == "schema"
    assert problem["severity"] == "error"
    assert problem["semantic_key"] is None
    assert problem["locations"] == [{"contract": "", "pointer": "/messages/0/idempotent"}]
    assert problem["details"] == {"code": "type"}


def test_validate_report_for_unreadable_file() -> None:
    error = LoadError(
        "cannot read contract file 'missing.json'",
        code="io",
        source_ref="missing.json",
    )
    report = build_validate_error_report("missing.json", error)
    assert report["status"] == "error"
    assert report["valid"] is False
    assert report["exit_code"] == 2
    assert report["errors"][0]["rule"] == "load"
    assert report["errors"][0]["details"] == {"code": "io"}


def test_check_report_for_compatible_contracts() -> None:
    report = compatible_check_report()

    assert report["command"] == "check"
    assert report["status"] == "compatible"
    assert report["compatible"] is True
    assert report["exit_code"] == 0
    assert report["errors"] == []
    assert report["warnings"] == []
    assert report["unverified_conditions"] == []
    assert report["inputs"] == {
        "provider": "provider.json",
        "consumer": "consumer.json",
    }
    assert [pair["semantic_key"] for pair in report["matched"]] == [
        "order.create",
        "order.get",
    ]
    assert report["matched"][0] == {
        "semantic_key": "order.create",
        "provider_side": "order-service",
        "provider_message": "CreateOrder",
        "consumer_message": "CreateOrder",
    }
    assert report["unmatched"] == {"provider": [], "consumer": []}


def test_check_report_for_conflicting_contracts() -> None:
    provider = load_contract(EXAMPLES / "conflict" / "provider.json").contract
    consumer = load_contract(EXAMPLES / "conflict" / "consumer.json").contract
    assert provider is not None
    assert consumer is not None
    match = match_contracts(provider, consumer)
    findings = evaluate_rules(provider, consumer, match)
    report = build_check_report(match, findings, "p.json", "c.json")

    assert report["status"] == "incompatible"
    assert report["compatible"] is False
    assert report["exit_code"] == 1
    assert [problem["rule"] for problem in report["errors"]] == [
        "idempotency_conflict",
        "side_effect_overlap",
        "failure_semantics_mismatch",
        "timeout_assumption_conflict",
    ]
    assert report["errors"][0]["locations"][0] == {
        "contract": "provider",
        "pointer": "/messages/0/idempotent",
    }


def test_check_report_surfaces_unmatched_warnings_without_failing() -> None:
    provider = make_contract(
        [make_message("order.create"), make_message("order.extra")],
        name="provider",
    )
    consumer = make_contract(
        [
            make_message("order.create", direction="consume"),
            make_message("order.other", direction="consume"),
        ],
        name="consumer",
    )
    match = match_contracts(provider, consumer)
    findings = evaluate_rules(provider, consumer, match, strict_unmatched=False)
    report = build_check_report(match, findings, "p.json", "c.json")

    assert report["status"] == "compatible"
    assert report["compatible"] is True
    assert report["exit_code"] == 0
    assert report["errors"] == []
    assert [warning["rule"] for warning in report["warnings"]] == [
        "unmatched_message",
        "unmatched_message",
    ]
    assert report["unmatched"]["provider"] == [
        {"semantic_key": "order.extra", "message": "order_extra"}
    ]
    assert report["unmatched"]["consumer"] == [
        {"semantic_key": "order.other", "message": "order_other"}
    ]


def test_check_error_report_includes_schema_and_load_problems() -> None:
    provider = load_contract(EXAMPLES / "compatible" / "provider.json").contract
    assert provider is not None
    schema_issue = SchemaIssue(
        code="type", pointer="/messages/0/idempotent", message="expected boolean"
    )
    load_error = LoadError("cannot read", code="io", source_ref="consumer.json")
    problems = [
        schema_problem("consumer", schema_issue),
        load_problem("provider", load_error),
    ]
    report = build_check_error_report(provider, None, problems, "provider.json", "consumer.json")

    assert report["status"] == "error"
    assert report["compatible"] is None
    assert report["exit_code"] == 2
    assert report["provider"]["name"] == "order-service"
    assert report["consumer"] is None
    assert report["matched"] == []
    assert report["unmatched"] == {"provider": [], "consumer": []}
    assert report["errors"] == problems


def test_explain_report_known_and_unknown_rules() -> None:
    known = build_explain_report("timeout_assumption_conflict")
    assert known["status"] == "ok"
    assert known["exit_code"] == 0
    assert known["error"] is None
    assert known["explanation"]["id"] == "timeout_assumption_conflict"
    assert known["explanation"]["severity"] == "error"

    unknown = build_explain_report("nope")
    assert unknown["status"] == "error"
    assert unknown["exit_code"] == 2
    assert unknown["explanation"] is None
    assert unknown["error"]["details"]["code"] == "unknown_rule"
    assert unknown["error"]["details"]["available_rules"] == [
        "idempotency_conflict",
        "parameter_contract_mismatch",
        "side_effect_overlap",
        "failure_semantics_mismatch",
        "timeout_assumption_conflict",
        "no_matched_messages",
        "unverified_condition",
        "logical_contradiction",
    ]


def test_format_validate_human_output() -> None:
    valid = format_validate(
        build_validate_report(load_contract(EXAMPLES / "compatible" / "provider.json"))
    )
    assert valid.startswith("VALID")
    assert "contract: order-service@1.0.0" in valid
    assert "messages: 2 (2 provide, 0 consume)" in valid
    assert "result: VALID (0 error(s), exit 0)" in valid

    invalid = format_validate(
        build_validate_report(load_contract(EXAMPLES / "type_error" / "consumer.json"))
    )
    assert invalid.startswith("INVALID")
    assert "at consumer" not in invalid
    assert "at /messages/0/idempotent" in invalid
    assert "result: INVALID (1 error(s), exit 2)" in invalid


def test_format_check_human_output() -> None:
    compatible = format_check(compatible_check_report())
    assert "matched messages: 2" in compatible
    assert "- order.create: CreateOrder -> CreateOrder" in compatible
    assert "result: COMPATIBLE (0 error(s), 0 warning(s), exit 0)" in compatible

    error_report = build_check_error_report(
        None,
        None,
        [load_problem("provider", LoadError("missing", code="io"))],
        "missing.json",
        "consumer.json",
    )
    rendered_error = format_check(error_report)
    assert "provider: missing.json -> unavailable" in rendered_error
    assert "result: ERROR (1 error(s), 0 warning(s), exit 2)" in rendered_error


def test_format_check_includes_unmatched_and_errors() -> None:
    provider = make_contract([make_message("order.create")], name="provider")
    consumer = make_contract([make_message("order.other", direction="consume")], name="consumer")
    match = match_contracts(provider, consumer)
    findings = evaluate_rules(provider, consumer, match, strict_unmatched=False)
    report = build_check_report(match, findings, "p.json", "c.json")
    rendered = format_check(report)
    assert "unmatched messages:" in rendered
    assert "warnings:" in rendered
    assert "unmatched_message" in rendered


def test_format_explain_human_output() -> None:
    known = format_explain(build_explain_report("idempotency_conflict"))
    assert known.startswith("rule: idempotency_conflict")
    assert "severity: error" in known
    assert "detection:" in known

    unknown = format_explain(build_explain_report("nope"))
    assert unknown.startswith("unknown rule: nope")
    assert "available rules:" in unknown


def test_check_report_gates_unverified_conditions_by_default() -> None:
    provider = make_contract(
        [
            make_message(
                "order.create",
                preconditions=("price * quantity <= budget",),
            )
        ],
        name="provider",
    )
    consumer = make_contract(
        [
            make_message(
                "order.create",
                direction="consume",
                postconditions=("price * quantity > 999999",),
            )
        ],
        name="consumer",
    )
    match = match_contracts(provider, consumer)
    findings = evaluate_rules(provider, consumer, match)
    report = build_check_report(match, findings, "p.json", "c.json")
    assert report["status"] == "incompatible"
    assert report["exit_code"] == 1
    assert len(report["unverified_conditions"]) == 2
    assert {item["side"] for item in report["unverified_conditions"]} == {
        "provider",
        "consumer",
    }
    assert {error["rule"] for error in report["errors"]} == {"unverified_condition"}
    rendered = format_check(report)
    assert "unverified conditions: 2" in rendered
    assert "[error] unverified_condition" in rendered

    relaxed = evaluate_rules(provider, consumer, match, fail_on_unverified=False)
    relaxed_report = build_check_report(match, relaxed, "p.json", "c.json")
    assert relaxed_report["status"] == "compatible"
    assert relaxed_report["exit_code"] == 0
    assert "[warning] unverified_condition" in format_check(relaxed_report)

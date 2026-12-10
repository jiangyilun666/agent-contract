from __future__ import annotations

import json
import runpy
import sys
from pathlib import Path

import pytest

from agent_contract.cli import EXIT_INCOMPATIBLE, EXIT_OK, EXIT_USAGE, main
from conftest import write_json

ROOT = Path(__file__).resolve().parents[1]
COMPATIBLE_PROVIDER = str(ROOT / "examples" / "compatible" / "provider.json")
COMPATIBLE_CONSUMER = str(ROOT / "examples" / "compatible" / "consumer.json")
CONFLICT_PROVIDER = str(ROOT / "examples" / "conflict" / "provider.json")
CONFLICT_CONSUMER = str(ROOT / "examples" / "conflict" / "consumer.json")
LOGICAL_PROVIDER = str(ROOT / "examples" / "logical_conflict" / "provider.json")
LOGICAL_CONSUMER = str(ROOT / "examples" / "logical_conflict" / "consumer.json")
MCP_EXAMPLE = str(ROOT / "examples" / "mcp" / "weather-server.json")
UNVERIFIED_PROVIDER = str(ROOT / "examples" / "unverified" / "provider.json")
UNVERIFIED_CONSUMER = str(ROOT / "examples" / "unverified" / "consumer.json")
TYPE_ERROR_PROVIDER = str(ROOT / "examples" / "type_error" / "provider.json")
TYPE_ERROR_CONSUMER = str(ROOT / "examples" / "type_error" / "consumer.json")


def test_validate_human_and_json_exit_codes(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["validate", COMPATIBLE_PROVIDER]) == EXIT_OK
    output = capsys.readouterr().out
    assert "VALID" in output
    assert "order-service@1.0.0" in output

    assert main(["validate", COMPATIBLE_PROVIDER, "--json"]) == EXIT_OK
    payload = json.loads(capsys.readouterr().out)
    assert payload["command"] == "validate"
    assert payload["valid"] is True
    assert payload["exit_code"] == EXIT_OK


def test_validate_schema_error_returns_exit_2(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["validate", TYPE_ERROR_CONSUMER, "--json"]) == EXIT_USAGE
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "invalid"
    assert payload["valid"] is False
    assert payload["errors"][0]["locations"] == [
        {"contract": "", "pointer": "/messages/0/idempotent"}
    ]


def test_validate_missing_file_returns_exit_2(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    missing = str(tmp_path / "missing.json")
    assert main(["validate", missing]) == EXIT_USAGE
    output = capsys.readouterr().out
    assert "ERROR" in output
    assert "cannot read contract file" in output


def test_check_exit_codes_for_all_demos() -> None:
    assert main(["check", COMPATIBLE_PROVIDER, COMPATIBLE_CONSUMER]) == EXIT_OK
    assert main(["check", CONFLICT_PROVIDER, CONFLICT_CONSUMER]) == EXIT_INCOMPATIBLE
    assert main(["check", TYPE_ERROR_PROVIDER, TYPE_ERROR_CONSUMER]) == EXIT_USAGE


def test_check_json_report_for_conflict(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["check", CONFLICT_PROVIDER, CONFLICT_CONSUMER, "--json"]) == EXIT_INCOMPATIBLE
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "incompatible"
    assert payload["compatible"] is False
    assert payload["exit_code"] == EXIT_INCOMPATIBLE
    assert len(payload["matched"]) == 4
    assert [problem["rule"] for problem in payload["errors"]] == [
        "idempotency_conflict",
        "side_effect_overlap",
        "failure_semantics_mismatch",
        "timeout_assumption_conflict",
    ]


def test_check_schema_error_json(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["check", TYPE_ERROR_PROVIDER, TYPE_ERROR_CONSUMER, "--json"]) == EXIT_USAGE
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "error"
    assert payload["compatible"] is None
    assert payload["consumer"] is None
    assert payload["errors"][0]["details"] == {"code": "type"}
    assert payload["errors"][0]["locations"] == [
        {"contract": "consumer", "pointer": "/messages/0/idempotent"}
    ]


def test_check_missing_file_json(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    missing = str(tmp_path / "missing.json")
    assert main(["check", missing, COMPATIBLE_CONSUMER, "--json"]) == EXIT_USAGE
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "error"
    assert payload["errors"][0]["rule"] == "load"
    assert payload["errors"][0]["locations"][0]["contract"] == "provider"


def test_check_warning_only_still_exits_zero(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    provider_path = write_json(
        tmp_path,
        "provider.json",
        {
            "schema_version": "0.1",
            "name": "provider",
            "version": "1.0.0",
            "messages": [
                {
                    "name": "CreateOrder",
                    "semantic_key": "order.create",
                    "direction": "provide",
                    "idempotent": True,
                    "side_effects": "write",
                    "side_effect_scopes": ["order"],
                    "failure_semantics": "retryable",
                },
                {
                    "name": "Extra",
                    "semantic_key": "order.extra",
                    "direction": "provide",
                    "idempotent": True,
                    "side_effects": "none",
                    "failure_semantics": "retryable",
                },
            ],
        },
    )
    consumer_path = write_json(
        tmp_path,
        "consumer.json",
        {
            "schema_version": "0.1",
            "name": "consumer",
            "version": "1.0.0",
            "messages": [
                {
                    "name": "CreateOrder",
                    "semantic_key": "order.create",
                    "direction": "consume",
                    "idempotent": True,
                    "side_effects": "write",
                    "side_effect_scopes": ["order"],
                    "failure_semantics": "retryable",
                },
                {
                    "name": "Other",
                    "semantic_key": "order.other",
                    "direction": "consume",
                    "idempotent": True,
                    "side_effects": "none",
                    "failure_semantics": "retryable",
                },
            ],
        },
    )
    assert main(["check", provider_path, consumer_path]) == EXIT_INCOMPATIBLE
    output = capsys.readouterr().out
    assert "INCOMPATIBLE" in output
    assert "unmatched messages:" in output
    assert "error(s)" in output

    assert main(["check", provider_path, consumer_path, "--no-strict-unmatched"]) == EXIT_OK
    output = capsys.readouterr().out
    assert "COMPATIBLE" in output
    assert "warning(s)" in output


def test_surrogate_contract_is_a_usage_error_not_a_crash(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    path = tmp_path / "surrogate.json"
    document = {
        "schema_version": "0.1",
        "name": "bad\ud800",
        "version": "1.0.0",
        "messages": [],
    }
    path.write_text(json.dumps(document, ensure_ascii=True), encoding="utf-8")

    assert main(["validate", str(path)]) == EXIT_USAGE
    output = capsys.readouterr().out
    assert "unencodable Unicode surrogate" in output
    assert "at /name" in output

    assert main(["check", str(path), COMPATIBLE_CONSUMER]) == EXIT_USAGE
    assert "unencodable Unicode surrogate" in capsys.readouterr().out


def test_explain_known_and_unknown_rules(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["explain", "idempotency_conflict"]) == EXIT_OK
    output = capsys.readouterr().out
    assert "rule: idempotency_conflict" in output

    assert main(["explain", "idempotency_conflict", "--json"]) == EXIT_OK
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "ok"
    assert payload["explanation"]["severity"] == "error"

    assert main(["explain", "unknown_rule"]) == EXIT_USAGE
    assert "unknown rule" in capsys.readouterr().out

    assert main(["explain", "unknown_rule", "--json"]) == EXIT_USAGE
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "error"
    assert payload["error"]["details"]["code"] == "unknown_rule"


def test_usage_errors_exit_2(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main([])
    assert excinfo.value.code == EXIT_USAGE

    with pytest.raises(SystemExit) as excinfo:
        main(["unknown-command"])
    assert excinfo.value.code == EXIT_USAGE

    capsys.readouterr()


def test_version_flag(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main(["--version"])
    assert excinfo.value.code == EXIT_OK
    assert "agent-contract 4.1.0" in capsys.readouterr().out


def test_python_m_entry_point(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "agent-contract",
            "check",
            COMPATIBLE_PROVIDER,
            COMPATIBLE_CONSUMER,
        ],
    )
    with pytest.raises(SystemExit) as excinfo:
        runpy.run_module("agent_contract", run_name="__main__")
    assert excinfo.value.code == EXIT_OK
    assert "COMPATIBLE" in capsys.readouterr().out


def test_adapt_mcp_human_and_json(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["adapt-mcp", MCP_EXAMPLE]) == EXIT_OK
    output = capsys.readouterr().out
    assert "ADAPTED" in output
    assert "weather-mcp@1.2.0" in output
    assert "alert.create" in output

    assert main(["adapt-mcp", MCP_EXAMPLE, "--json"]) == EXIT_OK
    payload = json.loads(capsys.readouterr().out)
    assert payload["command"] == "adapt-mcp"
    assert payload["status"] == "ok"
    assert payload["exit_code"] == 0
    assert payload["contract"]["name"] == "weather-mcp"
    assert len(payload["tools"]) == 2
    assert payload["tools"][0]["parameters"][0]["name"] == "city"
    assert payload["trace"]["traceparent"].startswith("00-")


def test_adapt_mcp_direction_and_overrides(capsys: pytest.CaptureFixture[str]) -> None:
    assert (
        main(
            [
                "adapt-mcp",
                MCP_EXAMPLE,
                "--direction",
                "consume",
                "--name",
                "client",
                "--version",
                "9.9.9",
                "--description",
                "client view",
                "--json",
            ]
        )
        == EXIT_OK
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["contract"]["name"] == "client"
    assert payload["contract"]["version"] == "9.9.9"
    assert payload["contract"]["description"] == "client view"
    assert payload["contract"]["consumes"] == ["alert.create", "get_weather"]


def test_adapt_mcp_emit_contract(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["adapt-mcp", MCP_EXAMPLE, "--emit-contract"]) == EXIT_OK
    document = json.loads(capsys.readouterr().out)
    assert document["schema_version"] == "0.1"
    assert [message["semantic_key"] for message in document["messages"]] == [
        "get_weather",
        "alert.create",
    ]
    assert "source_path" not in document["messages"][0]


def test_adapt_mcp_error_report(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    path = write_json(tmp_path, "not-mcp.json", {"unrelated": True})
    assert main(["adapt-mcp", path]) == EXIT_USAGE
    assert "ADAPT ERROR" in capsys.readouterr().out

    assert main(["adapt-mcp", path, "--json"]) == EXIT_USAGE
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "error"
    assert payload["error"]["code"] == "no_tools"
    assert payload["contract"] is None


def test_trace_out_for_validate_and_check(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    trace_path = tmp_path / "validate-trace.json"
    assert (
        main(
            [
                "validate",
                COMPATIBLE_PROVIDER,
                "--json",
                "--trace-out",
                str(trace_path),
            ]
        )
        == EXIT_OK
    )
    report = json.loads(capsys.readouterr().out)
    assert report["trace"]["traceparent"].startswith("00-")
    trace = json.loads(trace_path.read_text(encoding="utf-8"))
    spans = trace["resourceSpans"][0]["scopeSpans"][0]["spans"]
    assert spans[0]["name"] == "agent_contract.validate"
    assert spans[0]["status"]["code"] == 1

    check_trace = tmp_path / "check-trace.json"
    assert (
        main(
            [
                "check",
                CONFLICT_PROVIDER,
                CONFLICT_CONSUMER,
                "--trace-out",
                str(check_trace),
            ]
        )
        == EXIT_INCOMPATIBLE
    )
    assert "trace: 00-" in capsys.readouterr().out
    check_trace_payload = json.loads(check_trace.read_text(encoding="utf-8"))
    check_span = check_trace_payload["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
    assert check_span["name"] == "agent_contract.check"
    assert check_span["status"]["code"] == 2


def test_trace_out_write_failure(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    assert (
        main(
            [
                "validate",
                COMPATIBLE_PROVIDER,
                "--trace-out",
                str(tmp_path),
            ]
        )
        == EXIT_USAGE
    )
    assert "cannot write trace" in capsys.readouterr().out


def test_invalid_expression_is_a_schema_error(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    path = write_json(
        tmp_path,
        "bad-expression.json",
        {
            "schema_version": "0.1",
            "name": "bad",
            "version": "1.0.0",
            "messages": [
                {
                    "name": "x",
                    "semantic_key": "x",
                    "direction": "provide",
                    "idempotent": True,
                    "side_effects": "none",
                    "failure_semantics": "terminal",
                    "preconditions": ["not valid !!"],
                }
            ],
        },
    )
    assert main(["validate", path, "--json"]) == EXIT_USAGE
    payload = json.loads(capsys.readouterr().out)
    assert payload["errors"][0]["details"]["code"] == "expression"
    assert payload["errors"][0]["locations"][0]["pointer"] == "/messages/0/preconditions/0"


def test_logical_conflict_cli(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["check", LOGICAL_PROVIDER, LOGICAL_CONSUMER, "--json"]) == EXIT_INCOMPATIBLE
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "incompatible"
    assert payload["errors"][0]["rule"] == "logical_contradiction"
    assert payload["errors"][0]["details"]["provider_phase"] == "preconditions"
    assert payload["errors"][0]["details"]["consumer_phase"] == "postconditions"


def test_safe_print_falls_back_on_unencodable_terminal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import io

    from agent_contract.cli import _safe_print

    class AsciiStream:
        encoding = "ascii"

        def __init__(self) -> None:
            self.buffer = io.BytesIO()

        def write(self, _text: str) -> int:
            raise UnicodeEncodeError("ascii", "", 0, 1, "ordinal not in range")

        def flush(self) -> None:
            return None

    stream = AsciiStream()
    monkeypatch.setattr(sys, "stdout", stream)
    _safe_print("hello \U0001f600")
    assert b"\\U0001f600" in stream.buffer.getvalue()


def test_unicode_contract_still_validates(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    path = write_json(
        tmp_path,
        "unicode.json",
        {
            "schema_version": "0.1",
            "name": "订单服务",
            "version": "1.0.0",
            "messages": [],
        },
    )
    assert main(["validate", path, "--json"]) == EXIT_OK
    payload = json.loads(capsys.readouterr().out)
    assert payload["valid"] is True
    assert payload["contract"]["name"] == "订单服务"


def test_adapt_trace_failure_and_emit_contract_error(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    assert main(["adapt-mcp", MCP_EXAMPLE, "--trace-out", str(tmp_path)]) == EXIT_USAGE
    assert "cannot write trace" in capsys.readouterr().out

    bad = write_json(tmp_path, "bad-mcp.json", {"unrelated": True})
    assert main(["adapt-mcp", bad, "--emit-contract"]) == EXIT_USAGE
    output = capsys.readouterr().out
    assert "ADAPT ERROR" in output
    assert "no_tools" in output


def test_check_trace_write_failure(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    assert (
        main(
            [
                "check",
                COMPATIBLE_PROVIDER,
                COMPATIBLE_CONSUMER,
                "--trace-out",
                str(tmp_path),
            ]
        )
        == EXIT_USAGE
    )
    assert "cannot write trace" in capsys.readouterr().out


def test_safe_print_without_binary_buffer_reraises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agent_contract.cli import _safe_print

    class AsciiStream:
        encoding = "ascii"
        buffer = None

        def write(self, _text: str) -> int:
            raise UnicodeEncodeError("ascii", "", 0, 1, "ordinal not in range")

        def flush(self) -> None:
            return None

    monkeypatch.setattr(sys, "stdout", AsciiStream())
    with pytest.raises(UnicodeEncodeError):
        _safe_print("emoji \U0001f600")


def test_zero_matched_is_always_incompatible(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    provider_path = write_json(
        tmp_path,
        "provider-zero.json",
        {
            "schema_version": "0.1",
            "name": "provider",
            "version": "1.0.0",
            "messages": [
                {
                    "name": "CreateOrder",
                    "semantic_key": "order.create",
                    "direction": "provide",
                    "idempotent": True,
                    "side_effects": "none",
                    "failure_semantics": "retryable",
                }
            ],
        },
    )
    consumer_path = write_json(
        tmp_path,
        "consumer-zero.json",
        {
            "schema_version": "0.1",
            "name": "consumer",
            "version": "1.0.0",
            "messages": [
                {
                    "name": "Charge",
                    "semantic_key": "payment.charge",
                    "direction": "consume",
                    "idempotent": True,
                    "side_effects": "none",
                    "failure_semantics": "retryable",
                }
            ],
        },
    )
    assert main(["check", provider_path, consumer_path]) == EXIT_INCOMPATIBLE
    output = capsys.readouterr().out
    assert "INCOMPATIBLE" in output
    assert "no_matched_messages" in output
    assert "matched messages: 0" in output

    assert (
        main(["check", provider_path, consumer_path, "--no-strict-unmatched"]) == EXIT_INCOMPATIBLE
    )
    capsys.readouterr()


def test_unverified_example_cli_is_ci_gating(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["check", UNVERIFIED_PROVIDER, UNVERIFIED_CONSUMER, "--json"]) == EXIT_INCOMPATIBLE
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "incompatible"
    assert payload["exit_code"] == EXIT_INCOMPATIBLE
    assert len(payload["unverified_conditions"]) == 2
    assert [error["rule"] for error in payload["errors"]] == [
        "unverified_condition",
        "unverified_condition",
    ]
    assert payload["warnings"] == []

    assert (
        main(
            [
                "check",
                UNVERIFIED_PROVIDER,
                UNVERIFIED_CONSUMER,
                "--no-fail-on-unverified",
                "--json",
            ]
        )
        == EXIT_OK
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "compatible"
    assert [warning["rule"] for warning in payload["warnings"]] == [
        "unverified_condition",
        "unverified_condition",
    ]

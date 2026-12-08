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
                }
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
                    "name": "Other",
                    "semantic_key": "order.other",
                    "direction": "consume",
                    "idempotent": True,
                    "side_effects": "none",
                    "failure_semantics": "retryable",
                }
            ],
        },
    )
    assert main(["check", provider_path, consumer_path]) == EXIT_OK
    output = capsys.readouterr().out
    assert "COMPATIBLE" in output
    assert "unmatched messages:" in output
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
    assert "agent-contract 0.1.0" in capsys.readouterr().out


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

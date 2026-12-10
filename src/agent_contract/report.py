"""JSON report builders and terminal renderers.

Every command can emit machine-readable JSON with a stable top-level shape:
``tool``, ``command``, ``schema_version``, ``status`` and ``exit_code``, plus
command-specific fields.  Problems all share the same representation:

    {"rule", "severity", "semantic_key", "message", "locations", "details"}

where ``locations`` is a list of ``{"contract", "pointer"}`` objects and every
pointer is a JSON Pointer into one contract document.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from .adapters.mcp import MCPAdaptation, MCPAdapterError
from .loader import LoadedContract, LoadError
from .matching import MatchResult
from .model import SCHEMA_VERSION, AgentContract
from .rules import RULES, Finding, explain_rule
from .schema import SchemaIssue


def _base(command: str) -> dict[str, Any]:
    return {
        "tool": "agent-contract",
        "command": command,
        "schema_version": SCHEMA_VERSION,
    }


def _problem(
    rule: str,
    message: str,
    locations: Sequence[dict[str, str]],
    *,
    severity: str = "error",
    semantic_key: str | None = None,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "rule": rule,
        "severity": severity,
        "semantic_key": semantic_key,
        "message": message,
        "locations": list(locations),
        "details": details or {},
    }


def schema_problem(side: str | None, issue: SchemaIssue) -> dict[str, Any]:
    """Adapt a :class:`SchemaIssue` to the common problem representation."""

    return _problem(
        "schema",
        issue.message,
        [{"contract": side or "", "pointer": issue.pointer}],
        details={"code": issue.code},
    )


def load_problem(side: str | None, error: LoadError) -> dict[str, Any]:
    """Adapt a :class:`LoadError` to the common problem representation."""

    return _problem(
        "load",
        error.message,
        [{"contract": side or "", "pointer": error.pointer}],
        details={"code": error.code},
    )


def contract_summary(contract: AgentContract) -> dict[str, Any]:
    return {
        "name": contract.name,
        "version": contract.version,
        "description": contract.description,
        "source_ref": contract.source_ref,
        "digest": contract.digest,
        "message_count": len(contract.messages),
        "provides": [message.semantic_key for message in contract.provides],
        "consumes": [message.semantic_key for message in contract.consumes],
    }


def build_validate_report(loaded: LoadedContract) -> dict[str, Any]:
    """Report for a file that was readable (schema may still be invalid)."""

    if loaded.contract is None:
        errors = [schema_problem(None, issue) for issue in loaded.issues]
        return {
            **_base("validate"),
            "target": loaded.source_ref,
            "status": "invalid",
            "valid": False,
            "exit_code": 2,
            "contract": None,
            "errors": errors,
            "warnings": [],
        }
    return {
        **_base("validate"),
        "target": loaded.source_ref,
        "status": "valid",
        "valid": True,
        "exit_code": 0,
        "contract": contract_summary(loaded.contract),
        "errors": [],
        "warnings": [],
    }


def build_validate_error_report(target: str, error: LoadError) -> dict[str, Any]:
    """Report for a file that could not be read or parsed at all."""

    return {
        **_base("validate"),
        "target": target,
        "status": "error",
        "valid": False,
        "exit_code": 2,
        "contract": None,
        "errors": [load_problem(None, error)],
        "warnings": [],
    }


def _matched_payload(match: MatchResult) -> list[dict[str, str]]:
    return [pair.to_dict() for pair in match.pairs]


def _unmatched_payload(match: MatchResult) -> dict[str, list[dict[str, str]]]:
    return {
        "provider": [
            {"semantic_key": message.semantic_key, "message": message.name}
            for message in match.unmatched_provider
        ],
        "consumer": [
            {"semantic_key": message.semantic_key, "message": message.name}
            for message in match.unmatched_consumer
        ],
    }


def build_check_report(
    match: MatchResult,
    findings: tuple[Finding, ...],
    provider_path: str,
    consumer_path: str,
) -> dict[str, Any]:
    """Report for two schema-valid contracts that were matched and checked."""

    errors = [finding.to_dict() for finding in findings if finding.severity == "error"]
    warnings = [finding.to_dict() for finding in findings if finding.severity != "error"]
    unverified_conditions = [
        finding.details for finding in findings if finding.rule == "unverified_condition"
    ]
    incompatible = bool(errors)
    return {
        **_base("check"),
        "status": "incompatible" if incompatible else "compatible",
        "compatible": not incompatible,
        "exit_code": 1 if incompatible else 0,
        "inputs": {"provider": provider_path, "consumer": consumer_path},
        "provider": contract_summary(match.provider),
        "consumer": contract_summary(match.consumer),
        "matched": _matched_payload(match),
        "unmatched": _unmatched_payload(match),
        "unverified_conditions": unverified_conditions,
        "errors": errors,
        "warnings": warnings,
    }


def build_check_error_report(
    provider: AgentContract | None,
    consumer: AgentContract | None,
    problems: Sequence[dict[str, Any]],
    provider_path: str,
    consumer_path: str,
) -> dict[str, Any]:
    """Report when either side cannot be loaded or fails schema validation."""

    return {
        **_base("check"),
        "status": "error",
        "compatible": None,
        "exit_code": 2,
        "inputs": {"provider": provider_path, "consumer": consumer_path},
        "provider": contract_summary(provider) if provider is not None else None,
        "consumer": contract_summary(consumer) if consumer is not None else None,
        "matched": [],
        "unmatched": {"provider": [], "consumer": []},
        "unverified_conditions": [],
        "errors": list(problems),
        "warnings": [],
    }


def build_adapt_report(
    adaptation: MCPAdaptation,
    target: str,
) -> dict[str, Any]:
    """Report for a successfully adapted MCP document."""

    return {
        **_base("adapt-mcp"),
        "target": target,
        "status": "ok",
        "exit_code": 0,
        "contract": contract_summary(adaptation.contract),
        "tools": [tool.to_dict() for tool in adaptation.tools],
    }


def build_adapt_error_report(target: str, error: MCPAdapterError) -> dict[str, Any]:
    """Report for an MCP document that cannot be adapted."""

    return {
        **_base("adapt-mcp"),
        "target": target,
        "status": "error",
        "exit_code": 2,
        "contract": None,
        "tools": [],
        "error": error.to_dict(),
    }


def build_explain_report(rule_id: str) -> dict[str, Any]:
    """Report for ``explain``; unknown rules still return machine-readable JSON."""

    spec = explain_rule(rule_id)
    if spec is None:
        return {
            **_base("explain"),
            "rule": rule_id,
            "status": "error",
            "exit_code": 2,
            "explanation": None,
            "error": _problem(
                "explain",
                f"unknown rule {rule_id!r}",
                [],
                details={
                    "code": "unknown_rule",
                    "available_rules": [rule.rule_id for rule in RULES],
                },
            ),
        }
    return {
        **_base("explain"),
        "rule": rule_id,
        "status": "ok",
        "exit_code": 0,
        "explanation": spec.to_dict(),
        "error": None,
    }


def _location_text(location: dict[str, str]) -> str:
    pointer = location.get("pointer") or "(root)"
    contract = location.get("contract")
    return f"{contract}: {pointer}" if contract else pointer


def _format_problems(title: str, problems: Sequence[dict[str, Any]]) -> list[str]:
    lines = [f"{title}:"]
    for problem in problems:
        lines.append(f"  - [{problem['severity']}] {problem['rule']}: {problem['message']}")
        for location in problem["locations"]:
            lines.append(f"      at {_location_text(location)}")
    return lines


def format_validate(report: dict[str, Any]) -> str:
    lines = [f"{report['status'].upper()}  {report['target']}"]
    contract = report["contract"]
    if contract is not None:
        lines.append(f"  contract: {contract['name']}@{contract['version']}")
        lines.append(
            f"  messages: {contract['message_count']} "
            f"({len(contract['provides'])} provide, "
            f"{len(contract['consumes'])} consume)"
        )
        lines.append(f"  digest: {contract['digest']}")
    if report["errors"]:
        lines.extend(_format_problems("errors", report["errors"]))
    lines.append(
        f"result: {report['status'].upper()} "
        f"({len(report['errors'])} error(s), exit {report['exit_code']})"
    )
    if report.get("trace"):
        lines.append(f"trace: {report['trace']['traceparent']}")
    return "\n".join(lines)


def format_check(report: dict[str, Any]) -> str:
    lines = ["agent-contract check"]
    for side in ("provider", "consumer"):
        summary = report[side]
        path = report["inputs"][side]
        if summary is None:
            lines.append(f"{side}: {path} -> unavailable")
        else:
            lines.append(
                f"{side}: {path} -> {summary['name']}@{summary['version']} ({summary['digest']})"
            )

    lines.append(f"matched messages: {len(report['matched'])}")
    for pair in report["matched"]:
        lines.append(
            f"  - {pair['semantic_key']}: {pair['provider_message']} -> {pair['consumer_message']}"
        )

    if report["unmatched"]["provider"] or report["unmatched"]["consumer"]:
        lines.append("unmatched messages:")
        for side in ("provider", "consumer"):
            for message in report["unmatched"][side]:
                lines.append(f"  - {side}: {message['semantic_key']} ({message['message']})")

    if report["unverified_conditions"]:
        lines.append(f"unverified conditions: {len(report['unverified_conditions'])}")
        for condition in report["unverified_conditions"]:
            lines.append(
                f"  - {condition['side']} {condition['phase']}: "
                f"{condition['expression']} ({condition['reason']})"
            )

    if report["errors"]:
        lines.extend(_format_problems("errors", report["errors"]))
    if report["warnings"]:
        lines.extend(_format_problems("warnings", report["warnings"]))

    lines.append(
        f"result: {report['status'].upper()} "
        f"({len(report['errors'])} error(s), "
        f"{len(report['warnings'])} warning(s), exit {report['exit_code']})"
    )
    if report.get("trace"):
        lines.append(f"trace: {report['trace']['traceparent']}")
    return "\n".join(lines)


def format_adapt(report: dict[str, Any]) -> str:
    if report["status"] == "error":
        error = report["error"]
        return "\n".join(
            [
                f"ADAPT ERROR  {report['target']}",
                f"  [{error['code']}] {error['message']}",
                f"  at {error['pointer'] or '(root)'}",
                f"result: ERROR (exit {report['exit_code']})",
            ]
        )

    contract = report["contract"]
    lines = [
        f"ADAPTED  {report['target']}",
        f"  contract: {contract['name']}@{contract['version']}",
        f"  tools: {len(report['tools'])}",
    ]
    for tool in report["tools"]:
        parameter_names = ", ".join(parameter["name"] for parameter in tool["parameters"])
        lines.append(
            f"  - {tool['semantic_key']} ({tool['tool_name']}): "
            f"side_effects={tool['side_effects']}, "
            f"idempotent={tool['idempotent']}, "
            f"params=[{parameter_names}]"
        )
    if report.get("trace"):
        lines.append(f"trace: {report['trace']['traceparent']}")
    lines.append(f"result: OK (exit {report['exit_code']})")
    return "\n".join(lines)


def format_explain(report: dict[str, Any]) -> str:
    explanation = report["explanation"]
    if explanation is None:
        error = report["error"]
        lines = [
            f"unknown rule: {report['rule']}",
            f"  {error['message']}",
            "  available rules: " + ", ".join(error["details"]["available_rules"]),
        ]
        return "\n".join(lines)

    lines = [
        f"rule: {explanation['id']}",
        f"severity: {explanation['severity']}",
        f"title: {explanation['title']}",
        "",
        f"summary: {explanation['summary']}",
        f"rationale: {explanation['rationale']}",
        f"detection: {explanation['detection']}",
        f"example: {explanation['example']}",
    ]
    return "\n".join(lines)

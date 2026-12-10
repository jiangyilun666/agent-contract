"""Command-line interface for agent-contract V3.

Exit codes are the contract with CI pipelines:

* ``0`` success / compatible / warnings only
* ``1`` incompatible (at least one error finding)
* ``2`` usage error, file error, schema error, MCP adapter error
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Sequence
from typing import Any

from . import __version__
from .adapters.mcp import (
    MCPAdapterError,
    contract_to_document,
    load_mcp_contract,
)
from .loader import LoadError, load_contract
from .matching import match_contracts
from .model import AgentContract
from .observability import Tracer
from .report import (
    build_adapt_error_report,
    build_adapt_report,
    build_check_error_report,
    build_check_report,
    build_explain_report,
    build_validate_error_report,
    build_validate_report,
    format_adapt,
    format_check,
    format_explain,
    format_validate,
    load_problem,
    schema_problem,
)
from .rules import evaluate_rules

EXIT_OK = 0
EXIT_INCOMPATIBLE = 1
EXIT_USAGE = 2

Report = dict[str, Any]
Formatter = Callable[[Report], str]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agent-contract",
        description=(
            "Agent interoperability trust standard: static semantic checks, "
            "MCP adaptation, formal contradiction detection and runtime guards."
        ),
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    subparsers = parser.add_subparsers(
        dest="command",
        required=True,
        metavar="{validate,check,explain,adapt-mcp}",
    )

    validate_parser = subparsers.add_parser(
        "validate",
        help="validate one contract file against the schema",
        description="Validate one JSON contract file against schema version 0.1.",
    )
    validate_parser.add_argument("file", metavar="<file>", help="contract JSON file")
    validate_parser.add_argument(
        "--json", action="store_true", dest="json_output", help="emit a JSON report"
    )
    validate_parser.add_argument(
        "--trace-out", metavar="<path>", help="write the OTLP/JSON trace to a file"
    )

    check_parser = subparsers.add_parser(
        "check",
        help="check whether two contracts are semantically compatible",
        description=(
            "Check compatibility: the first file is the provider side, the "
            "second file is the consumer side."
        ),
    )
    check_parser.add_argument("provider", metavar="<provider>", help="provider contract")
    check_parser.add_argument("consumer", metavar="<consumer>", help="consumer contract")
    check_parser.add_argument(
        "--json", action="store_true", dest="json_output", help="emit a JSON report"
    )
    check_parser.add_argument(
        "--trace-out", metavar="<path>", help="write the OTLP/JSON trace to a file"
    )
    check_parser.add_argument(
        "--strict-unmatched",
        action="store_true",
        default=True,
        help="treat any unmatched declared message as an error (default: enabled)",
    )
    check_parser.add_argument(
        "--no-strict-unmatched",
        action="store_false",
        dest="strict_unmatched",
        help="downgrade unmatched messages to warnings (zero matches still fails)",
    )
    check_parser.add_argument(
        "--fail-on-unverified",
        action="store_true",
        default=True,
        help="fail CI when a condition could not be formally verified (default: enabled)",
    )
    check_parser.add_argument(
        "--no-fail-on-unverified",
        action="store_false",
        dest="fail_on_unverified",
        help="keep unverified conditions as warnings (not CI-gating)",
    )

    explain_parser = subparsers.add_parser(
        "explain",
        help="explain one compatibility rule",
        description="Print the documentation for one rule id.",
    )
    explain_parser.add_argument("rule", metavar="<rule>", help="rule id to explain")
    explain_parser.add_argument(
        "--json", action="store_true", dest="json_output", help="emit a JSON report"
    )

    adapt_parser = subparsers.add_parser(
        "adapt-mcp",
        help="adapt an MCP tools/list response or server.json into a contract",
        description=(
            "Map MCP tool definitions to internal messages, infer side effects "
            "and idempotency, and validate the resulting contract."
        ),
    )
    adapt_parser.add_argument("file", metavar="<file>", help="MCP JSON file")
    adapt_parser.add_argument(
        "--direction",
        choices=("provide", "consume"),
        default="provide",
        help="direction of the adapted messages (default: provide)",
    )
    adapt_parser.add_argument("--name", help="override the contract name")
    adapt_parser.add_argument("--version", dest="contract_version", help="override version")
    adapt_parser.add_argument("--description", help="override the contract description")
    adapt_parser.add_argument(
        "--emit-contract",
        action="store_true",
        help="print the adapted internal contract JSON instead of a report",
    )
    adapt_parser.add_argument(
        "--json", action="store_true", dest="json_output", help="emit a JSON report"
    )
    adapt_parser.add_argument(
        "--trace-out", metavar="<path>", help="write the OTLP/JSON trace to a file"
    )

    return parser


def _safe_print(text: str) -> None:
    """Print without crashing on terminals that cannot encode the report.

    On a cp936 Windows console an emoji in a contract would otherwise raise
    ``UnicodeEncodeError`` and turn a valid check into exit 1.  The fallback
    writes an ASCII backslash-escaped representation to the binary buffer.
    """

    stream = sys.stdout
    try:
        print(text)
    except UnicodeEncodeError:
        buffer = getattr(stream, "buffer", None)
        if buffer is None:
            raise
        encoding = getattr(stream, "encoding", None) or "utf-8"
        buffer.write(text.encode(encoding, errors="backslashreplace") + b"\n")
        buffer.flush()


def _emit(report: Report, as_json: bool, formatter: Formatter) -> None:
    if as_json:
        _safe_print(json.dumps(report, indent=2, ensure_ascii=True))
    else:
        _safe_print(formatter(report))


def _write_trace(tracer: Tracer, path: str | None) -> int | None:
    if path is None:
        return None
    try:
        tracer.write_json(path)
    except OSError as error:
        _safe_print(f"cannot write trace to '{path}': {error}")
        return EXIT_USAGE
    return None


def _run_validate(args: argparse.Namespace) -> int:
    tracer = Tracer()
    with tracer.span(
        "agent_contract.validate",
        attributes={"contract.path": args.file},
    ) as span:
        try:
            loaded = load_contract(args.file)
        except LoadError as error:
            report = build_validate_error_report(args.file, error)
        else:
            report = build_validate_report(loaded)
        span.set_attribute("contract.status", report["status"])
        span.set_attribute("contract.valid", report["valid"])
        span.set_attribute("contract.error_count", len(report["errors"]))
        if not report["valid"]:
            span.set_status("ERROR", f"contract validation status: {report['status']}")
        else:
            span.set_status("OK")
    report["trace"] = tracer.trace_summary()
    trace_error = _write_trace(tracer, args.trace_out)
    if trace_error is not None:
        return trace_error
    _emit(report, args.json_output, format_validate)
    return int(report["exit_code"])


def _run_check(args: argparse.Namespace) -> int:
    tracer = Tracer()
    with tracer.span(
        "agent_contract.check",
        attributes={
            "contract.provider.path": args.provider,
            "contract.consumer.path": args.consumer,
        },
    ) as span:
        contracts: dict[str, AgentContract] = {}
        problems: list[dict[str, Any]] = []

        for side, path in (("provider", args.provider), ("consumer", args.consumer)):
            try:
                result = load_contract(path)
            except LoadError as error:
                problems.append(load_problem(side, error))
                continue
            if result.contract is None:
                problems.extend(schema_problem(side, issue) for issue in result.issues)
            else:
                contracts[side] = result.contract

        if problems:
            report = build_check_error_report(
                contracts.get("provider"),
                contracts.get("consumer"),
                problems,
                args.provider,
                args.consumer,
            )
        else:
            match = match_contracts(contracts["provider"], contracts["consumer"])
            findings = evaluate_rules(
                contracts["provider"],
                contracts["consumer"],
                match,
                strict_unmatched=args.strict_unmatched,
                fail_on_unverified=args.fail_on_unverified,
            )
            report = build_check_report(match, findings, args.provider, args.consumer)

        span.set_attribute("check.status", report["status"])
        span.set_attribute("check.error_count", len(report["errors"]))
        span.set_attribute("check.warning_count", len(report["warnings"]))
        span.set_attribute("check.matched_count", len(report["matched"]))
        if report["exit_code"] != EXIT_OK:
            span.set_status("ERROR", f"check status: {report['status']}")
        else:
            span.set_status("OK")
    report["trace"] = tracer.trace_summary()
    trace_error = _write_trace(tracer, args.trace_out)
    if trace_error is not None:
        return trace_error
    _emit(report, args.json_output, format_check)
    return int(report["exit_code"])


def _run_explain(args: argparse.Namespace) -> int:
    report = build_explain_report(args.rule)
    _emit(report, args.json_output, format_explain)
    return int(report["exit_code"])


def _run_adapt(args: argparse.Namespace) -> int:
    tracer = Tracer()
    adaptation = None
    with tracer.span(
        "agent_contract.adapt_mcp",
        attributes={"mcp.path": args.file, "mcp.direction": args.direction},
    ) as span:
        try:
            adaptation = load_mcp_contract(
                args.file,
                direction=args.direction,
                name=args.name,
                version=args.contract_version,
                description=args.description,
            )
        except MCPAdapterError as error:
            report = build_adapt_error_report(args.file, error)
            span.set_attribute("mcp.status", "error")
            span.set_attribute("mcp.error_code", error.code)
            span.set_status("ERROR", error.message)
        else:
            report = build_adapt_report(adaptation, args.file)
            span.set_attribute("mcp.status", "ok")
            span.set_attribute("mcp.tool_count", len(adaptation.tools))
            span.set_status("OK")
    report["trace"] = tracer.trace_summary()
    trace_error = _write_trace(tracer, args.trace_out)
    if trace_error is not None:
        return trace_error

    if args.emit_contract:
        if adaptation is None:
            _emit(report, args.json_output, format_adapt)
            return int(report["exit_code"])
        contract_payload = contract_to_document(adaptation.contract)
        print(json.dumps(contract_payload, indent=2, ensure_ascii=False))
        return int(report["exit_code"])

    _emit(report, args.json_output, format_adapt)
    return int(report["exit_code"])


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "validate":
        return _run_validate(args)
    if args.command == "check":
        return _run_check(args)
    if args.command == "explain":
        return _run_explain(args)
    if args.command == "adapt-mcp":
        return _run_adapt(args)
    parser.error(f"unknown command: {args.command!r}")  # pragma: no cover
    return EXIT_USAGE  # pragma: no cover

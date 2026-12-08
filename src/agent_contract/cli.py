"""Command-line interface for agent-contract.

Exit codes are the contract with CI pipelines:

* ``0`` success / compatible / warnings only
* ``1`` incompatible (at least one error finding)
* ``2`` usage error, file error, or schema error
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable, Sequence
from typing import Any

from . import __version__
from .loader import LoadError, load_contract
from .matching import match_contracts
from .model import AgentContract
from .report import (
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
            "Statically check semantic compatibility between agent contracts "
            "before wiring them together."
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
        metavar="{validate,check,explain}",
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

    explain_parser = subparsers.add_parser(
        "explain",
        help="explain one compatibility rule",
        description="Print the documentation for one rule id.",
    )
    explain_parser.add_argument("rule", metavar="<rule>", help="rule id to explain")
    explain_parser.add_argument(
        "--json", action="store_true", dest="json_output", help="emit a JSON report"
    )

    return parser


def _emit(report: Report, as_json: bool, formatter: Formatter) -> None:
    if as_json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(formatter(report))


def _run_validate(args: argparse.Namespace) -> int:
    try:
        loaded = load_contract(args.file)
    except LoadError as error:
        report = build_validate_error_report(args.file, error)
    else:
        report = build_validate_report(loaded)
    _emit(report, args.json_output, format_validate)
    return int(report["exit_code"])


def _run_check(args: argparse.Namespace) -> int:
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
        _emit(report, args.json_output, format_check)
        return int(report["exit_code"])

    match = match_contracts(contracts["provider"], contracts["consumer"])
    findings = evaluate_rules(contracts["provider"], contracts["consumer"], match)
    report = build_check_report(match, findings, args.provider, args.consumer)
    _emit(report, args.json_output, format_check)
    return int(report["exit_code"])


def _run_explain(args: argparse.Namespace) -> int:
    report = build_explain_report(args.rule)
    _emit(report, args.json_output, format_explain)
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
    parser.error(f"unknown command: {args.command!r}")  # pragma: no cover
    return EXIT_USAGE  # pragma: no cover

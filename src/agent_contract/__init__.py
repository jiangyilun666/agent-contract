"""agent-contract: Agent Interop Trust Standard.

A zero-dependency toolkit for static semantic contract checks, MCP adaptation,
formal condition contradiction detection, runtime enforcement and W3C/OTel
trace export.
"""

from __future__ import annotations

from .adapters.mcp import (
    MCPAdaptation,
    MCPAdapterError,
    MCPToolMapping,
    adapt_mcp_document,
    contract_to_document,
    load_mcp_contract,
)
from .expressions import (
    UNDEFINED,
    EvaluationError,
    ExpressionError,
    SafeExpression,
    safe_eval,
    safe_eval_bool,
)
from .formal import (
    Contradiction,
    LogicalContradictionError,
    assert_consistent,
    conditions_contradict,
    find_contradictions,
)
from .interceptor import ContractGuard, GuardDecision, RuntimeViolation
from .loader import LoadedContract, LoadError, load_contract, read_json
from .matching import MatchResult, match_contracts
from .model import (
    SCHEMA_VERSION,
    AgentContract,
    MatchedMessagePair,
    MessageSpec,
    ParameterSpec,
    TimingAssumption,
    canonical_digest,
)
from .observability import Span, TraceContext, Tracer
from .rules import (
    RULES,
    Finding,
    Location,
    RuleSpec,
    evaluate_rules,
    explain_rule,
    overlapping_scope_pairs,
)
from .schema import SchemaIssue, parse_contract
from .scopes import (
    ResourceSelector,
    ScopeError,
    parse_scope,
    scope_overlaps,
    selectors_overlap,
)

__version__ = "3.0.0"

__all__ = [
    "RULES",
    "SCHEMA_VERSION",
    "UNDEFINED",
    "AgentContract",
    "ContractGuard",
    "Contradiction",
    "EvaluationError",
    "ExpressionError",
    "Finding",
    "GuardDecision",
    "LoadError",
    "LoadedContract",
    "Location",
    "LogicalContradictionError",
    "MCPAdaptation",
    "MCPAdapterError",
    "MCPToolMapping",
    "MatchResult",
    "MatchedMessagePair",
    "MessageSpec",
    "ParameterSpec",
    "ResourceSelector",
    "RuleSpec",
    "RuntimeViolation",
    "SafeExpression",
    "SchemaIssue",
    "ScopeError",
    "Span",
    "TimingAssumption",
    "TraceContext",
    "Tracer",
    "__version__",
    "adapt_mcp_document",
    "assert_consistent",
    "canonical_digest",
    "conditions_contradict",
    "contract_to_document",
    "evaluate_rules",
    "explain_rule",
    "find_contradictions",
    "load_contract",
    "load_mcp_contract",
    "match_contracts",
    "overlapping_scope_pairs",
    "parse_contract",
    "parse_scope",
    "read_json",
    "safe_eval",
    "safe_eval_bool",
    "scope_overlaps",
    "selectors_overlap",
]

"""agent-contract: Agent Semantic Middleware.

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
    UndefinedFieldError,
    safe_eval,
    safe_eval_bool,
)
from .formal import (
    ConditionAnalysis,
    Contradiction,
    FormalAnalysis,
    LogicalContradictionError,
    UnverifiedCondition,
    analyze_conditions,
    assert_consistent,
    conditions_contradict,
    find_contradictions,
    find_formal_analysis,
    find_unverified_conditions,
)
from .interceptor import (
    ContractGuard,
    GuardDecision,
    GuardResponseDecision,
    HandlerTimeoutError,
    RuntimeViolation,
)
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

__version__ = "4.1.0"

__all__ = [
    "RULES",
    "SCHEMA_VERSION",
    "UNDEFINED",
    "AgentContract",
    "ConditionAnalysis",
    "ContractGuard",
    "Contradiction",
    "EvaluationError",
    "ExpressionError",
    "Finding",
    "FormalAnalysis",
    "GuardDecision",
    "GuardResponseDecision",
    "HandlerTimeoutError",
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
    "UndefinedFieldError",
    "UnverifiedCondition",
    "__version__",
    "adapt_mcp_document",
    "analyze_conditions",
    "assert_consistent",
    "canonical_digest",
    "conditions_contradict",
    "contract_to_document",
    "evaluate_rules",
    "explain_rule",
    "find_contradictions",
    "find_formal_analysis",
    "find_unverified_conditions",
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

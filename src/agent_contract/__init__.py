"""agent-contract: static semantic contract checking for agent connections."""

from __future__ import annotations

from .loader import LoadedContract, LoadError, load_contract, read_json
from .matching import MatchResult, match_contracts
from .model import (
    SCHEMA_VERSION,
    AgentContract,
    MatchedMessagePair,
    MessageSpec,
    TimingAssumption,
    canonical_digest,
)
from .rules import (
    RULES,
    Finding,
    Location,
    RuleSpec,
    evaluate_rules,
    explain_rule,
    overlapping_scope_pairs,
    scope_overlaps,
)
from .schema import SchemaIssue, parse_contract

__version__ = "0.1.0"

__all__ = [
    "RULES",
    "SCHEMA_VERSION",
    "AgentContract",
    "Finding",
    "LoadError",
    "LoadedContract",
    "Location",
    "MatchResult",
    "MatchedMessagePair",
    "MessageSpec",
    "RuleSpec",
    "SchemaIssue",
    "TimingAssumption",
    "__version__",
    "canonical_digest",
    "evaluate_rules",
    "explain_rule",
    "load_contract",
    "match_contracts",
    "overlapping_scope_pairs",
    "parse_contract",
    "read_json",
    "scope_overlaps",
]

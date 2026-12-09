"""Protocol adapters that map external standards onto agent contracts."""

from .mcp import (
    MCPAdaptation,
    MCPAdapterError,
    MCPToolMapping,
    adapt_mcp_document,
    contract_to_document,
    load_mcp_contract,
)

__all__ = [
    "MCPAdaptation",
    "MCPAdapterError",
    "MCPToolMapping",
    "adapt_mcp_document",
    "contract_to_document",
    "load_mcp_contract",
]

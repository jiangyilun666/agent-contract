# Changelog

All notable changes to `agent-contract` are recorded here. This project is
versioned as **V1 (1.0.0)**; this file intentionally starts at that single
release and keeps no earlier iteration records.

## [1.0.0] - 2026-12-19

### Current V1 capabilities

- **Static contract validation** over JSON contracts (`schema_version` `0.1`)
  with JSON Pointers on every finding; zero runtime dependencies.
- **MCP adaptation**: `tools/list` results, JSON-RPC responses, server
  manifests, single tools and `mcpServers` configs map to `AgentContract`;
  inference precedence is `x-mcp-annotations` → MCP `annotations` → tool-name
  heuristics → conservative `write` fallback.
- **Safe expression language** for pre/postconditions (no `eval`, no imports,
  no arbitrary calls); missing fields fail closed and `present(x)` is the only
  allowed call.
- **Formal contradiction detection** via DNF + domain solving, with explicit
  `unverified_condition` reporting. The checker is sound, not complete;
  unverified conditions are errors by default and exit `1` unless
  `--no-fail-on-unverified` is passed.
- **Compatibility rules**: idempotency, parameter contract, side-effect
  overlap, failure semantics, timeout assumption, zero matched messages,
  unverified conditions and logical contradictions. Unmatched messages are
  errors by default (`--no-strict-unmatched` downgrades them); zero matched
  messages is always an error.
- **Runtime enforcement** with `ContractGuard`: request preconditions,
  postconditions, observed side effects, idempotency cache by `request_id`,
  `expected_max_seconds` timeout with `retryable` from `failure_semantics`.
- **Observability**: W3C `traceparent` and OTLP/JSON-shaped spans emitted by
  the CLI and guard; `--trace-out <path>` writes them to a file.
- **CLI** `agent-contract` with `validate`, `check`, `explain` and `adapt-mcp`,
  and a `--version` that derives from the package `__version__`.

### Honest limits

- The runtime guard is optional in-process middleware; callers that invoke the
  provider handler directly bypass every check.
- Static matching and rules operate on declared names, parameters, scopes and
  expressions; they do not prove business correctness or validate real side
  effects.
- The formal solver is bounded and reports unsupported expressions as
  unverified instead of proving them.
- Traces are local JSON; no OTLP exporter or network collector is shipped.
- Not a network transport, payment layer, agent runtime or complete MCP
  implementation.

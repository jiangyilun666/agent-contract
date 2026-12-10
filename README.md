# Agent Semantic Middleware (agent-contract)

**agent-contract V4.1** is a zero-runtime-dependency semantic middleware for agent-to-agent
interoperability. It turns "our tool names look similar" into an explicit,
machine-checkable handshake:

1. **Protocol interoperability** — adapts MCP tool definitions directly.
2. **Formal semantics** — evaluates safe pre/postcondition expressions, proves
   logical contradictions, and reports every condition it could not verify.
3. **Runtime enforcement** — `ContractGuard` blocks requests that violate
   preconditions and rejects responses that violate postconditions or declared
   side effects.
4. **Observability** — every static check and runtime decision emits a
   W3C Trace Context / OTLP-compatible trace.

The project keeps the V1 principles: pure Python standard library, JSON
contracts, deterministic reports and JSON Pointers on every finding. V4.1
makes the trust boundary **fail-closed by default** and turns formal-coverage
gaps into CI failures.

- **Package:** `agent_contract`
- **CLI:** `agent-contract`
- **Version:** `4.1.0`
- **License:** Apache-2.0
- **Wire schema:** `0.1` (extended, backward compatible)
- **Python:** 3.10+
- **Runtime dependencies:** none

## Non-goals

- **Not a network protocol or transport.** The guard is in-process middleware;
  it does not proxy, serialize, or negotiate an RPC session.
- **Not a payment layer.** It has no accounts, balances, escrow, or settlement.
- **Not an agent runtime.** It does not schedule models, execute tools, or manage
  prompts and conversations.
- **Not a complete MCP implementation.** It adapts tool definitions; it does not
  implement the MCP server/client lifecycle or transports.

## Limitations

- **The runtime guard is optional.** `ContractGuard` only protects calls routed
  through it; a caller that invokes the provider handler directly bypasses every
  precondition, postcondition, timeout, and idempotency check. Enforcement is
  therefore library-level, not protocol-level.
- **Formal verification is bounded, not complete.** The solver checks DNF/domain
  contradictions for supported expressions; complex arithmetic, unbounded
  values, and unsupported syntax are reported as unverified and fail closed by
  default rather than proved.
- **Static checks do not prove business correctness.** Matching and rules use
  declared names, parameters, scopes, and expressions; they cannot validate the
  provider's actual implementation or external side effects.
- **Observability is local.** Traces are W3C `traceparent` plus OTLP-shaped JSON
  written by the CLI/guard; the project does not ship an OTLP exporter or
  network collector.

## V4.1 hardening

| Failure mode | V4.1 behaviour |
| --- | --- |
| Zero matched messages returned `COMPATIBLE` | `no_matched_messages` is an **error**; exit `1`. |
| Unmatched methods were warnings | `--strict-unmatched` is **on by default**; every unmatched declaration is an error. `--no-strict-unmatched` restores warning-only behaviour. |
| Solver silently skipped arithmetic | Unsupported conditions become `unverified_condition` **errors** by default, listed in `unverified_conditions`, and exit `1`. `--no-fail-on-unverified` restores warning-only. |
| Missing payload fields could satisfy `not x` | Missing fields now raise `UndefinedFieldError` and are **blocked**. Use explicit `present(x)` to check presence. |
| Guard only checked provider preconditions | `wrap()` now also validates **postconditions** and **observed side effects** after the handler. |
| Parameters were informational only | `parameter_contract_mismatch` checks required/nullability/type/enum compatibility. |
| Retries could execute a request twice | Request-id idempotency cache prevents a second handler execution. |
| Handlers had no time budget | `expected_max_seconds` is enforced; `HandlerTimeoutError` exposes `retryable` from `failure_semantics`. |

## What changed from V1

| V1 | V3 | V4.1 |
| --- | --- | --- |
| Hand-written JSON only | JSON **plus MCP tool definitions** | Same, stricter MCP validation |
| Conditions were prose strings | Safe AST expressions | Fail-closed on missing fields, explicit `present()` |
| String-prefix scope checks | Resource selector algebra | Same |
| Four static rules | Five rules | Seven rules incl. zero-match and coverage-gap reporting |
| Offline CLI only | Runtime `ContractGuard` (preconditions) | Request + response guard, side-effect enforcement |
| No traces | W3C/OTLP traces | Same |

## Hard boundaries

| Boundary | Behaviour |
| --- | --- |
| Zero runtime dependencies | Standard library only: `argparse`, `ast`, `json`, `dataclasses`, `hashlib`, `secrets`, `contextvars`-style primitives, `pathlib`, `re`, `typing`. No `pydantic`, `jsonschema`, `requests`, OpenTelemetry SDK. |
| JSON only | Contracts and MCP definitions are JSON. `schema_version` remains `"0.1"`. |
| No network transport | The runtime guard is an in-process middleware, not an RPC bridge. Nothing is fetched, proxied or called over a network. |
| No UI | Terminal and JSON only. |
| No code generation | Tools, stubs and servers are not generated. MCP adaptation only produces a validated contract object. |

## Architecture

```mermaid
flowchart LR
  subgraph Inputs
    MCP[MCP tools/list, server.json,<br/>single tool object]
    JSON[agent-contract JSON]
  end

  MCP --> ADAPT[adapters/mcp.py]
  JSON --> LOAD[loader.py + schema.py]

  ADAPT --> CONTRACT[AgentContract]
  LOAD --> CONTRACT

  CONTRACT --> MATCH[matching.py]
  MATCH --> RULES[rules.py<br/>idempotency / side effects /<br/>failure / timeout / zero-match]
  MATCH --> FORMAL[formal.py<br/>DNF + domain solver<br/>unverified coverage]
  RULES --> REPORT[report.py]
  FORMAL --> REPORT

  CONTRACT --> GUARD[interceptor.py<br/>ContractGuard]
  PAYLOAD[request payload] --> GUARD
  GUARD -->|preconditions hold| HANDLER[provider handler]
  HANDLER --> RESPONSE[response payload]
  RESPONSE --> GUARD
  GUARD -->|postconditions + side effects hold| RESULT[return result]
  GUARD -->|violation| BLOCK[RuntimeViolation]

  CLICHECK[CLI check / validate] --> TRACE[observability.py<br/>W3C traceparent + OTLP]
  GUARD --> TRACE
  REPORT --> CLICHECK
```

In words:

```
MCP document ──> MCP adapter ──┐
                              ├──> AgentContract ──> match ──> static rules
contract JSON ──> loader/schema┘                          └──> formal verifier
                                                                    │
request payload ──> ContractGuard ──> preconditions ──> handler
                                      response ──> postconditions + side effects
                         │
                         └──> Tracer (traceparent, OTLP/JSON)
```

## Install and quick start

```console
$ python -m pip install -e .
$ agent-contract --version
agent-contract 4.1.0
```

Without installing:

```console
$ PYTHONPATH=src python -m agent_contract --version
```

Core commands:

```console
$ agent-contract validate examples/compatible/provider.json
$ agent-contract check examples/compatible/provider.json examples/compatible/consumer.json
$ agent-contract check examples/unverified/provider.json examples/unverified/consumer.json
$ agent-contract check examples/logical_conflict/provider.json examples/logical_conflict/consumer.json
$ agent-contract adapt-mcp examples/mcp/weather-server.json
$ agent-contract explain logical_contradiction
$ agent-contract check ... --json --trace-out trace.json
```

## MCP adapter

`src/agent_contract/adapters/mcp.py` accepts:

| Shape | Example root |
| --- | --- |
| `tools/list` result | `{"tools": [...]}` |
| JSON-RPC response | `{"jsonrpc": "2.0", "id": 1, "result": {"tools": [...]}}` |
| Server manifest | `{"serverInfo": {...}, "tools": [...]}` |
| Single tool | `{"name": "...", "inputSchema": {...}}` |
| Client config with tool-bearing servers | `{"mcpServers": {"name": {"tools": [...]}}}` |

If more than one `mcpServers` entry contains tools, the adapter raises
`ambiguous_servers` at `/mcpServers` instead of silently choosing one. Adapt a
single server (or a `tools/list` response) at a time.

Each MCP tool becomes one `MessageSpec`:

| MCP field | Contract field |
| --- | --- |
| `name` | `name`, and default `semantic_key` |
| `description` | message `description` |
| `inputSchema.properties` | `parameters` (`name`, `type`, `required`, `nullable`, `description`, `enum`) |
| `inputSchema.required` | required parameters, plus derived `param is not None` preconditions (custom `x-mcp-annotations.preconditions` augment, never replace, these checks) |

Required parameters whose names are not valid Python identifiers (for example
`order-id`) cannot be safely rendered as bare-name expressions; add an explicit
`x-mcp-annotations` precondition for those.
| `annotations.readOnlyHint` | `side_effects = "read"` |
| `annotations.destructiveHint` / `idempotentHint` | mutation inference / `idempotent` |
| `x-mcp-annotations` | explicit overrides for semantics; `preconditions` augment required-parameter checks |

### Inference precedence

1. **`x-mcp-annotations`** — explicit and authoritative.
2. **MCP `annotations`** — standard hints when present.
3. **Tool-name heuristics** — pure read verbs (`get_/list_/read_/search_...`) →
   `read`; pure append verbs → `append`; any mutation verb (`create`, `delete`,
   `update`, `get_or_create`, ...) → `write`. Mutation wins over a read verb in
   mixed names.
4. **Conservative fallback** — unknown tools are treated as `write`; unknown
   write operations are non-idempotent and terminal-on-failure.

Inferred scopes come from the tool name after removing verbs/generic tokens:
`create_order_item` → `order.item`, `get_weather` → `weather`. An explicit
`x-mcp-annotations.scopes` wins.

Example:

```json
{
  "name": "create_alert",
  "inputSchema": {
    "type": "object",
    "properties": {
      "city": {"type": "string"},
      "severity": {"type": "string"}
    },
    "required": ["city", "severity"]
  },
  "annotations": {"destructiveHint": true, "idempotentHint": false},
  "x-mcp-annotations": {
    "semantic_key": "alert.create",
    "side_effects": "write",
    "idempotent": false,
    "failure_semantics": "terminal",
    "scopes": ["alert"],
    "preconditions": ["user.role == 'admin'"]
  }
}
```

```console
$ agent-contract adapt-mcp examples/mcp/weather-server.json
ADAPTED  examples/mcp/weather-server.json
  contract: weather-mcp@1.2.0
  tools: 2
  - get_weather (get_weather): side_effects=read, idempotent=True, params=[city, days]
  - alert.create (create_alert): side_effects=write, idempotent=False, params=[city, severity]
trace: 00-...
result: OK (exit 0)
```

`--emit-contract` prints the adapted internal contract JSON. `--direction
consume` is used when adapting a client's view of another server's tools.

## Contract schema (V4.1)

Top level is unchanged: `schema_version`, `name`, `version`, optional
`description`, `messages`; unknown fields are rejected unless prefixed `x-`.

Message fields now include:

| Field | Type | Notes |
| --- | --- | --- |
| `name` | string | Non-empty. |
| `semantic_key` | string | Join key. |
| `direction` | `provide` / `consume` | Role in the handshake. |
| `idempotent` | boolean | Strict JSON boolean; `1` is rejected. |
| `side_effects` | `none` / `read` / `write` / `append` | Mutation class. |
| `description` | string | Optional human description. |
| `side_effect_scopes` | array of scopes | Non-empty for `write`/`append`, empty for `none`; `read` may be empty. |
| `failure_semantics` | `retryable` / `terminal` / `partial` | Retry contract. |
| `timing` | object | `expected_max_seconds`, `min_response_seconds`. |
| `preconditions` | array of expressions | Safe AST expressions. |
| `postconditions` | array of expressions | Safe AST expressions. |
| `parameters` | array of objects | `name`, `type`, `required`, `nullable`, `description`, optional `enum`. |

`(direction, semantic_key)` must be unique. Every issue carries a JSON Pointer.

### Resource selector algebra

Since V3, the checker no longer calls `startswith` on scope strings. Each scope is parsed into a
`ResourceSelector` by `agent_contract.scopes`:

- `order` selects `order` and all descendants (`order.item`, `order.item.x`).
- `order.item` selects that subtree.
- `order.*` matches one additional segment at that position and, like every
  selector, covers descendants of the matched prefix.
- `order.**` matches zero or more additional segments.

Intersection is computed structurally:

| Left | Right | Overlap |
| --- | --- | --- |
| `order` | `order` | yes |
| `order` | `order.item` | yes |
| `order` | `orders` | no |
| `order.*` | `order.item` | yes |
| `order.*` | `orders` | no |
| `order.**` | `order.item.extra` | yes |
| `order.item` | `order.other` | no |

## Safe expression language

Conditions use a deliberately small subset of Python syntax, parsed with
`ast.parse(..., mode="eval")` and executed by a hand-written tree walker. There
is **no `eval`, `exec`, `compile`, import, call, lambda, comprehension or
attribute write**.

Supported:

```python
order.status == "pending"
order.amount > 0 and refund.amount <= order.amount
status in ["pending", "paid"]
user.role is not None
not (retry_count >= 3)
(price * quantity) <= budget
items[0].sku == "A"
present(order.cancelled) and not order.cancelled
```

Security rules:

| Rule | Limit |
| --- | --- |
| Source length | 512 characters |
| AST nodes | 200 |
| Nesting depth | 24 |
| Allowed nodes | constants, names, attributes, subscripts, lists/tuples, arithmetic (`+ - * / %`), unary `+ - not`, boolean `and/or`, comparisons, `in/not in`, `is/is not`, and the single call form `present(<field>)` |
| Rejected | all other calls, lambdas, imports, comprehensions, f-strings, dict/set literals, slices, dunder names, private attributes (`x._y`), bytes/complex/non-finite constants |

Missing payload fields **fail closed**. Reading an absent field raises
`UndefinedFieldError`; the guard maps this to a `missing_field` violation and
blocks the request. This is true for negation as well: `not order.cancelled`
is blocked when `order` is absent, not silently true.

Use `present(x)` to make optionality explicit. It is the only allowed function
call, returns false for a missing field, and returns true for a field whose
value is `null`:

```python
present(order.cancelled) and not order.cancelled
not present(order.cancelled) or not order.cancelled
```

`is None` only matches an explicit `null`; `is not None` is false for a missing
field. Booleans and integers are distinct JSON values: `True == 1` is false,
and `1 in [True]` is false, consistently in both the runtime evaluator and the
formal solver.

Invalid expressions are schema errors (`code: "expression"`) with a JSON
Pointer, so a bad precondition can never reach the runtime guard.

## Formal contradiction detection

`agent_contract.formal` converts each condition to **DNF** (disjunctive normal
form) and checks satisfiability with a small domain solver:

- equality / inequality and `is None` / `is not None`
- ordered bounds (`<`, `<=`, `>`, `>=`), including strict boundary equality
- membership (`in` / `not in`), finite-domain exhaustion
- truthiness (`flag` / `not flag`)
- variable-to-variable opposites (`x <= y` vs `x > y`)
- boolean `and` / `or` / `not` via DNF, with a conservative branch cap

For every matched message pair, it compares:

1. provider `preconditions` vs consumer `preconditions`
2. provider `preconditions` vs consumer `postconditions` ← classic handshake bug
3. provider `postconditions` vs consumer `postconditions`

The second comparison catches:

```text
provider requires: order.status == 'pending'
consumer promises: order.status == 'paid'
=> logical_contradiction
```

The checker is **sound, not complete**, and it is honest about the gap.
Unsupported constructs (arithmetic inside a comparison, `present()`, chained
comparisons, branch-cap overflow) are never silently treated as compatible:

- an `unverified_condition` **error** is emitted with a JSON Pointer;
- the `check --json` report contains an explicit
  `unverified_conditions` array;
- human output prints an `unverified conditions: N` section;
- the process exits `1`, so CI cannot go green on an incomplete proof.
  `--no-fail-on-unverified` downgrades this to a warning for exploratory use.

Example:

```text
provider precondition:  price * quantity <= budget
consumer postcondition: price * quantity > 999999

unverified conditions: 2
  - provider preconditions: price * quantity <= budget
  - consumer postconditions: price * quantity > 999999
result: INCOMPATIBLE (2 error(s), 0 warning(s), exit 1)
```

The result is `INCOMPATIBLE` because an unverified condition is not a pass: an
unknown cannot be treated as safe in a CI gate.

Library API:

```python
from agent_contract.formal import (
    analyze_conditions,
    assert_consistent,
    find_contradictions,
    find_formal_analysis,
    find_unverified_conditions,
    conditions_contradict,
    LogicalContradictionError,
)

conditions_contradict("status == 'A'", "status == 'B'")  # True
analyze_conditions("price * quantity <= budget", "x == 1").status
# 'unsupported'
analysis = find_formal_analysis(provider, consumer, match)
analysis.contradictions, analysis.unverified
```

`assert_consistent(provider, consumer, match)` raises
`LogicalContradictionError` with all `Contradiction` records. The CLI reports
the same records as `logical_contradiction` error findings and exits `1`.

## Runtime enforcement

`ContractGuard` is provider-side middleware. `wrap()` enforces the full
request/response contract:

1. preconditions against the request payload (before the handler);
2. idempotency-key lookup (a duplicate `request_id` returns the cached result);
3. handler execution under `timing.expected_max_seconds`;
4. postconditions against the response payload;
5. observed side effects against the declared `side_effects`.

A violation raises `RuntimeViolation`; response violations are raised after the
handler has run, so the caller never receives a non-compliant response.

```python
from agent_contract.interceptor import (
    ContractGuard,
    HandlerTimeoutError,
    RuntimeViolation,
)

guard = ContractGuard(
    provider_contract,
    # optional: teach the guard what the handler actually did
    side_effects_extractor=lambda result: result.get("observed_side_effects"),
)
guarded = guard.wrap(handler, "order.create")

try:
    guarded({"order": {"status": "pending"}})
except RuntimeViolation as violation:
    print(violation.code)  # missing_field / postcondition_failed / ...
    print(violation.expression)  # offending condition, when applicable
    print(violation.traceparent)  # W3C context for propagation
```

If the handler returns a mapping with an `observed_side_effects` (or
`side_effects`) key, the guard uses it even without a custom extractor. This is
a convention; arbitrary Python handlers must report their observed effect
explicitly.

Violation codes:

| Code | Cause |
| --- | --- |
| `unknown_operation` | Provider does not expose the semantic key. |
| `consumer_mismatch` | Optional consumer does not declare the key. |
| `payload_not_object` | Request payload is not a mapping. |
| `missing_field` | A condition read a field absent from request/response. |
| `precondition_failed` | Precondition false or evaluation error. |
| `postcondition_failed` | Response postcondition false or evaluation error. |
| `invalid_response` | Postconditions exist but response is not a mapping. |
| `side_effect_mismatch` | Declared and observed side effects differ. |
| `invalid_side_effects` | Observed effect is not `none/read/write/append`. |
| `timeout` | `HandlerTimeoutError`, carrying `retryable` from `failure_semantics`. |

### Idempotency keys

`wrap()` extracts a non-empty string `request_id` from the payload by default
(configurable with `request_id_key`). A duplicate request id returns the cached
successful result without invoking the handler again. Cache hits are counted in
`guard.cache_hits`; use `clear_idempotency_cache()` to reset. The cache is
in-memory and bounded by `idempotency_cache_size` (default 1024).

### Timeouts and failure semantics

If `terms.timing.expected_max_seconds` is set, the handler runs in a daemon
worker thread and `join(timeout)` enforces the budget. On timeout the guard
raises `HandlerTimeoutError`:

- `.retryable` is `True` when `failure_semantics == "retryable"`, so an upper
  layer may retry under its own policy;
- terminal/partial semantics produce `.retryable == False` and should be
  treated as blocked;
- the worker thread cannot be forcibly killed by Python; document that a timed
  out handler may still finish in the background (and any already-performed
  side effects cannot be rolled back).

Every guard call produces spans named `agent_contract.runtime.guard`,
`agent_contract.runtime.handler` and `agent_contract.runtime.guard_response`
(`kind=server`), with `runtime.violation` events on failure.

## Observability

`agent_contract.observability.Tracer` creates W3C Trace Context:

```text
traceparent: 00-<32 hex trace-id>-<16 hex span-id>-01
```

and exports OTLP/JSON:

```json
{
  "resourceSpans": [{
    "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "agent-contract"}}]},
    "scopeSpans": [{
      "scope": {"name": "agent_contract", "version": "4.1.0"},
      "spans": [{
        "traceId": "...",
        "spanId": "...",
        "parentSpanId": "",
        "name": "agent_contract.check",
        "kind": 1,
        "startTimeUnixNano": "...",
        "endTimeUnixNano": "...",
        "attributes": [],
        "events": [],
        "status": {"code": 1, "message": ""}
      }]
    }]
  }]
}
```

The CLI adds a `trace` object to `validate`, `check` and `adapt-mcp` JSON
reports and accepts `--trace-out <path>` on those commands (`explain` is a pure
documentation lookup and has no trace span):

```console
$ agent-contract check provider.json consumer.json --json --trace-out trace.json
```

The API also supports continuing an incoming trace:

```python
tracer = Tracer(incoming_traceparent="00-...-...-01")
with tracer.span("downstream.call", kind="client") as span:
    ...
```

## Compatibility rules

All compatibility findings are errors; coverage gaps are warnings. They run in
this order.

| # | Rule | Severity | Trigger |
| --- | --- | --- | --- |
| 1 | `idempotency_conflict` | error | `provider.idempotent != consumer.idempotent` |
| 2 | `parameter_contract_mismatch` | error | Missing parameters, required/nullability differences, incompatible types, or non-subset enums |
| 3 | `side_effect_overlap` | error | One side `read`, other `write`/`append`, selectors intersect |
| 4 | `failure_semantics_mismatch` | error | One side `retryable`, other `terminal` |
| 5 | `timeout_assumption_conflict` | error | `consumer.expected_max_seconds < provider.min_response_seconds` |
| 6 | `no_matched_messages` | error | The matched set is empty; the handshake cannot route any operation |
| 7 | `unverified_condition` | error by default | A condition pair is outside the formal solver; `--no-fail-on-unverified` downgrades to warning |
| 8 | `logical_contradiction` | error | Proven unsatisfiable condition pair across the handshake |

### Unmatched messages are errors by default

`check --strict-unmatched` is enabled by default. Every declared provider
`provide` / consumer `consume` message without a counterpart becomes an
`unmatched_message` **error**, and therefore exit `1`.

`--no-strict-unmatched` downgrades unmatched messages to warnings (exit `0`),
but **zero matched messages is always an error**, independent of the flag:

```text
matched messages: 0
errors:
  - [error] no_matched_messages: ...
  - [error] unmatched_message: ...
result: INCOMPATIBLE (..., exit 1)
```

Use `agent-contract explain <rule>` for rationale and detection details.

## CLI reference

```text
agent-contract validate <file> [--json] [--trace-out <path>]
agent-contract check <provider> <consumer> [--json] [--trace-out <path>]
                       [--strict-unmatched | --no-strict-unmatched]
                       [--fail-on-unverified | --no-fail-on-unverified]
agent-contract explain <rule> [--json]
agent-contract adapt-mcp <file> [--json] [--emit-contract]
                         [--direction provide|consume]
                         [--name NAME] [--version VERSION]
                         [--description TEXT] [--trace-out <path>]
```

### Exit codes

| Exit | `validate` | `check` | `explain` | `adapt-mcp` |
| --- | --- | --- | --- | --- |
| `0` | Valid | Compatible / warnings only | Known rule | Adapted |
| `1` | — | Error findings | — | — |
| `2` | Schema/file error | Load/schema error | Unknown rule | MCP/load/schema error |

Argparse usage errors also exit `2`. Unmatched messages are errors unless
`--no-strict-unmatched` is passed; zero matched messages always exits `1`.
Formal-coverage gaps are errors unless `--no-fail-on-unverified` is passed.

### JSON problem shape

All findings use:

```json
{
  "rule": "logical_contradiction",
  "severity": "error",
  "semantic_key": "order.create",
  "message": "...",
  "locations": [
    {"contract": "provider", "pointer": "/messages/0/preconditions/0"},
    {"contract": "consumer", "pointer": "/messages/0/postconditions/0"}
  ],
  "details": {}
}
```

`schema` and `load` problems use the same shape with `rule: "schema"` /
`rule: "load"`; `details.code` carries the precise error code. `check` reports
also include `unverified_conditions`, an array of
`{semantic_key, side, phase, expression, pointer, reason}`. Every report also
contains `tool`, `command`, `schema_version`, `status`, `exit_code`, and (from
the CLI) `trace`.

## Examples

| Directory | Demonstrates | Exit |
| --- | --- | --- |
| `examples/compatible/` | Fully compatible pair | `0` |
| `examples/conflict/` | One message per original rule | `1` |
| `examples/type_error/` | Invalid boolean type + JSON Pointer | `2` |
| `examples/logical_conflict/` | Provider precondition vs consumer postcondition contradiction | `1` |
| `examples/unverified/` | Arithmetic conditions outside the solver; CI gate fails | `1` (use `--no-fail-on-unverified` for `0`) |
| `examples/mcp/weather-server.json` | MCP server manifest adaptation | `0` |

## Demo transcript

```console
$ agent-contract check examples/conflict/provider.json examples/conflict/consumer.json
agent-contract check
provider: ... -> order-service@1.0.0 (sha256:ec7a96...)
consumer: ... -> checkout-agent@2.0.0 (sha256:a9c482...)
matched messages: 4
  - inventory.reserve: ReserveInventory -> ReserveInventory
  - order.create: CreateOrder -> CreateOrder
  - payment.capture: CapturePayment -> CapturePayment
  - shipping.quote: QuoteShipping -> QuoteShipping
errors:
  - [error] idempotency_conflict: ...
  - [error] side_effect_overlap: ...
  - [error] failure_semantics_mismatch: ...
  - [error] timeout_assumption_conflict: ...
result: INCOMPATIBLE (4 error(s), 0 warning(s), exit 1)
trace: 00-064c5a0d03b6a9032aab3f63821af002-d1258cad5a066400-01

$ agent-contract check examples/compatible/provider.json examples/compatible/consumer.json
...
result: COMPATIBLE (0 error(s), 0 warning(s), exit 0)

$ agent-contract check examples/type_error/provider.json examples/type_error/consumer.json
...
  - [error] schema: expected boolean, got string
      at consumer: /messages/0/idempotent
result: ERROR (1 error(s), 0 warning(s), exit 2)

$ agent-contract check examples/logical_conflict/provider.json examples/logical_conflict/consumer.json
...
  - [error] logical_contradiction: provider preconditions
      "order.status == 'pending'" conflicts with consumer postconditions
      "order.status == 'paid'"
      at provider: /messages/0/preconditions/0
      at consumer: /messages/0/postconditions/0
result: INCOMPATIBLE (1 error(s), 0 warning(s), exit 1)

$ agent-contract check examples/unverified/provider.json examples/unverified/consumer.json
...
unverified conditions: 2
  - provider preconditions: price * quantity <= budget (...)
  - consumer postconditions: price * quantity > 999999 (...)
errors:
  - [error] unverified_condition: ...
result: INCOMPATIBLE (2 error(s), 0 warning(s), exit 1)

$ agent-contract adapt-mcp examples/mcp/weather-server.json
ADAPTED  examples/mcp/weather-server.json
  contract: weather-mcp@1.2.0
  tools: 2
  - get_weather (get_weather): side_effects=read, idempotent=True, params=[city, days]
  - alert.create (create_alert): side_effects=write, idempotent=False, params=[city, severity]
trace: 00-31dd29325c9ebbc292612d34d1fbbdd4-567bf942410a5289-01
result: OK (exit 0)
```

## Development

```console
$ python -m pip install -e .
$ python -m pip install pytest pytest-cov ruff mypy
$ python -m pytest --cov=agent_contract --cov-report=term-missing
$ python -m ruff check .
$ python -m ruff format --check .
$ python -m mypy src
```

Current verification:

- **319 tests**, **97.32%** statement + branch coverage of `agent_contract`
- `ruff check .` clean
- `mypy src` clean (16 source files)
- Demo exits: conflict `1`, compatible `0`, type_error `2`, logical `1`,
  unverified `1` (2 unverified errors; `--no-fail-on-unverified` -> `0`),
  MCP adapt `0`
- CI: `.github/workflows/ci.yml` matrix over Python 3.10/3.11/3.12 and
  Ubuntu/Windows/macOS

## Project layout

```text
agent-contract/
├── .gitattributes
├── .gitignore
├── .github/workflows/ci.yml
├── LICENSE
├── pyproject.toml
├── README.md
├── examples/
│   ├── compatible/{provider,consumer}.json
│   ├── conflict/{provider,consumer}.json
│   ├── logical_conflict/{provider,consumer}.json
│   ├── mcp/weather-server.json
│   ├── type_error/{provider,consumer}.json
│   └── unverified/{provider,consumer}.json
├── src/agent_contract/
│   ├── __init__.py
│   ├── __main__.py
│   ├── cli.py
│   ├── loader.py
│   ├── matching.py
│   ├── model.py
│   ├── report.py
│   ├── rules.py
│   ├── schema.py
│   ├── expressions.py
│   ├── formal.py
│   ├── interceptor.py
│   ├── observability.py
│   ├── scopes.py
│   └── adapters/
│       ├── __init__.py
│       └── mcp.py
└── tests/
    ├── conftest.py
    ├── test_adapters_mcp.py
    ├── test_cli.py
    ├── test_examples.py
    ├── test_expressions.py
    ├── test_formal.py
    ├── test_interceptor.py
    ├── test_loader.py
    ├── test_matching.py
    ├── test_model.py
    ├── test_observability.py
    ├── test_report.py
    ├── test_rules.py
    ├── test_schema.py
    └── test_scopes.py
```

## Design notes and limits

- **Safe by construction.** The expression evaluator never calls Python's
  `eval`/`exec`; it walks validated AST nodes and only reads mappings/sequences.
- **Sound but incomplete formal checker, with explicit coverage.** Only
  provable contradictions are errors. Arithmetic/chained comparisons and
  `present()` inside conditions are reported as `unverified_condition`
  warnings; they are not silently skipped.
- **Phase-agnostic comparison.** Pre-vs-post contradictions are reported when
  the same variable is constrained incompatibly; temporal semantics are not
  modeled in schema `0.1`.
- **MCP inference is conservative.** Unknown tools default to mutating,
  non-idempotent, terminal semantics unless annotations or
  `x-mcp-annotations` say otherwise.
- **Fail-closed runtime.** Missing fields raise `UndefinedFieldError`; use
  `present(x)` for optional fields. Response postconditions and observed side
  effects are checked in `wrap()`. A postcondition violation happens after the
  handler ran, so side effects already performed cannot be automatically rolled
  back.
- **Wildcard scopes.** `*` and `**` are selector syntax, not literal resource
  names.
- **Programmatic contracts bypass schema.** `MessageSpec`/`AgentContract` can be
  constructed directly; invalid selectors are then treated as non-overlapping
  rather than raising. Run `parse_contract`/`load_contract` for untrusted input.
- **Traces are in-memory.** Export with `--trace-out` or `Tracer.export()`;
  there is no background exporter or network dependency.
- **No runtime network bridge.** `ContractGuard` is an in-process middleware;
  the transport remains the agent framework's responsibility.

## License

Apache License 2.0. See [LICENSE](LICENSE).

## CI

GitHub Actions runs pytest, coverage, ruff lint/format, and mypy on Python
3.10, 3.11 and 3.12 across Ubuntu, Windows and macOS. See
[.github/workflows/ci.yml](.github/workflows/ci.yml).

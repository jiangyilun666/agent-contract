# agent-contract

**Static semantic contract checking for agent-to-agent connections.**

`agent-contract` checks, *before* two agents are wired together, whether their
declared semantics actually fit: idempotency, side-effect boundaries, failure
semantics and timeout assumptions. If they do not fit, it refuses the
connection with a precise JSON Pointer into the offending contract.

An agent connection is not just an operation name. Two agents can agree that
they both expose `order.create` while disagreeing about whether it is safe to
retry, whether it writes or only reads `order`, whether a failure is terminal,
or how long a response may take. This tool makes those assumptions explicit in
JSON and checks them statically.

- **Package:** `agent_contract`
- **CLI:** `agent-contract`
- **Schema version:** `0.1`
- **Python:** 3.10+
- **Runtime dependencies:** none (standard library only)

## Hard boundaries

This MVP deliberately does **not** do the following:

| Boundary | Behaviour |
| --- | --- |
| Zero runtime dependencies | Only `argparse`, `json`, `dataclasses`, `hashlib`, `pathlib`, `re`, `typing` and friends are imported. No `pydantic`, no `jsonschema`, no network client. |
| JSON only | Contracts are JSON documents using `schema_version` `"0.1"`. YAML/TOML are out of scope. |
| No runtime bridging | This is a static checker. It never calls, proxies, or supervises another agent. |
| No networking | No requests, sockets, HTTP, DNS. Files on disk are the only input. |
| No UI | Terminal and JSON output only. |
| No code generation | It does not generate clients, servers, stubs, or schemas. |

## Install

```console
$ python -m pip install -e .
$ agent-contract --version
agent-contract 0.1.0
```

Without installing, the same CLI is available as a module:

```console
$ PYTHONPATH=src python -m agent_contract --version
```

## Quick start

```console
$ agent-contract validate examples/compatible/provider.json
$ agent-contract check examples/compatible/provider.json examples/compatible/consumer.json
$ agent-contract check examples/conflict/provider.json examples/conflict/consumer.json
$ agent-contract check examples/type_error/provider.json examples/type_error/consumer.json
$ agent-contract explain idempotency_conflict
```

`check <provider> <consumer>` takes the **provider first** and the **consumer
second**. The provider contributes its `provide` messages; the consumer
contributes its `consume` messages.

## Contract format

```json
{
  "schema_version": "0.1",
  "name": "order-service",
  "version": "1.0.0",
  "description": "Authoritative order state provider.",
  "messages": [
    {
      "name": "CreateOrder",
      "semantic_key": "order.create",
      "direction": "provide",
      "idempotent": true,
      "side_effects": "write",
      "side_effect_scopes": ["order"],
      "failure_semantics": "retryable",
      "timing": {
        "expected_max_seconds": 5,
        "min_response_seconds": 1
      },
      "preconditions": ["caller is authenticated"],
      "postconditions": ["exactly one order exists"]
    }
  ]
}
```

### Top-level fields

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `schema_version` | string | yes | Must be exactly `"0.1"`. |
| `name` | string | yes | Non-empty. |
| `version` | string | yes | Non-empty. |
| `description` | string | no | Defaults to `""`. |
| `messages` | array | yes | May be empty; each item must be an object. |
| `x-*` | any | no | Extension fields are allowed at every level. |

Unknown fields are rejected at every level unless their name starts with
`x-`. This is intentional: a typo such as `side_effect_scope` must not silently
become a weaker contract.

### Message fields

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `name` | string | yes | Non-empty human-readable name. |
| `semantic_key` | string | yes | Non-empty join key. |
| `direction` | string | yes | `provide` or `consume`. |
| `idempotent` | boolean | yes | A real JSON boolean; `1`/`"true"` are rejected. |
| `side_effects` | string | yes | `none`, `read`, `write` or `append`. |
| `side_effect_scopes` | array of strings | no | Dotted resource names. Must be non-empty for `write`/`append` and empty for `none`; `read` may be empty. |
| `failure_semantics` | string | yes | `retryable`, `terminal` or `partial`. |
| `timing` | object | no | Defaults to both values `null`. |
| `preconditions` | array of strings | no | Documentation for now; validated as a string array. |
| `postconditions` | array of strings | no | Documentation for now; validated as a string array. |

### Timing fields

| Field | Type | Meaning |
| --- | --- | --- |
| `expected_max_seconds` | integer ≥ 0 or null | How long the consumer is willing to wait. |
| `min_response_seconds` | integer ≥ 0 or null | Provider's declared lower bound before it can answer. |

### Uniqueness and pointers

Within one contract, `(direction, semantic_key)` must be unique. The same
`semantic_key` may appear once as `provide` and once as `consume`.

Every schema error carries an explicit JSON Pointer, for example
`/messages/0/idempotent` or `/messages/0/timing/min_response_seconds`. Keys
containing `~` or `/` are RFC 6901-escaped (`~0`, `~1`).

The loader additionally rejects duplicate JSON object keys
(`duplicate_key`) and strings that cannot be encoded as UTF-8, such as an
unpaired surrogate escape (`encoding`). A contract cannot silently last-win a
duplicate field or crash the report renderer.

## Semantics

### `semantic_key`

The join key between a provider and a consumer. Only a provider's `provide`
message and a consumer's `consume` message with the same key are compared.

Keys present on only one side are reported as `unmatched_message` **warnings**.
They do not fail `check` (exit 0), because an agent may legitimately expose or
consume extra operations. CI should still surface warnings: a typo in a
`semantic_key` silently turns a real pair into two unmatched messages.

Only a provider's `provide` messages and a consumer's `consume` messages
participate. If the roles are swapped (provider declares `consume`, consumer
declares `provide`), those messages are ignored by matching; confirm the
argument order and `direction` values when no matched messages appear.

### `idempotent`

`true` means repeating the same semantic operation is safe and must not create
an additional effect. `false` means a repeat may create another effect.

Rule 1 fails when the provider and consumer disagree.

### `side_effects` and `side_effect_scopes`

- `none`: no resource effect. Scopes must be empty.
- `read`: reads the scopes. Reading a resource that the other side writes is a
  contradiction.
- `write`, `append`: mutates the scopes. At least one scope is required.

Scopes are dotted hierarchical names such as `order`, `order.item`, or
`a.b.c`. Overlap is defined by exact equality or a dot-boundary prefix:

| Left | Right | Overlap? |
| --- | --- | --- |
| `order` | `order` | yes (equal) |
| `order` | `order.item` | yes (prefix) |
| `order.item` | `order` | yes (prefix) |
| `order` | `orders` | no (no dot boundary) |
| `order.item` | `order.other` | no |
| `a.b.c` | `a.b` | yes (prefix) |

Rule 2 fails when one side is `read`, the other is `write`/`append`, and at
least one provider scope overlaps at least one consumer scope.

Write/write, read/read and non-overlapping scopes are not rule 2 errors.

### `failure_semantics`

- `retryable`: the caller may retry after the failure.
- `terminal`: a retry is not appropriate; the failure is permanent.
- `partial`: some effect may already have happened; used as documentation in
  schema 0.1 and neutral for rule 3.

Rule 3 fails only for the pair `retryable` vs `terminal` (in either
direction). Two `partial` values, or `partial` vs either other value, are not
rule 3 errors in this MVP.

### `timing`

Rule 4 fails when the consumer's patience is strictly shorter than the
provider's declared minimum:

```
consumer.expected_max_seconds < provider.min_response_seconds
```

Equality is fine. If either value is `null`/absent, the rule produces no
finding: an unknown assumption is not treated as a conflict.

## Rule engine

Rules run in this fixed order. All four rules produce `error` findings.

| # | Rule id | Trigger |
| --- | --- | --- |
| 1 | `idempotency_conflict` | `provider.idempotent != consumer.idempotent` |
| 2 | `side_effect_overlap` | One side `read`, the other `write`/`append`, overlapping scopes |
| 3 | `failure_semantics_mismatch` | One side `retryable`, the other `terminal` |
| 4 | `timeout_assumption_conflict` | `consumer.expected_max_seconds < provider.min_response_seconds` |

Findings are emitted rule-major, then by ascending `semantic_key`. Unmatched
warnings are appended after all rule findings. Output is deterministic.

Use `agent-contract explain <rule>` for the rationale and detection logic of a
single rule. The same content is available under `--json`.

## CLI reference

```
agent-contract validate <file> [--json]
agent-contract check <provider> <consumer> [--json]
agent-contract explain <rule> [--json]
```

### Exit codes

| Exit | `validate` | `check` | `explain` |
| --- | --- | --- | --- |
| `0` | Schema valid | Compatible, or only warnings | Known rule |
| `1` | — | At least one error finding (incompatible) | — |
| `2` | Schema invalid, unreadable file, bad JSON | Load or schema error on either side | Unknown rule |

Argparse usage errors (missing arguments, unknown subcommand) also exit `2`.

Human-readable reports go to stdout. `--json` replaces the human report with
one JSON document on stdout; the process exit code is unchanged and is also
mirrored in the report's `exit_code` field.

### JSON reports

All successful JSON reports start with:

```json
{
  "tool": "agent-contract",
  "command": "validate",
  "schema_version": "0.1",
  "status": "...",
  "exit_code": 0
}
```

Every problem (rule finding, schema error, load error, unmatched warning) uses
the same shape:

```json
{
  "rule": "idempotency_conflict",
  "severity": "error",
  "semantic_key": "order.create",
  "message": "idempotency mismatch on 'order.create': provider.idempotent=True, consumer.idempotent=False",
  "locations": [
    {"contract": "provider", "pointer": "/messages/0/idempotent"},
    {"contract": "consumer", "pointer": "/messages/0/idempotent"}
  ],
  "details": {"provider": true, "consumer": false}
}
```

`rule` is a rule id for compatibility findings, `"schema"` for schema issues,
`"load"` for unreadable/parsing errors, or `"unmatched_message"` for warnings.
`locations` carries JSON Pointers into the named side (`provider`, `consumer`,
or `""` for a single-file `validate` report).

#### `validate` report

```json
{
  "tool": "agent-contract",
  "command": "validate",
  "schema_version": "0.1",
  "target": "examples/type_error/consumer.json",
  "status": "invalid",
  "valid": false,
  "exit_code": 2,
  "contract": null,
  "errors": [
    {
      "rule": "schema",
      "severity": "error",
      "semantic_key": null,
      "message": "expected boolean, got string",
      "locations": [
        {"contract": "", "pointer": "/messages/0/idempotent"}
      ],
      "details": {"code": "type"}
    }
  ],
  "warnings": []
}
```

When valid, `status` is `"valid"`, `valid` is `true`, `exit_code` is `0`, and
`contract` contains:

```json
{
  "name": "order-service",
  "version": "1.0.0",
  "description": "Authoritative order state provider.",
  "source_ref": "examples/compatible/provider.json",
  "digest": "sha256:...",
  "message_count": 2,
  "provides": ["order.create", "order.get"],
  "consumes": []
}
```

A file that cannot be read or parsed yields `status: "error"` with a single
`rule: "load"` problem.

#### `check` report

`check` adds:

| Field | Meaning |
| --- | --- |
| `provider` / `consumer` | Contract summaries (or `null` when that side failed). |
| `inputs` | The two paths exactly as passed on the command line. |
| `matched` | List of `{semantic_key, provider_side, provider_message, consumer_message}`. |
| `unmatched` | `{provider: [{semantic_key, message}], consumer: [...]}`. |
| `errors` | Error findings (empty when compatible). |
| `warnings` | Warning findings. |
| `status` | `"compatible"`, `"incompatible"`, or `"error"` (load/schema failure). |
| `compatible` | `true`, `false`, or `null` when status is `"error"`. |

Warnings only still produce `status: "compatible"`, `compatible: true`,
`exit_code: 0`.

#### `explain` report

```json
{
  "tool": "agent-contract",
  "command": "explain",
  "schema_version": "0.1",
  "rule": "timeout_assumption_conflict",
  "status": "ok",
  "exit_code": 0,
  "explanation": {
    "id": "timeout_assumption_conflict",
    "title": "Timeout budget below provider minimum",
    "severity": "error",
    "summary": "The consumer's patience is shorter than the provider's declared minimum response time.",
    "rationale": "The consumer will abandon the call before the provider can answer, producing false failures, retries and duplicated load.",
    "detection": "When both values are present: consumer.timing.expected_max_seconds < provider.timing.min_response_seconds is an error.",
    "example": "consumer expected_max_seconds=1 vs provider min_response_seconds=2 -> timeout_assumption_conflict"
  },
  "error": null
}
```

An unknown rule returns `status: "error"`, exit code `2`, `explanation: null`,
and an `error` problem whose `details.available_rules` lists the known ids.

## Examples

| Directory | Demonstrates | `check` exit |
| --- | --- | --- |
| `examples/compatible/` | Fully compatible provider/consumer pair. | `0` |
| `examples/conflict/` | One message per rule; all four errors. | `1` |
| `examples/type_error/` | `"idempotent": "yes"` is rejected with a JSON Pointer. | `2` |

## Demo terminal transcript

```console
$ agent-contract check examples/conflict/provider.json examples/conflict/consumer.json
agent-contract check
provider: examples/conflict/provider.json -> order-service@1.0.0 (sha256:ec7a96f434d419e920f541189180739167ab14d8a4e078b6b5a186c84219706a)
consumer: examples/conflict/consumer.json -> checkout-agent@2.0.0 (sha256:a9c4827d7a0c3ef3a54de7fb52a01571421531c925e299dbd20c97d22cf55820)
matched messages: 4
  - inventory.reserve: ReserveInventory -> ReserveInventory
  - order.create: CreateOrder -> CreateOrder
  - payment.capture: CapturePayment -> CapturePayment
  - shipping.quote: QuoteShipping -> QuoteShipping
errors:
  - [error] idempotency_conflict: idempotency mismatch on 'order.create': provider.idempotent=True, consumer.idempotent=False
      at provider: /messages/0/idempotent
      at consumer: /messages/0/idempotent
  - [error] side_effect_overlap: side_effect scope overlap on 'inventory.reserve': provider read ['inventory'] vs consumer write ['inventory.item']
      at provider: /messages/1/side_effect_scopes
      at consumer: /messages/1/side_effect_scopes
  - [error] failure_semantics_mismatch: failure_semantics mismatch on 'payment.capture': provider=retryable, consumer=terminal
      at provider: /messages/2/failure_semantics
      at consumer: /messages/2/failure_semantics
  - [error] timeout_assumption_conflict: timeout assumption conflict on 'shipping.quote': consumer accepts at most 1s but provider needs at least 2s
      at provider: /messages/3/timing/min_response_seconds
      at consumer: /messages/3/timing/expected_max_seconds
result: INCOMPATIBLE (4 error(s), 0 warning(s), exit 1)

$ agent-contract check examples/compatible/provider.json examples/compatible/consumer.json
agent-contract check
provider: examples/compatible/provider.json -> order-service@1.0.0 (sha256:0eab74dd11493f6320da27e74ef9151043bd9d14f76ad09bd914b64b41e8837a)
consumer: examples/compatible/consumer.json -> checkout-agent@2.0.0 (sha256:8043ed996d349f8fe384268eb2f5624cab436fb7b854f7af829a9ed4e7b89370)
matched messages: 2
  - order.create: CreateOrder -> CreateOrder
  - order.get: GetOrder -> GetOrder
result: COMPATIBLE (0 error(s), 0 warning(s), exit 0)

$ agent-contract check examples/type_error/provider.json examples/type_error/consumer.json
agent-contract check
provider: examples/type_error/provider.json -> order-service@1.0.0 (sha256:cf1a8dd09644ef82df0f5e83822bd959eb476f9e689cc6931e52d349bf7ae2f9)
consumer: examples/type_error/consumer.json -> unavailable
matched messages: 0
errors:
  - [error] schema: expected boolean, got string
      at consumer: /messages/0/idempotent
result: ERROR (1 error(s), 0 warning(s), exit 2)
```

## Development

```console
$ python -m pip install -e .
$ python -m pip install pytest pytest-cov ruff
$ python -m pytest --cov=agent_contract --cov-report=term-missing
$ python -m ruff check .
$ python -m ruff format --check .
```

The MVP suite has **102 tests** and **100% statement + branch coverage** of the
`agent_contract` package. Tests cover the hierarchy boundary explicitly:
`order` overlaps `order.item`, while `order` does not overlap `orders`.

### Project layout

```
agent-contract/
├── pyproject.toml
├── README.md
├── examples/
│   ├── compatible/{provider,consumer}.json
│   ├── conflict/{provider,consumer}.json
│   └── type_error/{provider,consumer}.json
├── src/agent_contract/
│   ├── __init__.py
│   ├── __main__.py
│   ├── cli.py
│   ├── loader.py
│   ├── matching.py
│   ├── model.py
│   ├── report.py
│   ├── rules.py
│   └── schema.py
└── tests/
    ├── conftest.py
    ├── test_cli.py
    ├── test_examples.py
    ├── test_loader.py
    ├── test_matching.py
    ├── test_model.py
    ├── test_report.py
    ├── test_rules.py
    └── test_schema.py
```

## Design notes

- **Frozen model.** `AgentContract`, `MessageSpec`, `TimingAssumption` and
  `MatchedMessagePair` are frozen dataclasses. `provides` and `consumes` are
  derived indexes computed once in `AgentContract.__post_init__` and sorted by
  `semantic_key`.
- **Digest.** `digest` is `sha256:` plus the SHA-256 of canonical JSON
  (`sort_keys=True`, compact separators, UTF-8). Reformatted files keep the
  same digest; message order and `x-*` extensions are part of the identity.
- **No partial contracts.** If any schema issue exists, `parse_contract`
  returns `None` plus *all* issues. A caller never sees a half-valid contract.
- **Strict booleans.** Python's `bool` is a subclass of `int`; the schema
  checks `isinstance(value, bool)` explicitly so `"idempotent": 1` is rejected.
- **Deterministic output.** Rule-major findings, sorted matches and sorted
  unmatched keys make CLI output and JSON reports stable for diffing.
- **No dynamic evaluation.** Contract files are data. Nothing is executed,
  imported, or fetched.

## Limitations

- The join key is `semantic_key` only; version ranges and capability
  negotiation are out of scope.
- `preconditions`/`postconditions` are validated strings, not executable
  logical predicates, and are never compared across contracts.
- `partial` failure semantics is neutral in schema 0.1; no rule currently
  errors on it.
- Unmatched messages are warnings, by design. A future strict mode may make
  them errors.
- Only JSON schema `0.1` is supported; there is no migration layer.
- Static checking cannot prove runtime behaviour. It rejects contracts whose
  *declared* assumptions contradict each other.

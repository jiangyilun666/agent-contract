"""Runtime enforcement middleware for agent-to-agent calls.

``ContractGuard`` sits between the caller and the provider handler.  Before a
handler runs, it evaluates the provider message's preconditions against the
request payload.  A failed or invalid precondition raises ``RuntimeViolation``
and the handler is never invoked.  Every decision is recorded as an OTel span.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, TypeVar

from .expressions import EvaluationError, ExpressionError, SafeExpression
from .model import AgentContract, MessageSpec
from .observability import Span, Tracer

_T = TypeVar("_T")


class RuntimeViolation(Exception):
    """Raised when a request violates the provider's runtime contract."""

    def __init__(
        self,
        message: str,
        *,
        semantic_key: str,
        code: str,
        expression: str | None = None,
        payload_keys: tuple[str, ...] = (),
        traceparent: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.semantic_key = semantic_key
        self.code = code
        self.expression = expression
        self.payload_keys = payload_keys
        self.traceparent = traceparent

    def to_dict(self) -> dict[str, Any]:
        return {
            "error": "runtime_violation",
            "code": self.code,
            "semantic_key": self.semantic_key,
            "message": self.message,
            "expression": self.expression,
            "payload_keys": list(self.payload_keys),
            "traceparent": self.traceparent,
        }


@dataclass(frozen=True)
class GuardDecision:
    """A successful guard decision, carrying the context for downstream calls."""

    allowed: bool
    semantic_key: str
    message_name: str
    traceparent: str
    evaluated: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "semantic_key": self.semantic_key,
            "message_name": self.message_name,
            "traceparent": self.traceparent,
            "evaluated": list(self.evaluated),
        }


class ContractGuard:
    """Precondition-enforcing middleware for provider contracts.

    Example::

        guard = ContractGuard(provider_contract)
        guarded = guard.wrap(handler, "order.create")
        guarded({"order": {"status": "pending"}})

    The guard is deliberately provider-side: provider preconditions describe
    what a request must satisfy before the operation is allowed to happen.
    """

    def __init__(
        self,
        provider: AgentContract,
        *,
        consumer: AgentContract | None = None,
        tracer: Tracer | None = None,
        service_name: str = "agent-contract",
    ) -> None:
        self.provider = provider
        self.consumer = consumer
        self.tracer = tracer or Tracer(service_name=service_name)
        self._provider_messages = {message.semantic_key: message for message in provider.provides}
        self._consumer_keys = (
            {message.semantic_key for message in consumer.consumes}
            if consumer is not None
            else None
        )

    def _message_for(self, semantic_key: str) -> MessageSpec | None:
        return self._provider_messages.get(semantic_key)

    def _start_span(self, semantic_key: str) -> Span:
        return self.tracer.start_span(
            "agent_contract.runtime.guard",
            kind="server",
            attributes={
                "contract.name": self.provider.name,
                "contract.version": self.provider.version,
                "semantic_key": semantic_key,
            },
        )

    def _fail(
        self,
        span: Span,
        *,
        semantic_key: str,
        code: str,
        message: str,
        expression: str | None = None,
        payload_keys: tuple[str, ...] = (),
    ) -> RuntimeViolation:
        span.set_status("ERROR", message)
        span.add_event(
            "runtime.violation",
            {
                "guard.code": code,
                "guard.semantic_key": semantic_key,
                "guard.expression": expression or "",
                "guard.payload_keys": ",".join(payload_keys),
            },
        )
        return RuntimeViolation(
            message,
            semantic_key=semantic_key,
            code=code,
            expression=expression,
            payload_keys=payload_keys,
            traceparent=span.traceparent,
        )

    def guard_request(self, semantic_key: str, payload: Mapping[str, Any]) -> GuardDecision:
        """Validate one request payload or raise :class:`RuntimeViolation`."""

        span = self._start_span(semantic_key)
        try:
            message = self._message_for(semantic_key)
            if message is None:
                raise self._fail(
                    span,
                    semantic_key=semantic_key,
                    code="unknown_operation",
                    message=f"provider {self.provider.name!r} does not provide {semantic_key!r}",
                )
            if self._consumer_keys is not None and semantic_key not in self._consumer_keys:
                assert self.consumer is not None
                raise self._fail(
                    span,
                    semantic_key=semantic_key,
                    code="consumer_mismatch",
                    message=f"consumer {self.consumer.name!r} does not consume {semantic_key!r}",
                )
            if not isinstance(payload, Mapping):
                raise self._fail(
                    span,
                    semantic_key=semantic_key,
                    code="payload_not_object",
                    message="request payload must be a mapping",
                )

            failures: list[tuple[str, str]] = []
            for expression in message.preconditions:
                try:
                    if not SafeExpression.parse(expression).evaluate_bool(payload):
                        failures.append((expression, "precondition evaluated to false"))
                except (ExpressionError, EvaluationError) as error:
                    failures.append((expression, str(error)))

            if failures:
                expression, reason = failures[0]
                raise self._fail(
                    span,
                    semantic_key=semantic_key,
                    code="precondition_failed",
                    message=f"precondition failed on {semantic_key!r}: {expression} ({reason})",
                    expression=expression,
                    payload_keys=tuple(sorted(str(key) for key in payload)),
                )

            span.set_status("OK")
            span.set_attribute("guard.allowed", True)
            span.set_attribute("guard.precondition_count", len(message.preconditions))
            return GuardDecision(
                allowed=True,
                semantic_key=semantic_key,
                message_name=message.name,
                traceparent=span.traceparent,
                evaluated=message.preconditions,
            )
        finally:
            self.tracer.end_span(span)

    # Common framework-friendly spellings.
    intercept = guard_request

    def wrap(
        self, handler: Callable[[Mapping[str, Any]], _T], semantic_key: str
    ) -> Callable[[Mapping[str, Any]], _T]:
        """Return a handler wrapper that enforces ``semantic_key`` first."""

        def guarded(payload: Mapping[str, Any]) -> _T:
            self.guard_request(semantic_key, payload)
            return handler(payload)

        return guarded


__all__ = ["ContractGuard", "GuardDecision", "RuntimeViolation"]

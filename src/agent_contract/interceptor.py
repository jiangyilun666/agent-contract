"""Runtime enforcement middleware for agent-to-agent calls.

``ContractGuard`` sits between the caller and the provider handler.  Before a
handler runs, it evaluates the provider message's preconditions against the
request payload.  A failed or invalid precondition raises ``RuntimeViolation``
and the handler is never invoked.  Every decision is recorded as an OTel span.
"""

from __future__ import annotations

import queue
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, TypeVar

from .expressions import (
    EvaluationError,
    ExpressionError,
    SafeExpression,
    UndefinedFieldError,
)
from .model import SIDE_EFFECTS, AgentContract, MessageSpec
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
        declared_side_effects: str | None = None,
        observed_side_effects: str | None = None,
        traceparent: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.semantic_key = semantic_key
        self.code = code
        self.expression = expression
        self.payload_keys = payload_keys
        self.declared_side_effects = declared_side_effects
        self.observed_side_effects = observed_side_effects
        self.traceparent = traceparent

    def to_dict(self) -> dict[str, Any]:
        return {
            "error": "runtime_violation",
            "code": self.code,
            "semantic_key": self.semantic_key,
            "message": self.message,
            "expression": self.expression,
            "payload_keys": list(self.payload_keys),
            "declared_side_effects": self.declared_side_effects,
            "observed_side_effects": self.observed_side_effects,
            "traceparent": self.traceparent,
        }


class HandlerTimeoutError(RuntimeViolation, TimeoutError):
    """Raised when a provider handler exceeds its declared time budget."""

    def __init__(
        self,
        message: str,
        *,
        semantic_key: str,
        timeout_seconds: int,
        failure_semantics: str,
        traceparent: str | None = None,
    ) -> None:
        super().__init__(
            message,
            semantic_key=semantic_key,
            code="timeout",
            traceparent=traceparent,
        )
        self.timeout_seconds = timeout_seconds
        self.failure_semantics = failure_semantics
        self.retryable = failure_semantics == "retryable"

    def to_dict(self) -> dict[str, Any]:
        return {
            **super().to_dict(),
            "timeout_seconds": self.timeout_seconds,
            "failure_semantics": self.failure_semantics,
            "retryable": self.retryable,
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


@dataclass(frozen=True)
class GuardResponseDecision:
    """A successful postcondition/effect validation result."""

    allowed: bool
    semantic_key: str
    message_name: str
    postconditions: tuple[str, ...]
    observed_side_effects: str | None
    traceparent: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "semantic_key": self.semantic_key,
            "message_name": self.message_name,
            "postconditions": list(self.postconditions),
            "observed_side_effects": self.observed_side_effects,
            "traceparent": self.traceparent,
        }


class ContractGuard:
    """Precondition- and postcondition-enforcing provider middleware.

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
        side_effects_extractor: Callable[[Any], str | None] | None = None,
        request_id_key: str = "request_id",
        idempotency_cache_size: int = 1024,
    ) -> None:
        self.provider = provider
        self.consumer = consumer
        self.tracer = tracer or Tracer(service_name=service_name)
        self.side_effects_extractor = side_effects_extractor
        self.request_id_key = request_id_key
        self.idempotency_cache_size = max(0, idempotency_cache_size)
        self._idempotency_cache: dict[tuple[str, str], Any] = {}
        self.cache_hits = 0
        self._provider_messages = {message.semantic_key: message for message in provider.provides}
        self._consumer_keys = (
            {message.semantic_key for message in consumer.consumes}
            if consumer is not None
            else None
        )

    def _message_for(self, semantic_key: str) -> MessageSpec | None:
        return self._provider_messages.get(semantic_key)

    def _start_span(self, name: str, semantic_key: str) -> Span:
        return self.tracer.start_span(
            name,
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
        declared_side_effects: str | None = None,
        observed_side_effects: str | None = None,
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
            declared_side_effects=declared_side_effects,
            observed_side_effects=observed_side_effects,
            traceparent=span.traceparent,
        )

    def guard_request(self, semantic_key: str, payload: Mapping[str, Any]) -> GuardDecision:
        """Validate one request payload or raise :class:`RuntimeViolation`."""

        span = self._start_span("agent_contract.runtime.guard", semantic_key)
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

            failures: list[tuple[str, str, str]] = []
            for expression in message.preconditions:
                try:
                    if not SafeExpression.parse(expression).evaluate_bool(payload):
                        failures.append(
                            (expression, "precondition evaluated to false", "precondition_failed")
                        )
                except UndefinedFieldError as error:
                    failures.append((expression, str(error), "missing_field"))
                except (ExpressionError, EvaluationError) as error:
                    failures.append((expression, str(error), "precondition_failed"))

            if failures:
                expression, reason, code = failures[0]
                raise self._fail(
                    span,
                    semantic_key=semantic_key,
                    code=code,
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

    def guard_response(
        self,
        semantic_key: str,
        result: Any,
        *,
        observed_side_effects: str | None = None,
    ) -> GuardResponseDecision:
        """Validate a handler result against postconditions and side effects."""

        span = self._start_span("agent_contract.runtime.guard_response", semantic_key)
        try:
            message = self._message_for(semantic_key)
            if message is None:
                raise self._fail(
                    span,
                    semantic_key=semantic_key,
                    code="unknown_operation",
                    message=f"provider {self.provider.name!r} does not provide {semantic_key!r}",
                )

            observed = observed_side_effects
            if observed is None and self.side_effects_extractor is not None:
                observed = self.side_effects_extractor(result)
            if observed is None and isinstance(result, Mapping):
                for key in ("observed_side_effects", "side_effects"):
                    candidate = result.get(key)
                    if isinstance(candidate, str):
                        observed = candidate
                        break
            if observed is not None:
                if observed not in SIDE_EFFECTS:
                    raise self._fail(
                        span,
                        semantic_key=semantic_key,
                        code="invalid_side_effects",
                        message=f"observed side effects {observed!r} is not one of "
                        f"{', '.join(SIDE_EFFECTS)}",
                        declared_side_effects=message.side_effects,
                        observed_side_effects=observed,
                    )
                if observed != message.side_effects:
                    raise self._fail(
                        span,
                        semantic_key=semantic_key,
                        code="side_effect_mismatch",
                        message=f"declared side_effects={message.side_effects!r} but "
                        f"observed {observed!r} for {semantic_key!r}",
                        declared_side_effects=message.side_effects,
                        observed_side_effects=observed,
                    )

            if message.postconditions:
                if not isinstance(result, Mapping):
                    raise self._fail(
                        span,
                        semantic_key=semantic_key,
                        code="invalid_response",
                        message="response payload must be a mapping to evaluate postconditions",
                    )
                for expression in message.postconditions:
                    try:
                        if not SafeExpression.parse(expression).evaluate_bool(result):
                            raise self._fail(
                                span,
                                semantic_key=semantic_key,
                                code="postcondition_failed",
                                message=f"postcondition failed on {semantic_key!r}: "
                                f"{expression} (evaluated to false)",
                                expression=expression,
                            )
                    except UndefinedFieldError as error:
                        raise self._fail(
                            span,
                            semantic_key=semantic_key,
                            code="missing_field",
                            message=f"postcondition failed on {semantic_key!r}: "
                            f"{expression} ({error})",
                            expression=expression,
                        ) from error
                    except (ExpressionError, EvaluationError) as error:
                        raise self._fail(
                            span,
                            semantic_key=semantic_key,
                            code="postcondition_failed",
                            message=f"postcondition failed on {semantic_key!r}: "
                            f"{expression} ({error})",
                            expression=expression,
                        ) from error

            span.set_status("OK")
            span.set_attribute("guard.allowed", True)
            span.set_attribute("guard.postcondition_count", len(message.postconditions))
            span.set_attribute("guard.observed_side_effects", observed or "")
            return GuardResponseDecision(
                allowed=True,
                semantic_key=semantic_key,
                message_name=message.name,
                postconditions=message.postconditions,
                observed_side_effects=observed,
                traceparent=span.traceparent,
            )
        finally:
            self.tracer.end_span(span)

    def _request_id(self, payload: Mapping[str, Any]) -> str | None:
        value = payload.get(self.request_id_key)
        if isinstance(value, str) and value:
            return value
        return None

    def _remember(self, key: tuple[str, str], result: Any) -> None:
        if self.idempotency_cache_size == 0:
            return
        if len(self._idempotency_cache) >= self.idempotency_cache_size:
            oldest = next(iter(self._idempotency_cache))
            self._idempotency_cache.pop(oldest, None)
        self._idempotency_cache[key] = result

    def clear_idempotency_cache(self) -> None:
        """Drop cached idempotent responses."""

        self._idempotency_cache.clear()

    def _execute_with_timeout(
        self,
        message: MessageSpec,
        handler: Callable[[Mapping[str, Any]], _T],
        payload: Mapping[str, Any],
    ) -> _T:
        timeout = message.timing.expected_max_seconds
        if timeout is None:
            return handler(payload)

        span = self.tracer.start_span(
            "agent_contract.runtime.handler",
            kind="server",
            attributes={
                "contract.name": self.provider.name,
                "semantic_key": message.semantic_key,
                "handler.timeout_seconds": timeout,
            },
        )
        results: queue.Queue[tuple[str, Any]] = queue.Queue(maxsize=1)

        def run_handler() -> None:
            try:
                results.put(("ok", handler(payload)))
            except BaseException as error:
                results.put(("error", error))

        thread = threading.Thread(
            target=run_handler,
            name=f"contract-handler-{message.semantic_key}",
            daemon=True,
        )
        thread.start()
        thread.join(timeout)
        try:
            if thread.is_alive():
                span.set_status("ERROR", "handler timed out")
                span.add_event(
                    "runtime.timeout",
                    {
                        "semantic_key": message.semantic_key,
                        "timeout_seconds": timeout,
                        "failure_semantics": message.failure_semantics,
                    },
                )
                raise HandlerTimeoutError(
                    f"handler timed out after {timeout}s for "
                    f"{message.semantic_key!r} "
                    f"(failure_semantics={message.failure_semantics})",
                    semantic_key=message.semantic_key,
                    timeout_seconds=timeout,
                    failure_semantics=message.failure_semantics,
                    traceparent=span.traceparent,
                )
            try:
                outcome, value = results.get_nowait()
            except queue.Empty as error:
                raise RuntimeError("handler produced no result") from error
            if outcome == "error":
                span.set_status("ERROR", str(value))
                raise value
            span.set_status("OK")
            return value
        finally:
            self.tracer.end_span(span)

    def wrap(
        self, handler: Callable[[Mapping[str, Any]], _T], semantic_key: str
    ) -> Callable[[Mapping[str, Any]], _T]:
        """Enforce preconditions, then postconditions/side effects after handler."""

        def guarded(payload: Mapping[str, Any]) -> _T:
            self.guard_request(semantic_key, payload)
            request_id = self._request_id(payload)
            cache_key = (semantic_key, request_id) if request_id is not None else None
            if cache_key is not None and cache_key in self._idempotency_cache:
                self.cache_hits += 1
                return self._idempotency_cache[cache_key]
            message = self._message_for(semantic_key)
            if message is None:
                raise RuntimeViolation(
                    f"provider {self.provider.name!r} does not provide {semantic_key!r}",
                    semantic_key=semantic_key,
                    code="unknown_operation",
                )
            result = self._execute_with_timeout(message, handler, payload)
            self.guard_response(semantic_key, result)
            if cache_key is not None:
                self._remember(cache_key, result)
            return result

        return guarded


__all__ = [
    "ContractGuard",
    "GuardDecision",
    "GuardResponseDecision",
    "HandlerTimeoutError",
    "RuntimeViolation",
]

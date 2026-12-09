"""Zero-dependency OpenTelemetry-compatible tracing.

Spans carry W3C Trace Context identifiers and can be exported as OTLP/JSON
(``resourceSpans`` -> ``scopeSpans`` -> ``spans``).  The same JSON also exposes
a flat ``traceparent`` header, so a caller can propagate context to the next
agent without importing the OpenTelemetry SDK.

This is intentionally a small in-memory tracer, not a replacement for an OTel
SDK: it is the contract checker's own observability surface, with no network
exporter and no third-party dependency.
"""

from __future__ import annotations

import json
import re
import secrets
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_TRACE_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_SPAN_ID_RE = re.compile(r"^[0-9a-f]{16}$")
_FLAGS_RE = re.compile(r"^[0-9a-f]{2}$")
_ZERO_TRACE = "0" * 32
_ZERO_SPAN = "0" * 16

_KIND_CODES = {
    "internal": 1,
    "server": 2,
    "client": 3,
    "producer": 4,
    "consumer": 5,
}
_STATUS_CODES = {"UNSET": 0, "OK": 1, "ERROR": 2}


def _validate_id(value: str, pattern: re.Pattern[str], label: str) -> str:
    if not pattern.match(value):
        raise ValueError(f"invalid {label}: expected lowercase hex, got {value!r}")
    if value == "0" * len(value):
        raise ValueError(f"invalid {label}: all-zero id is not allowed")
    return value


@dataclass(frozen=True)
class TraceContext:
    """A W3C Trace Context: ``trace-id``, ``span-id`` and trace flags."""

    trace_id: str
    span_id: str
    trace_flags: str = "01"

    def __post_init__(self) -> None:
        _validate_id(self.trace_id, _TRACE_ID_RE, "trace_id")
        _validate_id(self.span_id, _SPAN_ID_RE, "span_id")
        if not _FLAGS_RE.match(self.trace_flags):
            raise ValueError(f"invalid trace_flags: {self.trace_flags!r}")

    def to_traceparent(self) -> str:
        return f"00-{self.trace_id}-{self.span_id}-{self.trace_flags}"

    def to_dict(self) -> dict[str, str]:
        return {
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "trace_flags": self.trace_flags,
            "traceparent": self.to_traceparent(),
        }

    @classmethod
    def from_traceparent(cls, traceparent: str) -> TraceContext:
        parts = traceparent.strip().split("-")
        if len(parts) != 4:
            raise ValueError("traceparent must have four hyphen-separated parts")
        version, trace_id, span_id, flags = parts
        if version != "00":
            raise ValueError(f"unsupported traceparent version: {version!r}")
        return cls(trace_id=trace_id, span_id=span_id, trace_flags=flags)


@dataclass
class Span:
    """One immutable-in-spirit operation record; exportable to OTLP JSON."""

    name: str
    context: TraceContext
    parent_span_id: str | None = None
    kind: str = "internal"
    start_time_unix_nano: int = field(default_factory=time.time_ns)
    end_time_unix_nano: int | None = None
    attributes: dict[str, Any] = field(default_factory=dict)
    events: list[dict[str, Any]] = field(default_factory=list)
    status: str = "UNSET"
    status_message: str = ""

    @property
    def traceparent(self) -> str:
        return self.context.to_traceparent()

    def set_attribute(self, key: str, value: Any) -> Span:
        self.attributes[key] = value
        return self

    def set_attributes(self, values: Mapping[str, Any]) -> Span:
        self.attributes.update(values)
        return self

    def add_event(self, name: str, attributes: Mapping[str, Any] | None = None) -> Span:
        self.events.append(
            {
                "name": name,
                "time_unix_nano": time.time_ns(),
                "attributes": dict(attributes or {}),
            }
        )
        return self

    def set_status(self, status: str, message: str = "") -> Span:
        if status not in _STATUS_CODES:
            raise ValueError(f"invalid span status: {status!r}")
        self.status = status
        self.status_message = message
        return self

    def end(self) -> Span:
        if self.end_time_unix_nano is None:
            self.end_time_unix_nano = time.time_ns()
        return self

    def to_dict(self) -> dict[str, Any]:
        return {
            **self.context.to_dict(),
            "parent_span_id": self.parent_span_id,
            "name": self.name,
            "kind": self.kind,
            "start_time_unix_nano": self.start_time_unix_nano,
            "end_time_unix_nano": self.end_time_unix_nano,
            "attributes": dict(self.attributes),
            "events": [dict(event) for event in self.events],
            "status": {"code": self.status, "message": self.status_message},
        }

    def to_otlp(self) -> dict[str, Any]:
        return {
            "traceId": self.context.trace_id,
            "spanId": self.context.span_id,
            "parentSpanId": self.parent_span_id or "",
            "name": self.name,
            "kind": _KIND_CODES.get(self.kind, 1),
            "startTimeUnixNano": str(self.start_time_unix_nano),
            "endTimeUnixNano": str(self.end_time_unix_nano or time.time_ns()),
            "attributes": _otlp_attributes(self.attributes),
            "events": [
                {
                    "timeUnixNano": str(event["time_unix_nano"]),
                    "name": event["name"],
                    "attributes": _otlp_attributes(event["attributes"]),
                }
                for event in self.events
            ],
            "status": {
                "code": _STATUS_CODES.get(self.status, 0),
                "message": self.status_message,
            },
        }


def _otlp_value(value: Any) -> dict[str, Any]:
    if isinstance(value, bool):
        return {"boolValue": value}
    if isinstance(value, int):
        return {"intValue": str(value)}
    if isinstance(value, float):
        return {"doubleValue": value}
    return {"stringValue": str(value)}


def _otlp_attributes(attributes: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [{"key": key, "value": _otlp_value(value)} for key, value in sorted(attributes.items())]


class Tracer:
    """A tiny in-memory tracer with W3C context and OTLP/JSON export."""

    def __init__(
        self,
        service_name: str = "agent-contract",
        version: str = "3.0.0",
        *,
        incoming_traceparent: str | None = None,
    ) -> None:
        self.service_name = service_name
        self.version = version
        self.spans: list[Span] = []
        self._active: list[Span] = []
        self._incoming_parent: str | None = None
        if incoming_traceparent is not None:
            incoming = TraceContext.from_traceparent(incoming_traceparent)
            self.trace_id = incoming.trace_id
            self._incoming_parent = incoming.span_id
        else:
            self.trace_id = secrets.token_hex(16)

    def start_span(
        self,
        name: str,
        *,
        kind: str = "internal",
        attributes: Mapping[str, Any] | None = None,
        parent_span_id: str | None = None,
    ) -> Span:
        if kind not in _KIND_CODES:
            raise ValueError(f"invalid span kind: {kind!r}")
        if parent_span_id is None:
            if self._active:
                parent_span_id = self._active[-1].context.span_id
            else:
                parent_span_id = self._incoming_parent
        span = Span(
            name=name,
            context=TraceContext(self.trace_id, secrets.token_hex(8)),
            parent_span_id=parent_span_id,
            kind=kind,
            attributes=dict(attributes or {}),
        )
        self.spans.append(span)
        self._active.append(span)
        return span

    def end_span(self, span: Span) -> None:
        span.end()
        if self._active and self._active[-1] is span:
            self._active.pop()
            return
        if span in self._active:
            self._active.remove(span)

    @contextmanager
    def span(
        self,
        name: str,
        *,
        kind: str = "internal",
        attributes: Mapping[str, Any] | None = None,
    ) -> Iterator[Span]:
        span = self.start_span(name, kind=kind, attributes=attributes)
        try:
            yield span
        except BaseException as error:
            span.set_status("ERROR", str(error))
            span.add_event(
                "exception",
                {
                    "exception.type": type(error).__name__,
                    "exception.message": str(error),
                },
            )
            raise
        finally:
            self.end_span(span)

    @property
    def current_span(self) -> Span | None:
        return self._active[-1] if self._active else None

    def trace_summary(self) -> dict[str, Any]:
        if not self.spans:
            raise RuntimeError("tracer has no spans")
        root = self.spans[0]
        return {
            "trace_id": root.context.trace_id,
            "span_id": root.context.span_id,
            "traceparent": root.traceparent,
            "span_count": len(self.spans),
        }

    def export(self) -> dict[str, Any]:
        return {
            "resourceSpans": [
                {
                    "resource": {
                        "attributes": _otlp_attributes(
                            {
                                "service.name": self.service_name,
                                "service.version": self.version,
                                "telemetry.sdk.name": "agent-contract",
                                "telemetry.sdk.language": "python",
                            }
                        )
                    },
                    "scopeSpans": [
                        {
                            "scope": {
                                "name": "agent_contract",
                                "version": self.version,
                            },
                            "spans": [span.to_otlp() for span in self.spans],
                        }
                    ],
                }
            ]
        }

    def export_json(self, *, indent: int = 2) -> str:
        return json.dumps(self.export(), indent=indent, ensure_ascii=False)

    def write_json(self, path: str | Path, *, indent: int = 2) -> Path:
        destination = Path(path)
        destination.write_text(self.export_json(indent=indent), encoding="utf-8")
        return destination


__all__ = ["Span", "TraceContext", "Tracer"]

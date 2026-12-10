from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from agent_contract.observability import Span, TraceContext, Tracer

TRACE_ID = "0123456789abcdef0123456789abcdef"
SPAN_ID = "0123456789abcdef"


def test_trace_context_round_trip() -> None:
    context = TraceContext(trace_id=TRACE_ID, span_id=SPAN_ID)
    assert context.to_traceparent() == f"00-{TRACE_ID}-{SPAN_ID}-01"
    assert TraceContext.from_traceparent(context.to_traceparent()) == context
    assert context.to_dict() == {
        "trace_id": TRACE_ID,
        "span_id": SPAN_ID,
        "trace_flags": "01",
        "traceparent": f"00-{TRACE_ID}-{SPAN_ID}-01",
    }


@pytest.mark.parametrize(
    "traceparent",
    [
        "bad",
        "00-short-0123456789abcdef-01",
        "01-0123456789abcdef0123456789abcdef-0123456789abcdef-01",
        "00-00000000000000000000000000000000-0123456789abcdef-01",
        "00-0123456789abcdef0123456789abcdef-0000000000000000-01",
        "00-0123456789ABCDEF0123456789ABCDEF-0123456789abcdef-01",
    ],
)
def test_invalid_traceparent_is_rejected(traceparent: str) -> None:
    with pytest.raises(ValueError):
        TraceContext.from_traceparent(traceparent)


def test_invalid_trace_flags_are_rejected() -> None:
    with pytest.raises(ValueError):
        TraceContext(trace_id=TRACE_ID, span_id=SPAN_ID, trace_flags="zz")


def test_tracer_creates_parent_child_spans() -> None:
    tracer = Tracer(service_name="test-service", version="4.1.0")
    with tracer.span("root", kind="server", attributes={"a": 1}) as root:
        assert tracer.current_span is root
        root.add_event("started", {"phase": "init"})
        with tracer.span("child", kind="client") as child:
            assert child.parent_span_id == root.context.span_id
            child.set_status("OK")
        assert tracer.current_span is root
    assert tracer.current_span is None
    assert root.status == "UNSET"
    assert root.end_time_unix_nano is not None
    assert child.end_time_unix_nano is not None
    assert root.attributes == {"a": 1}
    assert root.events[0]["name"] == "started"

    summary = tracer.trace_summary()
    assert summary["trace_id"] == tracer.trace_id
    assert summary["span_count"] == 2
    assert re.fullmatch(r"00-[0-9a-f]{32}-[0-9a-f]{16}-01", summary["traceparent"])


def test_error_span_records_exception() -> None:
    tracer = Tracer()
    with pytest.raises(RuntimeError), tracer.span("failure") as span:
        raise RuntimeError("boom")
    assert span.status == "ERROR"
    assert span.status_message == "boom"
    assert span.events[0]["name"] == "exception"
    assert span.events[0]["attributes"]["exception.type"] == "RuntimeError"


def test_tracer_can_continue_incoming_trace() -> None:
    incoming = TraceContext(trace_id=TRACE_ID, span_id=SPAN_ID).to_traceparent()
    tracer = Tracer(incoming_traceparent=incoming)
    with tracer.span("continued") as span:
        assert span.context.trace_id == TRACE_ID
        assert span.parent_span_id == SPAN_ID


def test_span_serialization_and_otlp_export() -> None:
    tracer = Tracer(service_name="svc", version="9.9.9")
    with tracer.span("root", kind="internal", attributes={"count": 3, "ok": True}):
        pass
    span = tracer.spans[0]
    flat = span.to_dict()
    assert flat["traceparent"].startswith("00-")
    assert flat["status"] == {"code": "UNSET", "message": ""}
    otlp = span.to_otlp()
    assert otlp["kind"] == 1
    assert otlp["attributes"] == [
        {"key": "count", "value": {"intValue": "3"}},
        {"key": "ok", "value": {"boolValue": True}},
    ]
    exported = tracer.export()
    resource = exported["resourceSpans"][0]["resource"]["attributes"]
    values = {item["key"]: item["value"] for item in resource}
    assert values["service.name"] == {"stringValue": "svc"}
    assert tracer.export_json().startswith("{")


def test_otlp_value_types() -> None:
    tracer = Tracer()
    with tracer.span("types", attributes={"s": "x", "f": 1.5, "b": False}):
        pass
    attributes = tracer.spans[0].to_otlp()["attributes"]
    assert {"key": "s", "value": {"stringValue": "x"}} in attributes
    assert {"key": "f", "value": {"doubleValue": 1.5}} in attributes
    assert {"key": "b", "value": {"boolValue": False}} in attributes


def test_trace_summary_requires_spans() -> None:
    tracer = Tracer()
    with pytest.raises(RuntimeError):
        tracer.trace_summary()


def test_invalid_kind_and_status() -> None:
    tracer = Tracer()
    with pytest.raises(ValueError):
        tracer.start_span("bad", kind="unknown")
    span = tracer.start_span("ok")
    with pytest.raises(ValueError):
        span.set_status("MAYBE")
    tracer.end_span(span)


def test_span_end_is_idempotent_and_set_attributes() -> None:
    span = Span(
        name="x",
        context=TraceContext(trace_id=TRACE_ID, span_id=SPAN_ID),
    )
    span.set_attributes({"a": 1})
    span.end()
    first_end = span.end_time_unix_nano
    span.end()
    second_end = span.end_time_unix_nano
    assert first_end is not None
    assert second_end == first_end
    assert span.attributes == {"a": 1}


def test_write_json(tmp_path: Path) -> None:
    tracer = Tracer()
    with tracer.span("root"):
        pass
    destination = tracer.write_json(tmp_path / "trace.json")
    payload = json.loads(destination.read_text(encoding="utf-8"))
    assert payload["resourceSpans"][0]["scopeSpans"][0]["spans"][0]["name"] == "root"

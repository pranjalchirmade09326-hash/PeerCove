"""
OpenTelemetry Tracer Middleware & Subagent Span Decorator.
"""
import functools
import inspect
import logging
import os
import time
from typing import Any
from opentelemetry import trace
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter

from src.observability.metrics import AGENT_EXECUTION_LATENCY
from src.observability.redactor import PIIRedactor, PIIRedactingFilter


def set_redacted_span_attribute(span, key: str, value: Any) -> None:
    """Sets a telemetry span attribute after redacting PII and asserting zero leakage."""
    if isinstance(value, str):
        cleaned = PIIRedactor.redact_text(value)
        if PIIRedactor.contains_pii(cleaned):
            cleaned = "[PII_BLOCKED]"
        span.set_attribute(key, cleaned)
    else:
        span.set_attribute(key, value)


def install_pii_log_redactor() -> None:
    """Attaches PIIRedactingFilter to the root logger once."""
    root = logging.getLogger()
    if not any(isinstance(f, PIIRedactingFilter) for f in root.filters):
        root.addFilter(PIIRedactingFilter())

_service_name = os.getenv("OTEL_SERVICE_NAME", "mindspace-agent-orchestrator")
_provider = TracerProvider(resource=Resource.create({"service.name": _service_name}))

if os.getenv("OTEL_CONSOLE_EXPORT", "false").strip().lower() == "true":
    _provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))

trace.set_tracer_provider(_provider)
tracer = trace.get_tracer("mindspace-agent-orchestrator")


def instrument_app(app) -> None:
    """Attaches OpenTelemetry FastAPI instrumentation and PII log redaction."""
    install_pii_log_redactor()
    try:
        FastAPIInstrumentor.instrument_app(app)
    except Exception:
        pass


def trace_agent_execution(agent_name: str, node_type: str = "subagent"):
    """
    Decorator to wrap subagent node execution (sync or async) inside an OpenTelemetry Span
    while recording Prometheus execution latency and scrubbing PII from attributes.
    """

    def decorator(func):
        if inspect.iscoroutinefunction(func):

            @functools.wraps(func)
            async def async_wrapper(state, *args, **kwargs):
                with tracer.start_as_current_span(f"agent_node:{agent_name}") as span:
                    set_redacted_span_attribute(span, "session.id", str(state.get("session_id", "")))
                    set_redacted_span_attribute(span, "member.id", str(state.get("member_id", "")))
                    set_redacted_span_attribute(span, "active.tier", int(state.get("active_tier", 1)))

                    start_time = time.perf_counter()
                    try:
                        return await func(state, *args, **kwargs)
                    finally:
                        duration = time.perf_counter() - start_time
                        span.set_attribute("execution.duration_seconds", duration)
                        AGENT_EXECUTION_LATENCY.labels(
                            agent_name=agent_name, node_type=node_type
                        ).observe(duration)

            return async_wrapper

        @functools.wraps(func)
        def sync_wrapper(state, *args, **kwargs):
            with tracer.start_as_current_span(f"agent_node:{agent_name}") as span:
                set_redacted_span_attribute(span, "session.id", str(state.get("session_id", "")))
                set_redacted_span_attribute(span, "member.id", str(state.get("member_id", "")))
                set_redacted_span_attribute(span, "active.tier", int(state.get("active_tier", 1)))

                start_time = time.perf_counter()
                try:
                    return func(state, *args, **kwargs)
                finally:
                    duration = time.perf_counter() - start_time
                    span.set_attribute("execution.duration_seconds", duration)
                    AGENT_EXECUTION_LATENCY.labels(
                        agent_name=agent_name, node_type=node_type
                    ).observe(duration)

        return sync_wrapper

    return decorator

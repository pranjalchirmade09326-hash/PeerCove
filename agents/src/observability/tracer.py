"""
OpenTelemetry Tracer Middleware & Subagent Span Decorator.
"""
import functools
import inspect
import os
import time
from opentelemetry import trace
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter

from src.observability.metrics import AGENT_EXECUTION_LATENCY
from src.observability.redactor import PIIRedactor

_service_name = os.getenv("OTEL_SERVICE_NAME", "mindspace-agent-orchestrator")
_provider = TracerProvider(resource=Resource.create({"service.name": _service_name}))

if os.getenv("OTEL_CONSOLE_EXPORT", "false").strip().lower() == "true":
    _provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))

trace.set_tracer_provider(_provider)
tracer = trace.get_tracer("mindspace-agent-orchestrator")


def instrument_app(app) -> None:
    """Attaches OpenTelemetry FastAPI instrumentation to the ASGI application."""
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
                    span.set_attribute(
                        "session.id", PIIRedactor.redact_text(str(state.get("session_id", "")))
                    )
                    span.set_attribute(
                        "member.id", PIIRedactor.redact_text(str(state.get("member_id", "")))
                    )
                    span.set_attribute("active.tier", int(state.get("active_tier", 1)))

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
                span.set_attribute(
                    "session.id", PIIRedactor.redact_text(str(state.get("session_id", "")))
                )
                span.set_attribute(
                    "member.id", PIIRedactor.redact_text(str(state.get("member_id", "")))
                )
                span.set_attribute("active.tier", int(state.get("active_tier", 1)))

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

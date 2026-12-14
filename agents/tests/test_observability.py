"""Observability tests: PII redaction, OpenTelemetry spans, and Prometheus metrics."""
import logging
from fastapi.testclient import TestClient

from src.main import app
from src.observability.redactor import PIIRedactor, PIIRedactingFilter
from src.observability.tracer import set_redacted_span_attribute, trace_agent_execution


def test_pii_redactor_scrubs_text_and_nested_dicts():
    raw = "Reach me at user@example.com or +91 9876543210, SSN 123-45-6789."
    redacted = PIIRedactor.redact_text(raw)

    assert "user@example.com" not in redacted
    assert "9876543210" not in redacted
    assert "123-45-6789" not in redacted
    assert "[EMAIL_REDACTED]" in redacted
    assert "[PHONE_REDACTED]" in redacted
    assert "[ID_REDACTED]" in redacted
    assert PIIRedactor.contains_pii(redacted) is False

    nested = PIIRedactor.redact_dict({"email": "a@b.co", "items": ["call 555-123-4567"]})
    assert nested["email"] == "[EMAIL_REDACTED]"
    assert "[PHONE_REDACTED]" in nested["items"][0]


def test_pii_logging_filter_and_otel_span_guardrail():
    filt = PIIRedactingFilter()
    rec = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Member email is test.member@peercove.org phone 555-222-3333",
        args=(),
        exc_info=None,
    )
    filt.filter(rec)
    assert "test.member@peercove.org" not in rec.msg
    assert "555-222-3333" not in rec.msg

    captured_attrs = {}

    class DummySpan:
        def set_attribute(self, k, v):
            captured_attrs[k] = v

    set_redacted_span_attribute(DummySpan(), "member.id", "secret@domain.com")
    assert captured_attrs["member.id"] == "[EMAIL_REDACTED]"

    @trace_agent_execution("test_subagent")
    def dummy_node(state):
        return {"ok": True}

    out = dummy_node({"session_id": "sess@mail.com", "member_id": "555-444-3333", "active_tier": 2})
    assert out == {"ok": True}


def test_prometheus_metrics_endpoint_exposes_sla_series():
    client = TestClient(app)
    resp = client.get("/metrics")
    assert resp.status_code == 200
    body = resp.text
    assert "mindspace_safety_sentinel_latency_seconds" in body
    assert "mindspace_circuit_breaker_trips_total" in body
    assert "mindspace_agent_execution_latency_seconds" in body
    assert "mindspace_active_suspended_sagas" in body

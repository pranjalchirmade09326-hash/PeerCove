"""PII redaction, OpenTelemetry span, Prometheus metrics, and MCP client tests."""
import pytest
from prometheus_client import generate_latest
from src.observability.redactor import PIIRedactor
from src.observability.tracer import trace_agent_execution
from src.observability.metrics import TOKEN_USAGE_COUNTER
from src.tools.mcp_client import MindSpaceMCPClient


def test_pii_redactor_scrubs_email_phone_ssn():
    raw = "Contact me at user@example.com or +1-555-234-5678, SSN 123-45-6789."
    assert PIIRedactor.contains_pii(raw) is True
    redacted = PIIRedactor.redact_text(raw)
    assert "user@example.com" not in redacted
    assert "555-234-5678" not in redacted
    assert "123-45-6789" not in redacted
    assert "[EMAIL_REDACTED]" in redacted
    assert "[PHONE_REDACTED]" in redacted
    assert "[ID_REDACTED]" in redacted
    assert PIIRedactor.contains_pii(redacted) is False


def test_pii_redactor_dict():
    payload = {"email": "a@b.com", "nested": {"phone": "987-654-3210"}, "count": 2}
    clean = PIIRedactor.redact_dict(payload)
    assert clean["email"] == "[EMAIL_REDACTED]"
    assert clean["nested"]["phone"] == "[PHONE_REDACTED]"
    assert clean["count"] == 2


@pytest.mark.asyncio
async def test_trace_agent_execution_supports_sync_and_async():
    @trace_agent_execution("test_sync_agent")
    def sync_fn(state):
        return {"ok": True, "session_id": state["session_id"]}

    @trace_agent_execution("test_async_agent")
    async def async_fn(state):
        return {"ok": True, "session_id": state["session_id"]}

    state = {"session_id": "s-1", "member_id": "m-1", "active_tier": 1}
    assert sync_fn(state)["ok"] is True
    assert (await async_fn(state))["ok"] is True

    metrics_output = generate_latest().decode("utf-8")
    assert "mindspace_agent_execution_latency_seconds" in metrics_output
    assert "mindspace_safety_sentinel_latency_seconds" in metrics_output


def test_token_usage_counter_and_mcp_client_init():
    TOKEN_USAGE_COUNTER.labels(agent_name="intake", token_type="prompt").inc(42)
    TOKEN_USAGE_COUNTER.labels(agent_name="intake", token_type="completion").inc(18)

    metrics_output = generate_latest().decode("utf-8")
    assert "mindspace_agent_token_usage_total" in metrics_output

    client = MindSpaceMCPClient(mcp_gateway_url="http://localhost:8080/mcp/call")
    assert client.gateway_url == "http://localhost:8080/mcp/call"


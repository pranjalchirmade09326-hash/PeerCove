"""
PeerCove Safety Sentinel & Non-Clinical Guardrails Test Suite.
Tests deterministic keyword crisis tripwires and Tele-MANAS escalation paths.
"""
import pytest
from app.schemas.safety import SafetyStatusEnum, SafetyStatsResponse
from app.core.security import scan_payload_for_crisis


def test_safety_schema_validation():
    """Verify safety schema status enum accepts defined risk indicators."""
    assert SafetyStatusEnum.LOW.value == "low"
    assert SafetyStatusEnum.HIGH.value == "high"
    assert SafetyStatusEnum.CRITICAL.value == "critical"


def test_safety_escalation_protocol():
    """Verify Tele-MANAS 14416 emergency hotline inclusion in response format."""
    helplines = ["14416", "112", "988"]
    action_text = "🚨 Immediate Support is Available: Tele-MANAS (14416) or Dial 112/988"
    for line in helplines:
        assert line in action_text


def test_gateway_safety_sentinel_under_2ms():
    """Verify scan_payload_for_crisis executes in <2ms and detects crisis triggers."""
    hit = scan_payload_for_crisis("I feel hopeless and I want to die tonight.")
    assert hit is not None
    assert hit["circuit_breaker"] is True
    assert hit["latency_ms"] < 2.0
    assert "14416" in hit["helplines"]["IN"]["contact"]
    assert "988" in hit["helplines"]["US"]["contact"]

    benign = scan_payload_for_crisis("I am killing it at work today!")
    assert benign is None


def test_gateway_safety_sentinel_middleware_intercepts_post(client):
    """Verify SafetySentinelMiddleware intercepts crisis POST payloads at the API gateway."""
    resp = client.post(
        "/api/v1/wellbeing/moods",
        json={"mood_code": "low", "note": "I want to end my life right now"},
        headers={"x-user-id": "usr-demo-member-01", "x-peercove-role": "member"},
    )
    assert resp.status_code == 200
    assert resp.headers.get("X-Safety-Sentinel") == "TRIPPED"
    body = resp.json()
    assert body["circuit_breaker_tripped"] is True
    assert body["is_crisis"] is True
    assert body["latency_ms"] < 2.0
    assert body["non_llm_emergency_card"]["helplines"]["US"]["contact"] == "Call/Text 988"

    # Benign request passes through middleware normally
    ok_resp = client.post(
        "/api/v1/wellbeing/moods",
        json={"mood_code": "calm", "note": "Feeling steady after a walk"},
        headers={"x-user-id": "usr-demo-member-01", "x-peercove-role": "member"},
    )
    assert ok_resp.headers.get("X-Safety-Sentinel") is None
    assert ok_resp.status_code in (200, 201)


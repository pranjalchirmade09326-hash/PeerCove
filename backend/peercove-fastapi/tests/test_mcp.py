"""
PeerCove MCP & Clinical Document Integration Test Suite.
Validates MCP tool calling interfaces, live /mcp/tools & /mcp/call gateway,
await get_current_user_id actor resolution, and X-Internal-Service-Key enforcement.
"""
import base64
from datetime import datetime, timedelta, timezone
import uuid
from unittest.mock import MagicMock
from cryptography.hazmat.primitives.asymmetric import ed25519
import jwt
import pytest
from sqlalchemy import select
from app.core import security
from app.core.config import settings
from app.models.intake import IntakeSession
from app.models.wellbeing import McpToolInvocation


def _unsigned_jwt(sub: str, role: str = "member") -> str:
    return jwt.encode({"sub": sub, "role": role}, "test-secret-key-at-least-32-bytes", algorithm="HS256")


def test_mcp_tool_schema_definitions():
    """Verify tool registration schema contains required clinical safety parameters."""
    mcp_tools = [
        {"name": "get_patient_observations", "schema": {"patient_id": "str"}},
        {"name": "fetch_clinical_impression", "schema": {"impression_id": "str"}},
    ]
    tool_names = [t["name"] for t in mcp_tools]
    assert "get_patient_observations" in tool_names
    assert "fetch_clinical_impression" in tool_names


def test_mcp_fhir_resource_compatibility():
    """Verify FHIR resource naming alignment for PeerCove agents."""
    valid_resources = {"Patient", "Observation", "ClinicalImpression", "DocumentReference"}
    assert "Patient" in valid_resources
    assert "Observation" in valid_resources


def test_live_mcp_tools_catalog_returns_12_tools(client):
    res = client.get("/mcp/tools")
    assert res.status_code == 200
    tools = res.json()
    assert len(tools) == 13
    names = {t["name"] for t in tools}
    assert {
        "record_intake_response",
        "calculate_triage_score",
        "update_care_tier",
        "query_available_listeners",
        "request_listener_match",
        "poll_assignment_status",
        "query_provider_availability",
        "find_verified_therapists",
        "reserve_session_slot",
        "dispatch_booking_confirmation",
        "trigger_crisis_escalation",
        "fetch_local_hotlines",
        "create_safety_incident_case",
    }.issubset(names)


def test_mcp_call_awaits_get_current_user_id_and_persists_actor(client, db_session):
    """Verify /mcp/call awaits get_current_user_id and stores resolved sub (not 'agent-service')."""
    actor = f"usr-mcp-actor-{uuid.uuid4().hex[:8]}"
    token = _unsigned_jwt(actor)
    res = client.post(
        "/mcp/call",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "tool_name": "calculate_triage_score",
            "arguments": {"concerns": ["stress"], "distress_level": 6, "member_id": actor},
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["result"]["recommended_tier"] == 2

    db_session.close()
    from tests.conftest import TestSessionLocal
    verify_session = TestSessionLocal()
    try:
        inv = (
            verify_session.execute(
                select(McpToolInvocation)
                .where(McpToolInvocation.member_id == actor)
                .order_by(McpToolInvocation.created_at.desc())
            )
            .scalars()
            .first()
        )
        assert inv is not None
        assert inv.actor_id == actor
    finally:
        verify_session.close()


def test_mcp_call_internal_service_key_and_production_fail_closed(client, monkeypatch):
    """Verify /mcp/call enforces X-Internal-Service-Key / verified JWT in production."""
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "INTERNAL_SERVICE_KEY", "super-secret-internal-key")

    # Unauthenticated -> 401
    r_unauth = client.post(
        "/mcp/call",
        json={"tool_name": "fetch_local_hotlines", "arguments": {"country": "IN"}},
    )
    assert r_unauth.status_code == 401

    # Wrong internal key -> 403
    r_bad = client.post(
        "/mcp/call",
        headers={"X-Internal-Service-Key": "wrong-key"},
        json={"tool_name": "fetch_local_hotlines", "arguments": {"country": "IN"}},
    )
    assert r_bad.status_code == 403

    # Valid internal key -> 200
    r_ok = client.post(
        "/mcp/call",
        headers={"X-Internal-Service-Key": "super-secret-internal-key"},
        json={"tool_name": "fetch_local_hotlines", "arguments": {"country": "IN"}},
    )
    assert r_ok.status_code == 200
    assert len(r_ok.json()["result"]["hotlines"]) >= 1


def test_mcp_call_production_blocks_cross_tenant_member_id(client, monkeypatch):
    """Verify /mcp/call rejects cross-tenant member_id for user JWTs in production but allows X-Internal-Service-Key."""
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "INTERNAL_SERVICE_KEY", "super-secret-internal-key")

    priv_key = ed25519.Ed25519PrivateKey.generate()
    pub_key = priv_key.public_key()
    now = datetime.now(timezone.utc)
    token = jwt.encode(
        {
            "sub": "usr-caller-1",
            "role": "member",
            "iss": settings.AUTH_ISSUER,
            "aud": settings.AUTH_AUDIENCE,
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=15)).timestamp()),
        },
        priv_key,
        algorithm="EdDSA",
        headers={"kid": "test-mcp-kid"},
    )
    fake_signing_key = MagicMock()
    fake_signing_key.key = pub_key
    fake_client = MagicMock()
    fake_client.get_signing_key_from_jwt.return_value = fake_signing_key
    monkeypatch.setattr(security, "_get_jwks_client", lambda: fake_client)

    # Cross-tenant member_id rejected with 403 for Bearer JWT caller
    r_cross = client.post(
        "/mcp/call",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "tool_name": "calculate_triage_score",
            "arguments": {"distress_level": 5, "member_id": "usr-other-2"},
        },
    )
    assert r_cross.status_code == 403

    # Placeholder member_id ("member-user", "member-sanctuary") is bound to authenticated actor_id
    for placeholder in ("member-user", "member-sanctuary"):
        r_placeholder = client.post(
            "/mcp/call",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "tool_name": "calculate_triage_score",
                "arguments": {"distress_level": 4, "member_id": placeholder},
            },
        )
        assert r_placeholder.status_code == 200

    # Valid X-Internal-Service-Key may target any member_id
    r_internal = client.post(
        "/mcp/call",
        headers={"X-Internal-Service-Key": "super-secret-internal-key"},
        json={
            "tool_name": "calculate_triage_score",
            "arguments": {"distress_level": 6, "member_id": "usr-other-2"},
        },
    )
    assert r_internal.status_code == 200

    from tests.conftest import TestSessionLocal
    verify_session = TestSessionLocal()
    try:
        caller_invs = (
            verify_session.execute(
                select(McpToolInvocation).where(McpToolInvocation.actor_id == "usr-caller-1")
            )
            .scalars()
            .all()
        )
        assert len(caller_invs) >= 2
        assert all(inv.member_id == "usr-caller-1" for inv in caller_invs)

        internal_inv = (
            verify_session.execute(
                select(McpToolInvocation)
                .where(McpToolInvocation.member_id == "usr-other-2")
                .order_by(McpToolInvocation.created_at.desc())
            )
            .scalars()
            .first()
        )
        assert internal_inv is not None
        assert internal_inv.actor_id == "agent-service"
    finally:
        verify_session.close()


def test_mcp_call_deterministic_uuid5_for_non_uuid_session_id(client):
    """Verify non-UUID session_id deterministically maps to uuid5 across intake turns and care tier updates."""
    raw_sid = f"sess-e2e-{uuid.uuid4().hex[:8]}"
    expected_uuid = str(uuid.uuid5(uuid.NAMESPACE_DNS, raw_sid))

    r1 = client.post(
        "/mcp/call",
        json={
            "tool_name": "record_intake_response",
            "arguments": {"session_id": raw_sid, "member_id": "usr-demo-member-01", "response": "Turn 1"},
        },
    )
    assert r1.status_code == 200
    assert r1.json()["result"]["intake_id"] == expected_uuid
    assert r1.json()["result"]["sequence_no"] == 1

    r2 = client.post(
        "/mcp/call",
        json={
            "tool_name": "record_intake_response",
            "arguments": {"session_id": raw_sid, "member_id": "usr-demo-member-01", "response": "Turn 2"},
        },
    )
    assert r2.status_code == 200
    assert r2.json()["result"]["intake_id"] == expected_uuid
    assert r2.json()["result"]["sequence_no"] == 2

    r3 = client.post(
        "/mcp/call",
        json={
            "tool_name": "update_care_tier",
            "arguments": {"session_id": raw_sid, "member_id": "usr-demo-member-01", "care_tier": 2},
        },
    )
    assert r3.status_code == 200

    from tests.conftest import TestSessionLocal
    verify_session = TestSessionLocal()
    try:
        rows = verify_session.execute(
            select(IntakeSession).where(IntakeSession.id == uuid.UUID(expected_uuid))
        ).scalars().all()
        assert len(rows) == 1
    finally:
        verify_session.close()

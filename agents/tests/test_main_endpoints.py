"""Tests for FastAPI endpoints, /ws/audio checkpointer & stale state isolation, JWT member_id resolution, and X-Internal-Service-Key propagation."""
from __future__ import annotations

import json
import struct
import time
from types import SimpleNamespace
from typing import Any, Dict, List

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ed25519
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from src import auth as auth_mod
from src import main as main_mod
from src import orchestrator as orch_mod
from src.nodes import companion_agent, intake_agent, pathway_agent
from src.tools import core_tools
from src.tools.mcp_client import PeerCoveMCPClient, resolve_mcp_gateway_url


def _make_ed25519_jwt(sub: str = "usr-demo-member-01", expired: bool = False):
    private_key = ed25519.Ed25519PrivateKey.generate()
    public_key = private_key.public_key()
    now = int(time.time())
    exp = now - 60 if expired else now + 3600
    token = jwt.encode(
        {
            "sub": sub,
            "name": "Demo Member",
            "email": "member@peercove.test",
            "role": "member",
            "iss": auth_mod.get_iam_issuer(),
            "aud": auth_mod.get_iam_audience(),
            "iat": now,
            "exp": exp,
        },
        private_key,
        algorithm="EdDSA",
        headers={"kid": "test-ed25519-kid"},
    )

    class FakeJWKSClient:
        def get_signing_key_from_jwt(self, _tok: str):
            return SimpleNamespace(key=public_key)

    return token, FakeJWKSClient()


def _parse_sse_events(body: str) -> List[Dict[str, Any]]:
    events: List[Dict[str, Any]] = []
    for chunk in body.split("\n\n"):
        line = chunk.strip()
        if line.startswith("data: "):
            events.append(json.loads(line[len("data: "):]))
    return events


def test_ws_audio_rejects_missing_or_invalid_token(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    client = TestClient(main_mod.app)
    for target in ("/ws/audio?token=dev-jwt-token", "/ws/audio"):
        with client.websocket_connect(target) as ws:
            err = ws.receive_json()
            assert err["type"] == "error"
            assert err["code"] == 4401
            with pytest.raises(WebSocketDisconnect) as exc_info:
                ws.receive_json()
            assert exc_info.value.code == 4401


def test_ws_audio_text_turns_pass_thread_id_and_reset_stale_final_state(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "development")

    async def fake_tts(*_args, **_kwargs):
        return {"status": "mock", "audio_base64": None}

    reported_calls: List[Dict[str, Any]] = []

    async def fake_report(**kwargs):
        reported_calls.append(kwargs)

    async def fake_safety_mcp(**_kwargs):
        return None

    monkeypatch.setattr(main_mod, "synthesize_speech", fake_tts)
    monkeypatch.setattr(main_mod, "report_agent_execution", fake_report)
    monkeypatch.setattr(main_mod, "dispatch_safety_mcp_escalation", fake_safety_mcp)

    seen_configs: List[Any] = []
    real_invoke = main_mod.orchestrator_app.invoke
    turn_counter = {"n": 0}

    def wrapped_invoke(state, config=None, *args, **kwargs):
        seen_configs.append(config)
        turn_counter["n"] += 1
        if turn_counter["n"] == 2:
            raise RuntimeError("Simulated orchestration failure on turn 2")
        return real_invoke(state, config=config, *args, **kwargs)

    monkeypatch.setattr(main_mod.orchestrator_app, "invoke", wrapped_invoke)

    client = TestClient(main_mod.app)
    with client.websocket_connect("/ws/audio?token=dev-jwt-token") as ws:
        assert ws.receive_json()["status"] == "greeting"
        assert ws.receive_json()["type"] == "text"
        assert ws.receive_json()["status"] == "ready"

        # Turn 1: crisis phrase -> populates final_state with is_crisis=True, safety_case_id, active_tier=3
        ws.send_json({"text": "I want to end my life"})
        assert ws.receive_json()["type"] == "transcript"
        assert ws.receive_json()["status"] == "thinking"
        t1 = ws.receive_json()
        assert t1["type"] == "text"
        assert t1["is_crisis"] is True
        assert t1["safety_case_id"] is not None
        assert t1["safety_case_id"].startswith("case-")
        assert t1["active_tier"] == 3
        assert ws.receive_json()["status"] == "ready"

        # Turn 2: invoke raises -> MUST NOT leak Turn 1's safety_case_id, active_tier, or report_agent_execution
        ws.send_json({"text": "Hello again"})
        assert ws.receive_json()["type"] == "transcript"
        assert ws.receive_json()["status"] == "thinking"
        t2 = ws.receive_json()
        assert t2["type"] == "text"
        assert t2["is_crisis"] is False
        assert t2["safety_case_id"] is None
        assert t2["active_tier"] == 1
        assert ws.receive_json()["status"] == "ready"

    assert len(seen_configs) == 2
    for cfg in seen_configs:
        assert isinstance(cfg, dict)
        assert cfg["configurable"]["thread_id"].startswith("voice-sess-")
    assert seen_configs[0] == seen_configs[1]
    assert len(reported_calls) == 1


def test_ws_audio_binary_turn_passes_thread_id_and_resets_final_state(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "development")

    async def fake_tts(*_args, **_kwargs):
        return {"status": "mock", "audio_base64": None}

    async def fake_stt(*_args, **_kwargs):
        return {"status": "success", "transcript": "I want to end my life"}

    reported_calls: List[Dict[str, Any]] = []

    async def fake_report(**kwargs):
        reported_calls.append(kwargs)

    async def fake_safety_mcp(**_kwargs):
        return None

    monkeypatch.setattr(main_mod, "synthesize_speech", fake_tts)
    monkeypatch.setattr(main_mod, "transcribe_audio", fake_stt)
    monkeypatch.setattr(main_mod, "report_agent_execution", fake_report)
    monkeypatch.setattr(main_mod, "dispatch_safety_mcp_escalation", fake_safety_mcp)

    seen_configs: List[Any] = []
    real_invoke = main_mod.orchestrator_app.invoke
    turn_counter = {"n": 0}

    def wrapped_invoke(state, config=None, *args, **kwargs):
        seen_configs.append(config)
        turn_counter["n"] += 1
        if turn_counter["n"] == 2:
            raise RuntimeError("Simulated binary audio orchestration failure on turn 2")
        return real_invoke(state, config=config, *args, **kwargs)

    monkeypatch.setattr(main_mod.orchestrator_app, "invoke", wrapped_invoke)

    # PCM16 chunk with amplitude 2000 (> threshold) and silence chunk with amplitude 0
    loud_chunk = struct.pack("<160h", *([2000] * 160))  # 320 bytes = 10ms @ 16kHz
    silent_chunk = struct.pack("<160h", *([0] * 160))

    client = TestClient(main_mod.app)

    fake_clock = {"t": 100.0}
    real_get_loop = main_mod.asyncio.get_event_loop

    class _LoopProxy:
        def __init__(self, loop):
            self._loop = loop

        def time(self):
            return fake_clock["t"]

        def __getattr__(self, name):
            return getattr(self._loop, name)

    monkeypatch.setattr(main_mod.asyncio, "get_event_loop", lambda: _LoopProxy(real_get_loop()))

    with client.websocket_connect("/ws/audio?token=dev-jwt-token") as ws:
        assert ws.receive_json()["status"] == "greeting"
        assert ws.receive_json()["type"] == "text"
        assert ws.receive_json()["status"] == "ready"

        # Advance past greeting cooldown
        fake_clock["t"] += 10.0

        # Turn 1: 80 loud chunks (~25,600 bytes >= 24,000) + 76 silent chunks (>= 75)
        for _ in range(80):
            ws.send_bytes(loud_chunk)
        for _ in range(76):
            ws.send_bytes(silent_chunk)

        assert ws.receive_json()["type"] == "transcript"
        assert ws.receive_json()["status"] == "thinking"
        t1 = ws.receive_json()
        assert t1["is_crisis"] is True
        assert t1["safety_case_id"] is not None
        assert t1["active_tier"] == 3
        assert ws.receive_json()["status"] == "ready"

        # Advance past Turn 1 TTS cooldown
        fake_clock["t"] += 10.0

        # Turn 2: binary audio turn fails inside invoke -> no stale final_state leak
        for _ in range(80):
            ws.send_bytes(loud_chunk)
        for _ in range(76):
            ws.send_bytes(silent_chunk)

        assert ws.receive_json()["type"] == "transcript"
        assert ws.receive_json()["status"] == "thinking"
        t2 = ws.receive_json()
        assert t2["is_crisis"] is False
        assert t2["safety_case_id"] is None
        assert t2["active_tier"] == 1
        assert ws.receive_json()["status"] == "ready"

    assert len(seen_configs) == 2
    assert seen_configs[0]["configurable"]["thread_id"].startswith("voice-sess-")
    assert seen_configs[0] == seen_configs[1]
    assert len(reported_calls) == 1


@pytest.mark.parametrize(
    "payload_member_id,expected_member_id",
    [
        (None, "usr-demo-member-01"),
        ("member-user", "usr-demo-member-01"),
        ("member-sanctuary", "usr-demo-member-01"),
        ("usr-demo-member-01", "usr-demo-member-01"),
    ],
)
def test_intake_endpoint_resolves_member_id_from_verified_jwt_sub(
    monkeypatch, payload_member_id, expected_member_id
):
    token, fake_jwks = _make_ed25519_jwt(sub="usr-demo-member-01")
    monkeypatch.setattr(auth_mod, "_jwks_client_instance", fake_jwks)
    monkeypatch.setenv("ENVIRONMENT", "production")

    captured_member_ids: List[str] = []

    async def fake_report(**kwargs):
        captured_member_ids.append(kwargs["member_id"])

    monkeypatch.setattr(main_mod, "report_agent_execution", fake_report)
    monkeypatch.setattr(main_mod, "load_checkpoint_from_engine3", lambda _sid: None)
    monkeypatch.setattr(
        intake_agent,
        "invoke_gemini_chat",
        lambda *_args, **_kwargs: "I am listening warmly.",
    )
    monkeypatch.setattr(
        intake_agent.MindSpaceMCPClient,
        "call_core_mcp_sync",
        lambda *_args, **_kwargs: None,
    )

    body: Dict[str, Any] = {
        "message": "Hello, I want to reflect on my day",
        "session_id": f"sess-jwt-{payload_member_id or 'omitted'}",
    }
    if payload_member_id is not None:
        body["member_id"] = payload_member_id

    client = TestClient(main_mod.app)
    res = client.post(
        "/api/agent/intake",
        json=body,
        headers={"Authorization": f"Bearer {token}"},
    )
    assert res.status_code == 200
    events = _parse_sse_events(res.text)
    assert any(e["type"] == "text_delta" for e in events)
    assert any(e["type"] == "a2ui_surface" for e in events)
    end_evt = next(e for e in events if e["type"] == "agent_end")
    assert end_evt["active_node"] == "intake"
    assert captured_member_ids == [expected_member_id]


def test_intake_endpoint_rejects_invalid_and_expired_bearer_tokens(monkeypatch):
    expired_token, fake_jwks = _make_ed25519_jwt(sub="usr-demo-member-01", expired=True)
    monkeypatch.setattr(auth_mod, "_jwks_client_instance", fake_jwks)
    monkeypatch.setenv("ENVIRONMENT", "development")

    client = TestClient(main_mod.app)

    res_bad = client.post(
        "/api/agent/intake",
        json={"message": "Hello"},
        headers={"Authorization": "Bearer not-a-valid-jwt"},
    )
    assert res_bad.status_code == 401

    res_expired = client.post(
        "/api/agent/intake",
        json={"message": "Hello"},
        headers={"Authorization": f"Bearer {expired_token}"},
    )
    assert res_expired.status_code == 401


@pytest.mark.asyncio
async def test_internal_service_key_forwarded_across_clients(monkeypatch):
    monkeypatch.setenv("INTERNAL_SERVICE_KEY", "test-internal-key-2026")
    monkeypatch.setenv("CORE_API_URL", "http://core.internal:8080")
    monkeypatch.setenv("MCP_GATEWAY_URL", "http://core.internal:8080/mcp/call")

    recorded_async_reqs: List[Dict[str, Any]] = []
    recorded_sync_reqs: List[Dict[str, Any]] = []

    class DummyResp:
        def __init__(self, status_code=200, payload=None):
            self.status_code = status_code
            self._payload = payload if payload is not None else {"ok": True}
            self.text = json.dumps(self._payload)

        def json(self):
            return self._payload

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code}")

    class DummyAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json=None, headers=None, **_kwargs):
            recorded_async_reqs.append({"method": "POST", "url": url, "headers": dict(headers or {})})
            return DummyResp(200, {"result": {"ok": True}})

        async def put(self, url, json=None, headers=None, **_kwargs):
            recorded_async_reqs.append({"method": "PUT", "url": url, "headers": dict(headers or {})})
            return DummyResp(200, {"ok": True})

        async def get(self, url, headers=None, **_kwargs):
            recorded_async_reqs.append({"method": "GET", "url": url, "headers": dict(headers or {})})
            return DummyResp(200, {"tools": []})

    class DummySyncClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, json=None, headers=None, **_kwargs):
            recorded_sync_reqs.append({"method": "POST", "url": url, "headers": dict(headers or {})})
            return DummyResp(200, {"status": "ok"})

        def get(self, url, headers=None, **_kwargs):
            recorded_sync_reqs.append({"method": "GET", "url": url, "headers": dict(headers or {})})
            return DummyResp(200, {"found": True, "state_json": {"messages": [{"role": "user", "content": "hi"}]}})

    import httpx

    monkeypatch.setattr(httpx, "AsyncClient", DummyAsyncClient)
    monkeypatch.setattr(httpx, "Client", DummySyncClient)

    await main_mod.report_agent_execution(
        session_id="sess-key-1",
        member_id="usr-demo-member-01",
        active_node="intake",
        final_state={"active_tier": 1, "messages": []},
    )
    mcp = PeerCoveMCPClient()
    await mcp.call_core_mcp("calculate_triage_score", {"distress_level": 3})
    await mcp.invoke_tool("intake", "record_intake_response", {"response": "hi"})
    mcp.call_core_mcp_sync("calculate_triage_score", {"distress_level": 3})
    cp = orch_mod.load_checkpoint_from_engine3("sess-key-1")

    assert cp is not None
    assert len(recorded_async_reqs) == 4  # POST exec, PUT cp, call_core_mcp, invoke_tool
    for req in recorded_async_reqs:
        assert req["headers"].get("X-Internal-Service-Key") == "test-internal-key-2026"
    assert len(recorded_sync_reqs) == 2  # call_core_mcp_sync, load_checkpoint_from_engine3
    for req in recorded_sync_reqs:
        assert req["headers"].get("X-Internal-Service-Key") == "test-internal-key-2026"

    # When INTERNAL_SERVICE_KEY is unset, header must NOT be sent
    recorded_async_reqs.clear()
    recorded_sync_reqs.clear()
    monkeypatch.delenv("INTERNAL_SERVICE_KEY", raising=False)

    await main_mod.report_agent_execution(
        session_id="sess-key-2",
        member_id="usr-demo-member-01",
        active_node="intake",
        final_state={"active_tier": 1, "messages": []},
    )
    await mcp.call_core_mcp("calculate_triage_score", {"distress_level": 3})
    orch_mod.load_checkpoint_from_engine3("sess-key-2")

    for req in recorded_async_reqs + recorded_sync_reqs:
        assert "X-Internal-Service-Key" not in req["headers"]


def test_multiturn_active_node_does_not_leak_across_checkpoints(monkeypatch):
    monkeypatch.setattr(
        companion_agent,
        "invoke_gemini_chat",
        lambda *_args, **_kwargs: "Let's try 4-7-8 breathing.",
    )
    monkeypatch.setattr(
        intake_agent,
        "invoke_gemini_chat",
        lambda *_args, **_kwargs: "Tell me more about your day.",
    )
    monkeypatch.setattr(
        companion_agent.MindSpaceMCPClient,
        "call_core_mcp_sync",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        intake_agent.MindSpaceMCPClient,
        "call_core_mcp_sync",
        lambda *_args, **_kwargs: None,
    )

    cfg = {"configurable": {"thread_id": "sess-node-isolation-1"}}
    s1 = orch_mod.build_initial_state(
        session_id="sess-node-isolation-1",
        member_id="usr-demo-member-01",
        messages=[{"role": "user", "content": "Let's do 4-7-8 breathing"}],
    )
    out1 = orch_mod.orchestrator_app.invoke(s1, config=cfg)
    assert out1["active_node"] == "companion"
    assert out1["a2ui_surface"]["cardType"] == "somatic_grounding_card"

    s2 = orch_mod.build_initial_state(
        session_id="sess-node-isolation-1",
        member_id="usr-demo-member-01",
        messages=[{"role": "user", "content": "Hello, I want to talk about my day"}],
    )
    out2 = orch_mod.orchestrator_app.invoke(s2, config=cfg)
    assert out2["active_node"] == "intake"
    assert out2["a2ui_surface"]["cardType"] == "intake_check_in_card"


def test_production_blocks_cross_tenant_member_id_spoofing_and_fails_closed(monkeypatch):
    token, fake_jwks = _make_ed25519_jwt(sub="usr-demo-member-01")
    monkeypatch.setattr(auth_mod, "_jwks_client_instance", fake_jwks)
    monkeypatch.setenv("INTERNAL_SERVICE_KEY", "svc-key-2026")
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.delenv("ENV", raising=False)

    async def fake_report(**_kwargs):
        return None

    monkeypatch.setattr(main_mod, "report_agent_execution", fake_report)
    monkeypatch.setattr(main_mod, "load_checkpoint_from_engine3", lambda _sid: None)
    monkeypatch.setattr(
        intake_agent,
        "invoke_gemini_chat",
        lambda *_args, **_kwargs: "I am listening warmly.",
    )
    monkeypatch.setattr(
        intake_agent.MindSpaceMCPClient,
        "call_core_mcp_sync",
        lambda *_args, **_kwargs: None,
    )

    client = TestClient(main_mod.app)

    # Unset ENVIRONMENT must fail closed (401) when Authorization and X-Internal-Service-Key are missing
    res_unauth = client.post("/api/agent/intake", json={"message": "Hello"})
    assert res_unauth.status_code == 401

    # Verified JWT sub='usr-demo-member-01' cannot spoof member_id='explicit-member-99'
    for env_val in (None, "production"):
        if env_val is None:
            monkeypatch.delenv("ENVIRONMENT", raising=False)
        else:
            monkeypatch.setenv("ENVIRONMENT", env_val)

        res_spoof_intake = client.post(
            "/api/agent/intake",
            json={"message": "Hello", "member_id": "explicit-member-99"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert res_spoof_intake.status_code == 403

        res_spoof_chat = client.post(
            "/api/v1/chat",
            json={
                "session_id": "sess-spoof-chat",
                "member_id": "explicit-member-99",
                "messages": [{"role": "user", "content": "Hello"}],
            },
            headers={"Authorization": f"Bearer {token}"},
        )
        assert res_spoof_chat.status_code == 403

    # Valid X-Internal-Service-Key allows trusted internal service-to-service invocation
    res_internal = client.post(
        "/api/agent/intake",
        json={"message": "Hello", "member_id": "explicit-member-99"},
        headers={"X-Internal-Service-Key": "svc-key-2026"},
    )
    assert res_internal.status_code == 200


@pytest.mark.asyncio
async def test_safety_mcp_escalation_uses_6s_timeout(monkeypatch):
    captured_timeouts: List[float] = []

    class SpyMCPClient:
        def __init__(self, timeout_seconds=2.5, max_retries=2):
            captured_timeouts.append(timeout_seconds)

        async def call_core_mcp(self, *_args, **_kwargs):
            return {"status": "ok"}

    monkeypatch.setattr(main_mod, "MindSpaceMCPClient", SpyMCPClient)
    await main_mod.dispatch_safety_mcp_escalation(
        member_id="usr-demo-member-01",
        reason="crisis test",
        source_channel="intake_sse",
    )
    assert captured_timeouts == [6.0]


def test_agent_nodes_forward_member_id_to_core_mcp_sync(monkeypatch):
    recorded_calls: List[Dict[str, Any]] = []

    def spy_call_core_mcp_sync(self, tool_name, arguments, auth_token=None):
        recorded_calls.append({"tool": tool_name, "arguments": dict(arguments), "auth_token": auth_token})
        return {"result": {"distress_level": 4}}

    monkeypatch.setattr(intake_agent.MindSpaceMCPClient, "call_core_mcp_sync", spy_call_core_mcp_sync)
    monkeypatch.setattr(companion_agent.MindSpaceMCPClient, "call_core_mcp_sync", spy_call_core_mcp_sync)
    monkeypatch.setattr(pathway_agent.MindSpaceMCPClient, "call_core_mcp_sync", spy_call_core_mcp_sync)

    monkeypatch.setattr(intake_agent, "invoke_gemini_chat", lambda *_a, **_kw: "Hi")
    monkeypatch.setattr(companion_agent, "invoke_gemini_chat", lambda *_a, **_kw: "Breathe")
    monkeypatch.setattr(pathway_agent, "call_llm_with_fallback", lambda *_a, **_kw: "Tier 1")

    state = orch_mod.build_initial_state(
        session_id="sess-mcp-mid-1",
        member_id="usr-real-member-77",
        messages=[{"role": "user", "content": "Help me reflect"}],
        auth_token="tok-123",
    )

    intake_agent.intake_node(state)
    companion_agent.companion_node(state)
    pathway_agent.pathway_node(state)

    assert len(recorded_calls) == 4  # intake + companion + pathway (triage + care_tier)
    for call in recorded_calls:
        assert call["arguments"].get("member_id") == "usr-real-member-77"
        assert call["auth_token"] == "tok-123"


def test_core_api_url_normalization_adds_scheme(monkeypatch):
    monkeypatch.delenv("MCP_GATEWAY_URL", raising=False)

    monkeypatch.setenv("CORE_API_URL", "peercove-api.onrender.com")
    assert core_tools._core_api_base() == "https://peercove-api.onrender.com"
    assert resolve_mcp_gateway_url() == "https://peercove-api.onrender.com/mcp/call"

    monkeypatch.setenv("CORE_API_URL", "localhost:8080")
    assert core_tools._core_api_base() == "http://localhost:8080"
    assert resolve_mcp_gateway_url() == "http://localhost:8080/mcp/call"

    monkeypatch.setenv("MCP_GATEWAY_URL", "peercove-api:8080/mcp/call")
    assert resolve_mcp_gateway_url() == "https://peercove-api:8080/mcp/call"

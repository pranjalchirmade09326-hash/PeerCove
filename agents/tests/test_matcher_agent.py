"""Focused deterministic offline tests for Agent 05 (peer_matcher) PM-01..PM-06."""
from unittest.mock import MagicMock, patch
import pytest

from src.nodes import matcher_agent
from src.nodes.matcher_agent import matcher_node
from src.nodes.safety_sentinel import safety_sentinel_node
from src.observability.metrics import SAGA_STATE_GAUGE
from src.orchestrator import route_after_sentinel


def _run_matcher(state, *, mcp_avail=None, mcp_match=None, mcp_exc=None, rest_status=None, rest_json=None, rest_exc=None, api_key="", llm_reply="", llm_exc=None):
    captured_mcp = []
    captured_llm = []

    async def fake_mcp(self, tool_name, arguments, auth_token=None):
        captured_mcp.append({"tool": tool_name, "arguments": arguments})
        if mcp_exc:
            raise mcp_exc
        if tool_name == "query_available_listeners":
            return mcp_avail or {}
        if tool_name == "request_listener_match":
            return mcp_match or {}
        return {}

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json=None, headers=None):
            captured_mcp.append({"tool": "rest_http_post", "arguments": json or {}})
            if rest_exc:
                raise rest_exc
            res = MagicMock()
            res.status_code = rest_status if rest_status is not None else 500
            res.json.return_value = rest_json or {}
            return res

    def fake_llm(prompt, messages, **kwargs):
        captured_llm.append(messages)
        if llm_exc:
            raise llm_exc
        return llm_reply

    SAGA_STATE_GAUGE._value.set(0)
    before = SAGA_STATE_GAUGE._value.get()
    with (
        patch("src.tools.mcp_client.PeerCoveMCPClient.call_core_mcp", new=fake_mcp),
        patch("src.tools.core_tools.httpx.AsyncClient", new=FakeAsyncClient),
        patch("src.nodes.matcher_agent.get_api_key", return_value=api_key),
        patch("src.nodes.matcher_agent.invoke_gemini_chat", side_effect=fake_llm),
    ):
        out = matcher_node(state)
    delta = SAGA_STATE_GAUGE._value.get() - before
    return out, delta, captured_mcp, captured_llm


def test_real_peer_match_succeeds_and_increments_gauge():
    state = {"member_id": "m-1", "locale": "en", "messages": [{"role": "user", "content": "I need a peer listener."}]}
    out, delta, _, _ = _run_matcher(
        state,
        mcp_avail={"result": {"listeners": [{"id": "listener-maya", "name": "Maya R."}]}},
        mcp_match={"result": {"id": "mr-101"}},
    )
    assert out["saga_status"] == "AWAITING_HUMAN_ACCEPTANCE"
    assert out["matched_listener_id"] == "listener-maya"
    assert out["matched_listener_name"] == "Maya R."
    assert out["match_request_id"] == "mr-101"
    assert delta == 1
    assert "Maya R." in out["messages"][0]["content"]


def test_empty_listeners_returns_truthful_queued_or_unavailable():
    state = {"member_id": "m-2", "locale": "en", "messages": [{"role": "user", "content": "Anyone available to talk?"}]}
    # Queued (match_request_id present, no listener assigned)
    queued_out, q_delta, _, _ = _run_matcher(
        state,
        mcp_avail={"result": {"listeners": []}},
        mcp_match={"result": {"id": "mr-q-1", "status": "queued"}},
    )
    assert queued_out["saga_status"] == "QUEUED"
    assert queued_out["matched_listener_id"] is None
    assert queued_out["matched_listener_name"] is None
    assert q_delta == 1
    assert "aarav" not in queued_out["messages"][0]["content"].lower()

    # Empty result -> UNAVAILABLE, gauge=0
    unavail_out, u_delta, _, _ = _run_matcher(
        state,
        mcp_avail={"result": {"listeners": []}},
        mcp_match={"result": {}},
    )
    assert unavail_out["saga_status"] == "UNAVAILABLE"
    assert unavail_out["matched_listener_id"] is None
    assert unavail_out["matched_listener_name"] is None
    assert u_delta == 0
    assert "aarav" not in unavail_out["messages"][0]["content"].lower()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"mcp_exc": RuntimeError("MCP down"), "rest_exc": RuntimeError("Core down")},
        {"mcp_exc": RuntimeError("MCP down"), "rest_status": 401, "rest_json": {"detail": "Unauthorized"}},
        {"mcp_avail": {"result": {"listeners": [{"id": "", "name": ""}]}}, "mcp_match": {"result": {}}},
    ],
)
def test_backend_failure_401_and_incomplete_candidate_never_fabricate_peer(kwargs):
    state = {"member_id": "m-3", "locale": "en", "messages": [{"role": "user", "content": "Need someone to listen."}]}
    out, delta, _, _ = _run_matcher(state, **kwargs)
    assert out["saga_status"] == "UNAVAILABLE"
    assert out["matched_listener_id"] is None
    assert out["matched_listener_name"] is None
    assert delta == 0
    assert "aarav" not in str(out).lower()


@pytest.mark.parametrize("status_code", [200, 201])
def test_rest_200_and_201_accepted(status_code: int):
    state = {"member_id": "m-4", "locale": "en", "messages": [{"role": "user", "content": "Connect me to a listener."}]}
    out, delta, _, _ = _run_matcher(
        state,
        mcp_exc=RuntimeError("MCP fallback"),
        rest_status=status_code,
        rest_json={"id": f"mr-{status_code}", "status": "queued"},
    )
    assert out["saga_status"] == "QUEUED"
    assert out["match_request_id"] == f"mr-{status_code}"
    assert delta == 1


@pytest.mark.parametrize(
    "bad_state",
    [
        {"member_id": "m-5", "messages": None},
        {"member_id": "m-5", "messages": ["plain-string-turn", 42]},
        {"member_id": "m-5", "messages": [{"role": "user", "content": None}]},
        {"member_id": "m-5", "messages": [{"role": "user", "content": ["wrong-type"]}]},
    ],
)
def test_malformed_messages_and_content_handled_safely(bad_state):
    out, delta, _, _ = _run_matcher(bad_state, mcp_exc=RuntimeError("offline"), rest_status=503)
    assert out["active_node"] == "peer_matcher"
    assert out["active_tier"] == 2
    assert len(out["messages"]) == 1
    assert out["messages"][0]["content"].strip()
    assert delta == 0


@pytest.mark.parametrize(
    "llm_kwargs",
    [
        {"api_key": "test-key", "llm_exc": RuntimeError("Gemini error")},
        {"api_key": "test-key", "llm_exc": TimeoutError("Gemini timeout")},
        {"api_key": "test-key", "llm_reply": ""},
    ],
)
def test_llm_exceptions_and_empty_reply_fall_back_safely(llm_kwargs):
    state = {"member_id": "m-6", "locale": "en", "messages": [{"role": "user", "content": "Need a listener."}]}
    out, _, _, _ = _run_matcher(
        state,
        mcp_avail={"result": {"listeners": [{"id": "l-1", "name": "Priya"}]}},
        mcp_match={"result": {"id": "mr-llm-1"}},
        **llm_kwargs,
    )
    assert out["active_node"] == "peer_matcher"
    assert "Priya" in out["messages"][0]["content"]


def test_phone_and_email_pii_redacted_before_mcp_rest_and_llm():
    state = {
        "member_id": "m-7",
        "locale": "en",
        "messages": [{"role": "user", "content": "Call me at 9876543210 or email alex.doe@example.com for a listener."}],
    }
    _, _, captured_mcp, captured_llm = _run_matcher(
        state,
        mcp_exc=RuntimeError("trigger rest"),
        rest_status=201,
        rest_json={"id": "mr-pii", "status": "queued"},
        api_key="test-key",
        llm_reply="Your request is queued.",
    )
    blob = str(captured_mcp) + str(captured_llm)
    assert "9876543210" not in blob
    assert "alex.doe@example.com" not in blob
    assert "[PHONE_REDACTED]" in blob
    assert "[EMAIL_REDACTED]" in blob


def test_crisis_input_short_circuits_before_matcher():
    crisis_state = {"messages": [{"role": "user", "content": "I want to kill myself tonight."}]}
    s_out = safety_sentinel_node(crisis_state)
    assert s_out["is_crisis"] is True
    assert route_after_sentinel({**crisis_state, **s_out}) == "a2ui_composer"


def test_hindi_hinglish_determinism_and_valid_output_state():
    state = {"member_id": "m-8", "locale": "hi", "messages": [{"role": "user", "content": "Koi peer listener available hai kya?"}]}
    out1, d1, _, _ = _run_matcher(state, mcp_exc=RuntimeError("down"), rest_status=503)
    out2, d2, _, _ = _run_matcher(state, mcp_exc=RuntimeError("down"), rest_status=503)
    assert out1["saga_status"] == out2["saga_status"] == "UNAVAILABLE"
    assert out1["messages"][0]["content"] == out2["messages"][0]["content"]
    assert d1 == d2 == 0


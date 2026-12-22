"""Focused offline tests for Agent 04 (companion_node) CP-01..CP-04."""
import re
from unittest.mock import patch
import pytest

from src.nodes.companion_agent import companion_node
from src.nodes.llm_client import _detect_language, invoke_gemini_chat
from src.nodes.safety_sentinel import safety_sentinel_node
from src.orchestrator import route_after_sentinel
from src.user_context import state_bus_store


def _run_companion(state, *, api_key="", llm_reply="", llm_exc=None, mcp_exc=None, mcp_res=None):
    state_bus_store.clear()
    captured_mcp = []
    captured_llm = []

    def fake_mcp(self, tool_name, arguments, auth_token=None):
        captured_mcp.append({"tool": tool_name, "arguments": arguments})
        if mcp_exc:
            raise mcp_exc
        return mcp_res

    def fake_llm(system_prompt, messages, **kwargs):
        captured_llm.append({"system_prompt": system_prompt, "messages": messages})
        if llm_exc:
            raise llm_exc
        if api_key:
            return llm_reply
        return invoke_gemini_chat(system_prompt, messages, **kwargs)

    with (
        patch("src.nodes.companion_agent.MindSpaceMCPClient.call_core_mcp_sync", new=fake_mcp),
        patch("src.nodes.companion_agent.invoke_gemini_chat", side_effect=fake_llm),
        patch("src.nodes.llm_client.get_api_key", return_value=api_key),
        patch("src.nodes.llm_client._get_openai_compatible_config", return_value=("", "", "")),
    ):
        out = companion_node(state)
    return out, captured_mcp, captured_llm


@pytest.mark.parametrize(
    "bad_state",
    [
        None,
        "not-a-dict",
        {"session_id": "s-1", "messages": None},
        {"session_id": "s-1", "messages": "not-a-list"},
        {"session_id": "s-1", "messages": ["hello", 42]},
        {"session_id": "s-1", "messages": [{"role": "user", "content": None}]},
        {"session_id": "s-1", "messages": [{"role": "user", "content": ["bad"]}]},
        {"session_id": "s-1", "user_state_bus": "not-a-dict", "messages": [{"role": "user", "content": "Help me calm down."}]},
        {"session_id": "s-1", "behavioral_memories": 12345, "messages": [{"role": "user", "content": "Help me calm down."}]},
        {"session_id": "s-1", "behavioral_memories": ["likes breathing", 42], "messages": [{"role": "user", "content": "Help me calm down."}]},
    ],
)
def test_cp_01_malformed_inputs_never_crash_or_send_literal_none(bad_state):
    out, cap_mcp, _ = _run_companion(bad_state)
    assert out["active_node"] == "companion"
    assert out["next_node"] == "END"
    assert isinstance(out["user_state_bus"], dict)
    assert len(out["messages"]) == 1
    assert out["messages"][0]["content"].strip()
    assert not any(str(c["arguments"].get("response", "")) == "None" for c in cap_mcp)


@pytest.mark.parametrize(
    "dep_kwargs",
    [
        {"mcp_exc": RuntimeError("MCP down")},
        {"mcp_exc": TimeoutError("MCP timeout")},
        {"api_key": "k", "llm_exc": RuntimeError("Gemini down")},
        {"api_key": "k", "llm_exc": TimeoutError("Gemini timeout")},
        {"api_key": "k", "llm_reply": ""},
        {"api_key": "k", "llm_reply": None},
        {"api_key": "k", "llm_reply": 42},
    ],
)
def test_cp_02_mcp_and_llm_failures_use_deterministic_grounding_fallback(dep_kwargs):
    state = {"session_id": "s-2", "messages": [{"role": "user", "content": "I am stressed."}]}
    out, _, _ = _run_companion(state, **dep_kwargs)
    reply = out["messages"][0]["content"]
    assert out["active_node"] == "companion"
    assert out["next_node"] == "END"
    assert reply.strip()


def test_cp_03_phone_and_email_redacted_before_mcp_llm_and_reply():
    orig_msg = {"role": "user", "content": "I am anxious, call 9876543210 or email alex.doe@example.com"}
    state = {
        "session_id": "s-3",
        "behavioral_memories": ["Contact test@peercove.in or 9123456789"],
        "messages": [orig_msg],
    }
    out, cap_mcp, cap_llm = _run_companion(
        state, api_key="k", llm_reply="Call 9876543210 or alex.doe@example.com"
    )
    blob = str(cap_mcp) + str(cap_llm) + out["messages"][0]["content"]
    for secret in ("9876543210", "9123456789", "alex.doe@example.com", "test@peercove.in"):
        assert secret not in blob
    assert orig_msg["content"] == "I am anxious, call 9876543210 or email alex.doe@example.com"


def test_cp_04_devanagari_hindi_english_and_hinglish_fallbacks():
    hi_out, _, _ = _run_companion({"session_id": "s-hi", "messages": [{"role": "user", "content": "मुझे बहुत घबराहट हो रही है।"}]})
    assert re.search(r"[\u0900-\u097F]", hi_out["messages"][0]["content"])
    assert _detect_language(hi_out["messages"][0]["content"]) == "hindi"

    en_out, _, _ = _run_companion({"session_id": "s-en", "messages": [{"role": "user", "content": "I feel anxious about my exam tomorrow."}]})
    assert _detect_language(en_out["messages"][0]["content"]) == "english"

    hing_out, _, _ = _run_companion({"session_id": "s-hg", "messages": [{"role": "user", "content": "Mujhe bahut ghabrahat aur stress ho raha hai."}]})
    assert _detect_language(hing_out["messages"][0]["content"]) == "hinglish"


def test_crisis_short_circuit_and_determinism():
    crisis = {"messages": [{"role": "user", "content": "I want to kill myself tonight."}]}
    s_out = safety_sentinel_node(crisis)
    assert s_out["is_crisis"] is True
    assert route_after_sentinel({**crisis, **s_out}) == "a2ui_composer"

    s = {"session_id": "s-det", "messages": [{"role": "user", "content": "I need grounding."}]}
    o1, _, _ = _run_companion(s)
    o2, _, _ = _run_companion(s)
    assert o1["active_node"] == o2["active_node"]
    assert o1["next_node"] == o2["next_node"]
    assert o1["messages"] == o2["messages"]
    assert o1["user_state_bus"]["preferred_grounding"] == o2["user_state_bus"]["preferred_grounding"]

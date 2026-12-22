"""Focused offline tests for Agent 02 (intake_node) IN-01..IN-05."""
import re
from unittest.mock import patch
import pytest

from src.nodes.intake_agent import intake_node
from src.nodes.llm_client import _detect_language
from src.nodes.safety_sentinel import safety_sentinel_node
from src.orchestrator import route_after_sentinel


def _run_intake(state, *, api_key="", llm_reply="", llm_exc=None, mcp_res=None):
    captured_mcp = []
    captured_llm = []

    def fake_mcp(self, tool_name, arguments, auth_token=None):
        captured_mcp.append({"tool": tool_name, "arguments": arguments})
        return mcp_res

    def fake_llm(system_prompt, messages, **kwargs):
        captured_llm.append({"system_prompt": system_prompt, "messages": messages})
        if llm_exc:
            raise llm_exc
        if api_key:
            return llm_reply
        from src.nodes.llm_client import invoke_gemini_chat
        return invoke_gemini_chat(system_prompt, messages, **kwargs)

    with (
        patch("src.nodes.intake_agent.MindSpaceMCPClient.call_core_mcp_sync", new=fake_mcp),
        patch("src.nodes.intake_agent.invoke_gemini_chat", side_effect=fake_llm),
        patch("src.nodes.llm_client.get_api_key", return_value=api_key),
        patch("src.nodes.llm_client._get_openai_compatible_config", return_value=("", "", "")),
    ):
        out = intake_node(state)
    return out, captured_mcp, captured_llm


@pytest.mark.parametrize(
    "bad_state",
    [
        None,
        "not-a-dict",
        {"session_id": "s-1", "messages": None},
        {"session_id": "s-1", "messages": "not-a-list"},
        {"session_id": "s-1", "messages": ["hello", 42]},
        {"session_id": "s-1", "messages": [{}]},
        {"session_id": "s-1", "messages": [{"role": "user", "content": None}]},
        {"session_id": "s-1", "messages": [{"role": "user", "content": 123}]},
        {"session_id": "s-1", "messages": [{"role": "user", "content": ["bad"]}]},
        {"session_id": "s-1", "messages": [{"role": "user", "content": {"nested": 1}}]},
        {"session_id": "s-1", "messages": []},
    ],
)
def test_in_01_malformed_inputs_never_crash_or_send_literal_none(bad_state):
    out, captured_mcp, _ = _run_intake(bad_state)
    assert out["active_node"] == "intake"
    assert out["next_node"] == "END"
    assert len(out["messages"]) == 1
    assert out["messages"][0]["content"].strip()
    assert captured_mcp == []


@pytest.mark.parametrize(
    "llm_kwargs",
    [
        {"api_key": "k", "llm_exc": RuntimeError("Gemini down")},
        {"api_key": "k", "llm_exc": TimeoutError("Gemini timeout")},
        {"api_key": "k", "llm_reply": ""},
        {"api_key": "k", "llm_reply": None},
        {"api_key": "k", "llm_reply": 42},
    ],
)
def test_in_02_llm_failures_and_bad_outputs_use_deterministic_fallback(llm_kwargs):
    state = {"session_id": "s-2", "member_id": "m-2", "messages": [{"role": "user", "content": "I feel overwhelmed."}]}
    out, _, _ = _run_intake(state, **llm_kwargs)
    reply = out["messages"][0]["content"]
    assert out["active_node"] == "intake"
    assert out["next_node"] == "END"
    assert reply.strip()
    assert "diagnos" not in reply.lower()


def test_in_03_phone_and_email_redacted_before_mcp_llm_and_pha():
    original_msg = {"role": "user", "content": "Call 9876543210 or email alex.doe@example.com"}
    state = {
        "session_id": "s-3",
        "member_id": "m-3",
        "user_state_bus": {"contact": "9123456789", "note": "mail user@peercove.in"},
        "behavioral_memories": ["Prefers email user2@example.org"],
        "messages": [original_msg],
    }
    out, captured_mcp, captured_llm = _run_intake(
        state, api_key="k", llm_reply="Reach out at 9876543210 or alex.doe@example.com"
    )
    blob = str(captured_mcp) + str(captured_llm) + out["messages"][0]["content"]
    for secret in ("9876543210", "9123456789", "alex.doe@example.com", "user@peercove.in", "user2@example.org"):
        assert secret not in blob
    assert "[PHONE_REDACTED]" in str(captured_mcp)
    assert "[EMAIL_REDACTED]" in str(captured_llm)
    assert original_msg["content"] == "Call 9876543210 or email alex.doe@example.com"


def test_in_04_pha_context_used_when_valid_and_safe_when_absent_or_malformed():
    valid_state = {
        "session_id": "s-4a",
        "user_state_bus": {"stress_level": "high"},
        "behavioral_memories": ["Prefers short grounding exercises."],
        "messages": [{"role": "user", "content": "I am having a hard time."}],
    }
    _, _, llm_valid = _run_intake(valid_state, api_key="k", llm_reply="I hear you.")
    assert "stress_level: high" in llm_valid[0]["system_prompt"]
    assert "Prefers short grounding exercises." in llm_valid[0]["system_prompt"]

    absent_state = {"session_id": "s-4b", "messages": [{"role": "user", "content": "Hello."}]}
    _, _, llm_absent = _run_intake(absent_state, api_key="k", llm_reply="Hi.")
    assert "Internal Support Context" not in llm_absent[0]["system_prompt"]

    malformed_state = {
        "session_id": "s-4c",
        "user_state_bus": "not-a-dict",
        "behavioral_memories": 12345,
        "messages": [{"role": "user", "content": "Hello."}],
    }
    out_mal, _, _ = _run_intake(malformed_state)
    assert out_mal["active_node"] == "intake"
    assert out_mal["messages"][0]["content"].strip()


def test_in_05_devanagari_hindi_english_and_hinglish_fallbacks():
    hi_out, _, _ = _run_intake({"session_id": "s-hi", "messages": [{"role": "user", "content": "मुझे आज बहुत उदासी लग रही है।"}]})
    assert re.search(r"[\u0900-\u097F]", hi_out["messages"][0]["content"])
    assert _detect_language(hi_out["messages"][0]["content"]) == "hindi"

    en_out, _, _ = _run_intake({"session_id": "s-en", "messages": [{"role": "user", "content": "Hello, I want to talk about my day."}]})
    assert _detect_language(en_out["messages"][0]["content"]) == "english"

    hing_out, _, _ = _run_intake({"session_id": "s-hg", "messages": [{"role": "user", "content": "Office ka kaam bahut zyada ho gaya hai yaar."}]})
    assert _detect_language(hing_out["messages"][0]["content"]) == "hinglish"


def test_crisis_short_circuit_and_determinism():
    crisis = {"messages": [{"role": "user", "content": "I want to end my life tonight."}]}
    s_out = safety_sentinel_node(crisis)
    assert s_out["is_crisis"] is True
    assert route_after_sentinel({**crisis, **s_out}) == "a2ui_composer"

    s = {"session_id": "s-det", "messages": [{"role": "user", "content": "Tell me how you can support me."}]}
    o1, _, _ = _run_intake(s)
    o2, _, _ = _run_intake(s)
    assert o1 == o2


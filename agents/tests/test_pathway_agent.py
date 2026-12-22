"""Focused offline tests for Agent 03 (pathway_node) PW-01..PW-05."""
import re
from unittest.mock import patch
import pytest

from src.nodes.llm_client import _detect_language, call_llm_with_fallback
from src.nodes.pathway_agent import pathway_node
from src.nodes.safety_sentinel import safety_sentinel_node
from src.orchestrator import route_after_sentinel
from src.user_context import state_bus_store


def _run_pathway(state, *, api_key="", llm_reply="", llm_exc=None, triage_res=None):
    state_bus_store.clear()
    captured_mcp = []
    captured_llm = []

    def fake_mcp(self, tool_name, arguments, auth_token=None):
        captured_mcp.append({"tool": tool_name, "arguments": arguments})
        if tool_name == "calculate_triage_score":
            return triage_res
        return {"status": "ok"}

    def fake_llm(system_prompt, messages, **kwargs):
        captured_llm.append({"system_prompt": system_prompt, "messages": messages})
        if llm_exc:
            raise llm_exc
        if api_key:
            return llm_reply
        return call_llm_with_fallback(system_prompt, messages, **kwargs)

    with (
        patch("src.nodes.pathway_agent.MindSpaceMCPClient.call_core_mcp_sync", new=fake_mcp),
        patch("src.nodes.pathway_agent.call_llm_with_fallback", side_effect=fake_llm),
        patch("src.nodes.llm_client.get_api_key", return_value=api_key),
        patch("src.nodes.llm_client._get_openai_compatible_config", return_value=("", "", "")),
    ):
        out = pathway_node(state)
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
        {"session_id": "s-1", "user_state_bus": "not-a-dict", "messages": [{"role": "user", "content": "options"}]},
        {"session_id": "s-1", "messages": []},
    ],
)
def test_pw_01_malformed_inputs_never_crash(bad_state):
    out, _, _ = _run_pathway(bad_state)
    assert out["active_node"] == "pathway"
    assert out["active_tier"] in (1, 2)
    assert out["next_node"] in ("companion", "peer_matcher", "coordination")
    assert isinstance(out["triage_score"], int)
    assert len(out["messages"]) == 1
    assert out["messages"][0]["content"].strip()


@pytest.mark.parametrize(
    "bad_triage",
    [
        None,
        "bad-string",
        ["bad-list"],
        123,
        {"result": None},
        {"result": "not-a-dict"},
        {"result": {}},
    ],
)
def test_pw_02_triage_res_malformed_and_null_handled_safely(bad_triage):
    state = {"session_id": "s-2", "messages": [{"role": "user", "content": "What care tier?"}]}
    out, _, _ = _run_pathway(state, triage_res=bad_triage)
    assert out["active_tier"] == 1
    assert out["triage_score"] == 3
    assert out["messages"][0]["content"].strip()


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
def test_pw_03_llm_failures_and_bad_outputs_use_deterministic_fallback(llm_kwargs):
    state = {"session_id": "s-3", "messages": [{"role": "user", "content": "Recommend a pathway."}]}
    out, _, _ = _run_pathway(state, **llm_kwargs)
    reply = out["messages"][0]["content"]
    assert reply.strip()
    assert "Peer Listeners only" in reply
    assert "diagnosed with" not in reply.lower()


def test_pw_04_phone_and_email_redacted_before_mcp_and_llm():
    orig_msg = {"role": "user", "content": "Call 9876543210 or email alex.doe@example.com for options"}
    state = {
        "session_id": "s-4",
        "primary_concerns": ["stress 9123456789", "user@peercove.in"],
        "messages": [orig_msg],
    }
    out, cap_mcp, cap_llm = _run_pathway(
        state, api_key="k", llm_reply="Call 9876543210 or alex.doe@example.com"
    )
    blob = str(cap_mcp) + str(cap_llm) + out["messages"][0]["content"]
    for secret in ("9876543210", "9123456789", "alex.doe@example.com", "user@peercove.in"):
        assert secret not in blob
    assert orig_msg["content"] == "Call 9876543210 or email alex.doe@example.com for options"


def test_pw_05_devanagari_hindi_english_and_hinglish_fallbacks():
    hi_out, _, _ = _run_pathway({"session_id": "s-hi", "messages": [{"role": "user", "content": "मेरे लिए कौन सा सपोर्ट विकल्प बेहतर रहेगा?"}]})
    assert re.search(r"[\u0900-\u097F]", hi_out["messages"][0]["content"])
    assert _detect_language(hi_out["messages"][0]["content"]) == "hindi"

    en_out, _, _ = _run_pathway({"session_id": "s-en", "messages": [{"role": "user", "content": "What care tier pathway do you recommend?"}]})
    assert _detect_language(en_out["messages"][0]["content"]) == "english"

    hing_out, _, _ = _run_pathway({"session_id": "s-hg", "messages": [{"role": "user", "content": "Mera care pathway options kya hai?"}]})
    assert _detect_language(hing_out["messages"][0]["content"]) == "hinglish"


def test_valid_next_node_crisis_short_circuit_and_determinism():
    assert _run_pathway({"session_id": "s-a", "messages": [{"role": "user", "content": "Book a slot"}]})[0]["next_node"] == "coordination"
    assert _run_pathway({"session_id": "s-b", "messages": [{"role": "user", "content": "Talk to a peer listener"}]})[0]["next_node"] == "peer_matcher"
    assert _run_pathway({"session_id": "s-c", "messages": [{"role": "user", "content": "What options?"}]})[0]["next_node"] == "companion"

    crisis = {"messages": [{"role": "user", "content": "I want to kill myself tonight."}]}
    s_out = safety_sentinel_node(crisis)
    assert s_out["is_crisis"] is True
    assert route_after_sentinel({**crisis, **s_out}) == "a2ui_composer"

    s = {"session_id": "s-det", "messages": [{"role": "user", "content": "Recommend a pathway."}]}
    o1, _, _ = _run_pathway(s, triage_res={"result": {"distress_level": 3}})
    o2, _, _ = _run_pathway(s, triage_res={"result": {"distress_level": 3}})
    assert o1["active_tier"] == o2["active_tier"]
    assert o1["triage_score"] == o2["triage_score"]
    assert o1["next_node"] == o2["next_node"]
    assert o1["messages"] == o2["messages"]

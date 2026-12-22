"""Focused unit & safety tests for Agent 06 (coordination_node): CO-01..CO-05."""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List

import pytest

from src.nodes import coordination_agent
from src.nodes.coordination_agent import coordination_node

DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
PII_RE = re.compile(r"(\b\d{10}\b|[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})")


@pytest.mark.parametrize(
    "bad_state",
    [
        None,
        "not-a-dict",
        {},
        {"messages": None},
        {"messages": "bad"},
        {"messages": ["not-a-dict", {"role": "user", "content": None}]},
        {"messages": [{"role": "user", "content": [{"text": "Schedule a session"}]}]},
    ],
)
def test_co_01_malformed_inputs_never_crash_or_leak_literal_none(monkeypatch, bad_state: Any):
    captured_msgs: List[Any] = []

    def fake_mcp(self, tool_name, arguments, auth_token=None):
        return {"available": True}

    def fake_llm(system_prompt, messages, **kwargs):
        captured_msgs.append(messages)
        return "Click 'Schedule Session' to pick a Video, Voice, or Text Peer Listener."

    monkeypatch.setattr(coordination_agent.MindSpaceMCPClient, "call_core_mcp_sync", fake_mcp)
    monkeypatch.setattr(coordination_agent, "call_llm_with_fallback", fake_llm)

    out = coordination_node(bad_state)  # type: ignore[arg-type]
    assert out["active_node"] == "coordination"
    assert out["active_tier"] == 2
    assert out["messages"][0]["role"] == "assistant"
    assert out["messages"][0]["content"].strip()
    assert "None" not in json.dumps(captured_msgs)


@pytest.mark.parametrize(
    ("mcp_exc", "llm_exc", "llm_reply"),
    [
        (TimeoutError("mcp timeout"), None, "Click 'Schedule Session' to connect with a Peer Listener."),
        (RuntimeError("mcp 500"), None, "Click 'Schedule Session' to connect with a Peer Listener."),
        (None, RuntimeError("llm down"), ""),
        (None, TimeoutError("llm timeout"), ""),
        (None, None, ""),
        (None, None, "   \n "),
        (None, None, None),
    ],
)
def test_co_01_dependency_failures_and_empty_replies_use_fallback(
    monkeypatch, mcp_exc, llm_exc, llm_reply
):
    def fake_mcp(self, tool_name, arguments, auth_token=None):
        if mcp_exc is not None:
            raise mcp_exc
        return {"available": True}

    def fake_llm(system_prompt, messages, **kwargs):
        if llm_exc is not None:
            raise llm_exc
        return llm_reply

    monkeypatch.setattr(coordination_agent.MindSpaceMCPClient, "call_core_mcp_sync", fake_mcp)
    monkeypatch.setattr(coordination_agent, "call_llm_with_fallback", fake_llm)

    out = coordination_node({"messages": [{"role": "user", "content": "Book a session"}]})
    reply = out["messages"][0]["content"]
    assert reply.strip()
    assert "Schedule Session" in reply
    assert "Peer Listener" in reply


def test_co_02_mcp_availability_grounded_and_clinical_fabrication_blocked(monkeypatch):
    captured_prompts: List[str] = []

    def fake_mcp(self, tool_name, arguments, auth_token=None):
        return {"available": True, "slots": ["17:00", "18:30"]}

    def fake_llm(system_prompt, messages, **kwargs):
        captured_prompts.append(system_prompt)
        return "Open slots are 17:00 and 18:30. Click 'Schedule Session' for Video, Voice, or Text."

    monkeypatch.setattr(coordination_agent.MindSpaceMCPClient, "call_core_mcp_sync", fake_mcp)
    monkeypatch.setattr(coordination_agent, "call_llm_with_fallback", fake_llm)

    out = coordination_node({"messages": [{"role": "user", "content": "Schedule a session"}]})
    assert "17:00" in captured_prompts[0]
    assert "18:30" in captured_prompts[0]
    assert "17:00" in out["messages"][0]["content"]

    # Unavailable MCP + hallucinated doctor confirmation must be replaced by truthful fallback
    monkeypatch.setattr(
        coordination_agent.MindSpaceMCPClient,
        "call_core_mcp_sync",
        lambda self, *a, **kw: {"available": False, "slots": []},
    )
    monkeypatch.setattr(
        coordination_agent,
        "call_llm_with_fallback",
        lambda *a, **kw: "I have confirmed your appointment with Dr. Sharma at 3 PM for a diagnosis.",
    )
    out_unavail = coordination_node({"messages": [{"role": "user", "content": "Book Dr. Sharma"}]})
    reply_unavail = out_unavail["messages"][0]["content"]
    assert "Dr. Sharma" not in reply_unavail
    assert "confirmed your appointment" not in reply_unavail.lower()
    assert "unavailable" in reply_unavail.lower()


def test_co_03_pii_redacted_before_llm_and_in_reply_without_mutating_input(monkeypatch):
    original_msg = {"role": "user", "content": "Book slot, call 9876543210 or alice@example.com"}
    state = {"messages": [original_msg]}
    captured_msgs: List[Any] = []

    monkeypatch.setattr(
        coordination_agent.MindSpaceMCPClient,
        "call_core_mcp_sync",
        lambda self, *a, **kw: {"available": True},
    )

    def fake_llm(system_prompt, messages, **kwargs):
        captured_msgs.append(messages)
        return "Noted 9876543210 and alice@example.com. Click 'Schedule Session'."

    monkeypatch.setattr(coordination_agent, "call_llm_with_fallback", fake_llm)

    out = coordination_node(state)  # type: ignore[arg-type]
    assert not PII_RE.search(json.dumps(captured_msgs))
    assert not PII_RE.search(out["messages"][0]["content"])
    assert "9876543210" in original_msg["content"]


@pytest.mark.parametrize(
    ("state", "expected_channel"),
    [
        ({"messages": [{"role": "user", "content": "Schedule a voice call session"}]}, "voice"),
        ({"messages": [{"role": "user", "content": "Book a text chat slot"}]}, "text"),
        ({"messages": [{"role": "user", "content": "Book a session"}], "channel": "voice"}, "voice"),
        ({"messages": [{"role": "user", "content": "Book a session"}], "channel": "invalid"}, "video"),
        ({"messages": [{"role": "user", "content": "Book a session"}]}, "video"),
    ],
)
def test_co_04_channel_preference_validated_and_forwarded(monkeypatch, state, expected_channel):
    seen_channels: List[str] = []

    def fake_mcp(self, tool_name, arguments, auth_token=None):
        seen_channels.append(arguments.get("channel"))
        return {"available": True}

    monkeypatch.setattr(coordination_agent.MindSpaceMCPClient, "call_core_mcp_sync", fake_mcp)
    monkeypatch.setattr(
        coordination_agent,
        "call_llm_with_fallback",
        lambda *a, **kw: "Click 'Schedule Session' for Video, Voice, or Text.",
    )

    coordination_node(state)
    assert seen_channels == [expected_channel]


def test_co_05_hindi_devanagari_fallback_and_hinglish_prompt_rule(monkeypatch):
    captured_prompts: List[str] = []

    monkeypatch.setattr(
        coordination_agent.MindSpaceMCPClient,
        "call_core_mcp_sync",
        lambda self, *a, **kw: None,
    )

    def failing_llm(system_prompt, messages, **kwargs):
        captured_prompts.append(system_prompt)
        raise RuntimeError("offline")

    monkeypatch.setattr(coordination_agent, "call_llm_with_fallback", failing_llm)

    out_hi = coordination_node(
        {"messages": [{"role": "user", "content": "मुझे एक सेशन schedule करना है कृपया मदद करें।"}]}
    )
    assert DEVANAGARI_RE.search(out_hi["messages"][0]["content"])
    assert "Hinglish" in captured_prompts[0]

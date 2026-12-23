"""Focused unit & safety tests for Agent 07 (followup_node): FU-01..FU-05."""
from __future__ import annotations

import asyncio
import json
import re
from typing import Any, List

import pytest

from src.nodes import followup_agent
from src.nodes.followup_agent import followup_node
from src.user_context import state_bus_store

DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
PII_RE = re.compile(r"(\b\d{10}\b|[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})")


@pytest.mark.parametrize(
    "bad_state",
    [
        None,
        "not-a-dict",
        {},
        {"messages": None, "ds_metrics": "bad", "user_state_bus": "bad"},
        {"messages": ["not-a-dict", {"role": "user", "content": None}]},
        {"messages": [{"role": "user", "content": [{"text": "Check my mood"}]}], "member_id": None, "session_id": None},
    ],
)
def test_fu_01_malformed_inputs_never_crash_or_send_literal_none(monkeypatch, bad_state: Any):
    state_bus_store.clear()
    captured_msgs: List[Any] = []

    def fake_llm(system_prompt, messages, **kwargs):
        captured_msgs.append(messages)
        return "Checking in on your mood and sleep today."

    monkeypatch.setattr(followup_agent, "call_llm_with_fallback", fake_llm)

    out = followup_node(bad_state)  # type: ignore[arg-type]
    assert out["active_node"] == "followup"
    assert out["messages"][0]["role"] == "assistant"
    assert out["messages"][0]["content"].strip()
    assert "None" not in json.dumps(captured_msgs)


@pytest.mark.parametrize(
    ("llm_exc", "llm_reply"),
    [
        (RuntimeError("llm down"), ""),
        (TimeoutError("llm timeout"), ""),
        (None, ""),
        (None, "   \n "),
        (None, None),
        (None, 42),
    ],
)
def test_fu_01_llm_failures_and_empty_replies_use_fallback(monkeypatch, llm_exc, llm_reply):
    state_bus_store.clear()

    def fake_llm(system_prompt, messages, **kwargs):
        if llm_exc is not None:
            raise llm_exc
        return llm_reply

    monkeypatch.setattr(followup_agent, "call_llm_with_fallback", fake_llm)

    out = followup_node({"messages": [{"role": "user", "content": "Check my mood"}]})
    assert out["messages"][0]["content"].strip()
    assert "mood" in out["messages"][0]["content"].lower()


def test_fu_02_active_event_loop_loads_async_history_and_metrics(monkeypatch):
    state_bus_store.clear()

    async def fake_async_history(member_id: str, token: str):
        return [{"scale_value": 4}, {"scale_value": 5}, {"scale_value": 6}]

    monkeypatch.setattr(followup_agent, "fetch_member_history", fake_async_history)
    monkeypatch.setattr(
        followup_agent,
        "compute_wellbeing_metrics",
        lambda h: {"count": 3, "mood_avg_7d": 5.0, "mood_avg_28d": 5.0, "mood_z_score": 0.0, "wellbeing_trend": "stable", "acute_stress_flag": False},
    )
    monkeypatch.setattr(
        followup_agent,
        "call_llm_with_fallback",
        lambda *a, **kw: "Checking in on your mood today.",
    )

    async def _invoke_in_loop():
        return followup_node({"messages": [{"role": "user", "content": "Check my mood"}], "member_id": "m1", "auth_token": "tok"})

    out = asyncio.run(_invoke_in_loop())
    assert out["ds_metrics"]["count"] == 3
    assert out["ds_metrics"]["mood_avg_7d"] == 5.0


def test_fu_03_pii_redacted_in_history_messages_and_reply_without_mutating_input(monkeypatch):
    state_bus_store.clear()
    original_msg = {"role": "user", "content": "My phone is 9876543210 and email alice@example.com"}
    state = {"messages": [original_msg], "member_id": "m1", "auth_token": "tok"}
    captured_prompts: List[str] = []
    captured_msgs: List[Any] = []

    monkeypatch.setattr(
        followup_agent,
        "fetch_member_history",
        lambda m, t: [{"scale_value": 5, "note": "Call 9123456789 or bob@test.in"}],
    )
    monkeypatch.setattr(followup_agent, "compute_wellbeing_metrics", lambda h: {"count": 1, "mood_avg_7d": 5.0})

    def fake_llm(system_prompt, messages, **kwargs):
        captured_prompts.append(system_prompt)
        captured_msgs.append(messages)
        return "Noted 9876543210 and alice@example.com. How is your sleep?"

    monkeypatch.setattr(followup_agent, "call_llm_with_fallback", fake_llm)

    out = followup_node(state)  # type: ignore[arg-type]
    assert not PII_RE.search(captured_prompts[0])
    assert not PII_RE.search(json.dumps(captured_msgs))
    assert not PII_RE.search(out["messages"][0]["content"])
    assert "9876543210" in original_msg["content"]


def test_fu_04_hindi_devanagari_fallback_and_hinglish_prompt_rule(monkeypatch):
    state_bus_store.clear()
    captured_prompts: List[str] = []

    def fake_llm(system_prompt, messages, **kwargs):
        captured_prompts.append(system_prompt)
        return "Offline English fallback."

    monkeypatch.setattr(followup_agent, "call_llm_with_fallback", fake_llm)

    out_hi = followup_node({"messages": [{"role": "user", "content": "मेरा mood और progress बताएं।"}]})
    assert DEVANAGARI_RE.search(out_hi["messages"][0]["content"])
    assert "Hinglish" in captured_prompts[0]


def test_fu_05_fabrication_guard_blocks_unverified_metrics_and_clinical_claims_while_keeping_safe_replies(monkeypatch):
    state_bus_store.clear()

    # 1. Unverified metrics hallucination when ds_metrics is empty -> replaced
    monkeypatch.setattr(
        followup_agent,
        "call_llm_with_fallback",
        lambda *a, **kw: "Your 7-day average jumped to 9.2/10 and you completed 14 journal entries!",
    )
    out_fake_metric = followup_node({"messages": [{"role": "user", "content": "How has my mood trend been?"}]})
    assert "9.2/10" not in out_fake_metric["messages"][0]["content"]
    assert "14 journal" not in out_fake_metric["messages"][0]["content"]

    # 2. Clinical diagnosis/prescription claim -> replaced
    monkeypatch.setattr(
        followup_agent,
        "call_llm_with_fallback",
        lambda *a, **kw: "You have clinical depression and I prescribe daily medication.",
    )
    out_clin = followup_node({"messages": [{"role": "user", "content": "Check my mood"}]})
    assert "clinical depression" not in out_clin["messages"][0]["content"].lower()
    assert "prescribe" not in out_clin["messages"][0]["content"].lower()

    # 3. Safe normal reply -> preserved intact
    safe_reply = "Checking in warmly on how your mood and sleep have been this week."
    monkeypatch.setattr(followup_agent, "call_llm_with_fallback", lambda *a, **kw: safe_reply)
    out_safe = followup_node({"messages": [{"role": "user", "content": "Check my mood"}]})
    assert out_safe["messages"][0]["content"] == safe_reply


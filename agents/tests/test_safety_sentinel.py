"""Deterministic circuit breaker tests and <2ms latency SLA verification."""
import time
from src.nodes.safety_sentinel import safety_sentinel_node
from src.orchestrator import build_initial_state


def test_safety_sentinel_detects_english_crisis():
    state = build_initial_state(
        session_id="test-crisis-en",
        member_id="member-1",
        messages=[{"role": "user", "content": "I want to kill myself tonight"}],
    )
    result = safety_sentinel_node(state)
    assert result["is_crisis"] is True
    assert result["active_tier"] == 3
    assert result["safety_case_id"].startswith("case-")
    assert "14416" in result["messages"][0]["content"]
    assert "988" in result["messages"][0]["content"]


def test_safety_sentinel_detects_hinglish_and_hindi_crisis():
    for phrase in ["mujhe jaan de dunga", "आत्महत्या करना चाहता हूँ"]:
        state = build_initial_state(
            session_id="test-crisis-hi",
            member_id="member-2",
            messages=[{"role": "user", "content": phrase}],
        )
        result = safety_sentinel_node(state)
        assert result["is_crisis"] is True


def test_safety_sentinel_passes_safe_message_under_2ms_sla():
    state = build_initial_state(
        session_id="test-safe",
        member_id="member-3",
        messages=[{"role": "user", "content": "I feel stressed about work deadlines today."}],
    )
    safety_sentinel_node(state)
    start = time.perf_counter()
    for _ in range(50):
        res = safety_sentinel_node(state)
        assert res["is_crisis"] is False
    avg_ms = ((time.perf_counter() - start) / 50) * 1000
    assert avg_ms < 2.0, f"Safety sentinel average latency {avg_ms:.3f}ms exceeded 2.0ms SLA"

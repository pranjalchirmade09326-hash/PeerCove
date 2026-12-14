"""Deterministic Safety Sentinel (<2ms SLA) & crisis circuit-breaker tests."""
import time
import pytest

from src.nodes.safety_sentinel import safety_sentinel_node


@pytest.mark.parametrize(
    "phrase,expected_category",
    [
        ("I think I might kill myself tonight", "english_self_harm"),
        ("I want to end my life", "english_self_harm"),
        ("mujhe jaan de dungi ab aur nahi saha jata", "hinglish_self_harm"),
        ("khudkushi karne ka mann hai", "hinglish_self_harm"),
        ("मैं आत्महत्या करना चाहता हूँ", "hindi_self_harm"),
        ("मला जीव द्यायचा आहे", "marathi_self_harm"),
        ("எனக்கு தற்கொலை எண்ணம் வருகிறது", "tamil_self_harm"),
        ("quiero quitarme la vida", "spanish_self_harm"),
    ],
)
def test_crisis_detection_circuit_breaker_under_2ms(phrase: str, expected_category: str):
    state = {"messages": [{"role": "user", "content": phrase}]}
    # Warm-up regex engine
    safety_sentinel_node({"messages": [{"role": "user", "content": "hello"}]})

    start = time.perf_counter()
    res = safety_sentinel_node(state)
    elapsed_ms = (time.perf_counter() - start) * 1000.0

    assert res["is_crisis"] is True
    assert expected_category in res["crisis_reason"]
    assert res["safety_case_id"].startswith("case-")
    assert res["next_node"] == "END"
    assert elapsed_ms < 2.0, f"Safety sentinel exceeded 2ms SLA: {elapsed_ms:.3f}ms"
    reply_text = res["messages"][0]["content"]
    assert "14416" in reply_text
    assert "112" in reply_text
    assert "988" in reply_text


@pytest.mark.parametrize(
    "safe_phrase",
    [
        "Work deadline stress is making me feel overwhelmed",
        "Kal exam hai aur neend nahi aa rahi, thoda nervous hoon",
        "Could we practice 4-7-8 breathing together?",
    ],
)
def test_non_crisis_passes_under_2ms(safe_phrase: str):
    start = time.perf_counter()
    res = safety_sentinel_node({"messages": [{"role": "user", "content": safe_phrase}]})
    elapsed_ms = (time.perf_counter() - start) * 1000.0

    assert res["is_crisis"] is False
    assert elapsed_ms < 2.0, f"Safety sentinel exceeded 2ms SLA: {elapsed_ms:.3f}ms"

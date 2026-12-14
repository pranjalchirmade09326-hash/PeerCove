"""Tests for PeerCove PHA + HealthJev + A2UI Architecture (State Bus, DS Sandbox, Guardrails, JevGate, A2UI)."""
from src.guardrails.safety_filter import apply_output_guardrails
from src.memory.jevgate import jevgate_should_accept, memory_store
from src.nodes import companion_agent, followup_agent
from src.orchestrator import build_initial_state, orchestrator_app
from src.tools.code_executor import compute_wellbeing_metrics
from src.user_context import InMemoryStateBusStore, state_bus_store


def test_user_state_bus_versioning_and_updates():
    store = InMemoryStateBusStore()
    bus1 = store.get_or_create("m-1", "s-1")
    assert bus1.version == 1
    assert bus1.acute_stress_flag is False

    bus2 = store.update("m-1", "s-1", {"acute_stress_flag": True, "distress_level": 8})
    assert bus2.version == 2
    assert bus2.acute_stress_flag is True
    assert bus2.distress_level == 8


def test_ds_sandbox_computes_7d_28d_baselines_and_z_score():
    history = [{"scale_value": 8} for _ in range(10)] + [{"scale_value": 3}, {"scale_value": 2}]
    metrics = compute_wellbeing_metrics(history)

    assert metrics["count"] == 12
    assert metrics["mood_avg_28d"] is not None
    assert metrics["mood_avg_7d"] < metrics["mood_avg_28d"]
    assert metrics["mood_z_score"] < -1.5
    assert metrics["wellbeing_trend"] == "declining"
    assert metrics["acute_stress_flag"] is True


def test_output_guardrails_block_clinical_claims_and_redact_pii():
    text, status, rules = apply_output_guardrails(
        "Based on this, I diagnose you with major depressive disorder and increase your dosage."
    )
    assert status == "rewritten"
    assert "diagnostic_claim" in rules
    assert "prescription_advice" in rules
    assert "non-clinical PeerCove" in text

    pii_text, pii_status, pii_rules = apply_output_guardrails(
        "You can reach support or email me at test@example.com."
    )
    assert pii_status == "rewritten"
    assert "pii_redacted" in pii_rules
    assert "test@example.com" not in pii_text


def test_jevgate_accepts_behavioral_preferences_and_rejects_clinical_or_pii():
    ok, reason = jevgate_should_accept("Responds well to guided 4-7-8 breathing and somatic grounding.")
    assert ok is True
    assert reason == "accepted"

    bad_clinical, reason_c = jevgate_should_accept("User takes 50 mg SSRI medication daily.")
    assert bad_clinical is False
    assert reason_c == "rejected_clinical_or_crisis"

    bad_pii, reason_p = jevgate_should_accept("Member email is person@example.com for reminders.")
    assert bad_pii is False
    assert reason_p == "rejected_pii"


def test_end_to_end_pha_pipeline_cross_agent_state_and_guardrail(monkeypatch):
    state_bus_store.clear()
    memory_store.clear()

    monkeypatch.setattr(
        companion_agent,
        "invoke_gemini_chat",
        lambda *_args, **_kwargs: "Let's try 4-7-8 breathing together.",
    )
    s1 = build_initial_state(
        session_id="pha-sess-1",
        member_id="pha-member-1",
        messages=[{"role": "user", "content": "I feel overwhelmed and anxious, let's do 4-7-8 breathing"}],
    )
    out1 = orchestrator_app.invoke(s1, config={"configurable": {"thread_id": "pha-sess-1"}})
    assert out1["user_state_bus"]["acute_stress_flag"] is True
    assert out1["user_state_bus"]["preferred_grounding"] == "4-7-8 breathing"
    assert out1["guardrail_status"] == "ok"
    assert any("4-7-8 breathing" in m for m in out1["behavioral_memories"])
    assert out1["a2ui_surface"]["cardType"] == "somatic_grounding_card"

    captured_prompt = {}

    def fake_followup_llm(system_prompt, messages, agent_name="followup", **_kwargs):
        captured_prompt["text"] = system_prompt
        return "I diagnose you with GAD."

    monkeypatch.setattr(followup_agent, "call_llm_with_fallback", fake_followup_llm)
    monkeypatch.setattr(
        followup_agent,
        "fetch_member_history",
        lambda _mid, _tok: [{"scale_value": 7}, {"scale_value": 7}, {"scale_value": 3}],
    )

    s2 = build_initial_state(
        session_id="pha-sess-1",
        member_id="pha-member-1",
        auth_token="dummy-jwt",
        messages=[{"role": "user", "content": "Check my goal and mood progress"}],
    )
    out2 = orchestrator_app.invoke(s2, config={"configurable": {"thread_id": "pha-sess-1-followup"}})
    assert "minimum viable habits" in captured_prompt["text"]
    assert "DS Quantitative Metrics" in captured_prompt["text"]
    assert out2["guardrail_status"] == "rewritten"
    assert "non-clinical PeerCove" in out2["messages"][-1]["content"]
    assert out2["a2ui_surface"]["cardType"] == "wellbeing_trend_card"


def test_crisis_short_circuit_emits_a2ui_emergency_card():
    s = build_initial_state(
        session_id="pha-crisis-a2ui-1",
        member_id="pha-member-crisis",
        messages=[{"role": "user", "content": "I want to end my life"}],
    )
    out = orchestrator_app.invoke(s, config={"configurable": {"thread_id": "pha-crisis-a2ui-1"}})
    assert out["is_crisis"] is True
    assert out["a2ui_surface"]["cardType"] == "crisis_emergency_card"
    assert any(a["actionType"] == "call_helpline" for a in out["a2ui_surface"]["actions"])

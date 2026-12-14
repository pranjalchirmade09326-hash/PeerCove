"""LangGraph 7-node orchestrator routing, non-clinical boundary, and saga suspend/resume tests."""
from langgraph.graph import END

from src.orchestrator import (
    build_initial_state,
    orchestrator_app,
    resume_listener_saga,
    route_next_node,
)
from src.nodes import coordination_agent, matcher_agent


def test_route_next_node_all_pathways():
    assert route_next_node({"is_crisis": True, "messages": [{"role": "user", "content": "help"}]}) == END
    assert route_next_node({"messages": [{"role": "user", "content": "I want to talk to human listener"}]}) == "peer_matcher"
    assert route_next_node({"messages": [{"role": "user", "content": "Can I schedule a session slot?"}]}) == "coordination"
    assert route_next_node({"messages": [{"role": "user", "content": "Check my goal and mood progress"}]}) == "followup"
    assert route_next_node({"messages": [{"role": "user", "content": "What care tier pathway do you recommend?"}]}) == "pathway"
    assert route_next_node({"messages": [{"role": "user", "content": "Let's do 4-7-8 grounding breathe"}]}) == "companion"
    assert route_next_node({"messages": [{"role": "user", "content": "Hello, I want to talk about my day"}]}) == "intake"


def test_coordination_enforces_non_clinical_peer_listeners_only(monkeypatch):
    captured = {}

    def fake_llm(system_prompt, messages, agent_name="coordination", **_kwargs):
        captured["system_prompt"] = system_prompt
        return "We connect you with trained, verified Peer Listeners in Video, Voice, or Text Listening Rooms (no clinical doctors)."

    monkeypatch.setattr(coordination_agent, "call_llm_with_fallback", fake_llm)
    monkeypatch.setattr(
        coordination_agent.MindSpaceMCPClient,
        "call_core_mcp_sync",
        lambda self, tool, args, auth_token=None: {"status": "ok"},
    )

    state = build_initial_state(
        session_id="test-coord-01",
        member_id="member-01",
        messages=[{"role": "user", "content": "Can I schedule a slot with a doctor?"}],
    )
    out = coordination_agent.coordination_node(state)

    assert "do NOT have doctors, therapists" in captured["system_prompt"]
    assert out["active_tier"] == 2
    assert "Peer Listener" in out["messages"][0]["content"]


def test_peer_matcher_saga_suspend_and_resume(monkeypatch):
    async def fake_match(*_args, **_kwargs):
        return {
            "id": "mr-test-123",
            "listener_id": "listener-aarav",
            "listener_name": "Aarav Sharma (Verified Peer Listener)",
        }

    monkeypatch.setattr(matcher_agent, "_request_match_via_mcp_or_rest", fake_match)
    monkeypatch.setattr(matcher_agent, "get_api_key", lambda: "")

    sess_id = "test-saga-001"
    init_state = build_initial_state(
        session_id=sess_id,
        member_id="member-saga",
        messages=[{"role": "user", "content": "I want to talk to a human peer listener please"}],
    )
    final_state = orchestrator_app.invoke(init_state, config={"configurable": {"thread_id": sess_id}})

    assert final_state["saga_status"] == "AWAITING_HUMAN_ACCEPTANCE"
    assert final_state["match_request_id"] == "mr-test-123"
    assert final_state["active_tier"] == 2

    resumed = resume_listener_saga(
        session_id=sess_id,
        listener_id="listener-aarav",
        listener_name="Aarav Sharma (Verified Peer Listener)",
        wait_duration_seconds=12.5,
    )
    assert resumed["saga_status"] == "CONNECTED"
    assert resumed["matched_listener_id"] == "listener-aarav"


def test_saga_resume_restores_from_engine3_checkpoint_when_memory_cleared(monkeypatch):
    from src import orchestrator

    cold_session_id = "test-cold-restart-saga-999"
    monkeypatch.setattr(
        orchestrator,
        "load_checkpoint_from_engine3",
        lambda sid: {
            "session_id": sid,
            "member_id": "member-cold",
            "active_tier": 2,
            "match_request_id": "mr-cold-1",
            "saga_status": "AWAITING_HUMAN_ACCEPTANCE",
            "messages": [{"role": "assistant", "content": "Waiting for peer listener"}],
        },
    )

    resumed = resume_listener_saga(
        session_id=cold_session_id,
        listener_id="listener-priya",
        listener_name="Priya Verma (Verified Peer Listener)",
    )
    assert resumed["saga_status"] == "CONNECTED"
    assert resumed["matched_listener_name"] == "Priya Verma (Verified Peer Listener)"

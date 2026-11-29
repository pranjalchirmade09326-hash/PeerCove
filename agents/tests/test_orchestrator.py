"""LangGraph state transition, routing, and human-in-the-loop saga checkpoint tests."""
from langgraph.graph import END
from src.orchestrator import (
    build_initial_state,
    orchestrator_app,
    resume_listener_saga,
    route_next_node,
)


def test_route_next_node_stepped_care_routing():
    assert route_next_node({"is_crisis": True, "messages": []}) == END
    assert (
        route_next_node(
            {"is_crisis": False, "messages": [{"role": "user", "content": "Can I talk to human?"}]}
        )
        == "peer_matcher"
    )
    assert (
        route_next_node(
            {"is_crisis": False, "messages": [{"role": "user", "content": "Please schedule a therapist"}]}
        )
        == "coordination"
    )
    assert (
        route_next_node(
            {"is_crisis": False, "messages": [{"role": "user", "content": "I want a mood check-in"}]}
        )
        == "followup"
    )
    assert (
        route_next_node(
            {"is_crisis": False, "messages": [{"role": "user", "content": "Help me breathe and calm down"}]}
        )
        == "companion"
    )
    assert (
        route_next_node(
            {"is_crisis": False, "messages": [{"role": "user", "content": "What are my pathway options?"}]}
        )
        == "pathway"
    )
    assert (
        route_next_node(
            {"is_crisis": False, "messages": [{"role": "user", "content": "Hello, I just want to chat"}]}
        )
        == "intake"
    )


def test_orchestrator_crisis_short_circuits_llm():
    state = build_initial_state(
        session_id="sess-crisis-graph",
        member_id="member-crisis",
        messages=[{"role": "user", "content": "I want to end my life"}],
    )
    final_state = orchestrator_app.invoke(
        state, config={"configurable": {"thread_id": "sess-crisis-graph"}}
    )
    assert final_state["is_crisis"] is True
    assert final_state["safety_case_id"] is not None
    assert "14416" in final_state["messages"][-1]["content"]


def test_peer_matcher_saga_suspend_and_resume():
    sess_id = "sess-saga-001"
    state = build_initial_state(
        session_id=sess_id,
        member_id="member-saga",
        messages=[{"role": "user", "content": "I want to talk to a peer listener"}],
    )
    suspended = orchestrator_app.invoke(
        state, config={"configurable": {"thread_id": sess_id}}
    )
    assert suspended["saga_status"] == "AWAITING_HUMAN_ACCEPTANCE"
    assert suspended["active_tier"] == 2
    assert suspended["match_request_id"] is not None

    resumed = resume_listener_saga(
        session_id=sess_id,
        listener_id="listener-99",
        listener_name="Priya Verma",
        wait_duration_seconds=12.5,
    )
    assert resumed["saga_status"] == "CONNECTED"
    assert resumed["matched_listener_id"] == "listener-99"
    assert resumed["matched_listener_name"] == "Priya Verma"
    assert "Listener Connected!" in resumed["messages"][-1]["content"]

"""
LangGraph Central Orchestrator State Graph.
Connects all 7 subagent nodes with conditional state routing, deterministic
safety circuit breaker, and MemorySaver checkpointing for human-in-the-loop sagas.
"""
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

# Ensure agents directory is in sys.path
agents_dir = str(Path(__file__).resolve().parent.parent)
if agents_dir not in sys.path:
    sys.path.insert(0, agents_dir)

from langgraph.graph import StateGraph, END
from langgraph.checkpoint.memory import MemorySaver

from src.state import MindSpaceAgentState
from src.nodes.safety_sentinel import safety_sentinel_node
from src.nodes.intake_agent import intake_node
from src.nodes.pathway_agent import pathway_node
from src.nodes.companion_agent import companion_node
from src.nodes.matcher_agent import matcher_node
from src.nodes.coordination_agent import coordination_node
from src.nodes.followup_agent import followup_node
from src.observability.metrics import SAGA_STATE_GAUGE, SAGA_WAIT_DURATION


def build_initial_state(
    session_id: str,
    member_id: str,
    messages: List[Dict[str, Any]],
    auth_token: Optional[str] = None,
    active_tier: int = 1,
    locale: str = "en",
) -> MindSpaceAgentState:
    """Builds a complete MindSpaceAgentState dictionary with safe defaults."""
    return {
        "session_id": session_id,
        "member_id": member_id,
        "auth_token": auth_token,
        "locale": locale,
        "messages": messages,
        "active_tier": active_tier,
        "primary_concerns": [],
        "triage_score": None,
        "is_crisis": False,
        "crisis_reason": None,
        "safety_case_id": None,
        "match_request_id": None,
        "matched_listener_id": None,
        "matched_listener_name": None,
        "saga_status": None,
        "next_node": "",
    }


def route_next_node(state: MindSpaceAgentState) -> str:
    """Evaluates state conditions to determine the next subagent node."""
    # 1. Immediate exit if safety sentinel tripped
    if state.get("is_crisis"):
        return END

    last_user_text = ""
    for m in reversed(state.get("messages", [])):
        if m.get("role") == "user":
            last_user_text = str(m.get("content", "")).lower()
            break

    # 2. Stepped-care triage routing across all specialized subagents (English + Hinglish)
    if any(
        k in last_user_text
        for k in [
            "talk to human",
            "peer listener",
            "real person",
            "call someone",
            "volunteer",
            "kisise baat",
            "kisi se baat",
            "baat karni",
            "insan se",
            "human se",
            "listener se",
            "connect me to someone",
        ]
    ):
        return "peer_matcher"
    elif any(
        k in last_user_text
        for k in ["schedule", "book", "appointment", "therapist", "doctor", "slot", "session book"]
    ):
        return "coordination"
    elif any(
        k in last_user_text
        for k in ["follow up", "followup", "check-in", "checkin", "goal", "progress", "mood"]
    ):
        return "followup"
    elif any(
        k in last_user_text
        for k in ["pathway", "options", "next step", "recommend", "tier"]
    ):
        return "pathway"
    elif any(
        k in last_user_text
        for k in [
            "breathe",
            "grounding",
            "journal",
            "reflection",
            "calm",
            "anxious",
            "overwhelm",
            "stress",
            "tension",
            "exam",
            "nervous",
            "ghabrahat",
            "bechaini",
            "akela",
            "lonely",
        ]
    ):
        return "companion"
    else:
        return "intake"


# Initialize StateGraph with the shared state schema
graph_builder = StateGraph(MindSpaceAgentState)

# Register all 7 Subagent Nodes
graph_builder.add_node("safety_sentinel", safety_sentinel_node)
graph_builder.add_node("intake", intake_node)
graph_builder.add_node("pathway", pathway_node)
graph_builder.add_node("companion", companion_node)
graph_builder.add_node("peer_matcher", matcher_node)
graph_builder.add_node("coordination", coordination_node)
graph_builder.add_node("followup", followup_node)

# Set Entry Point
graph_builder.set_entry_point("safety_sentinel")

# Define Conditional Edges from Safety Sentinel
graph_builder.add_conditional_edges(
    "safety_sentinel",
    route_next_node,
    {
        END: END,
        "peer_matcher": "peer_matcher",
        "coordination": "coordination",
        "followup": "followup",
        "pathway": "pathway",
        "companion": "companion",
        "intake": "intake",
    },
)

# Connect Workers to End of Cycle
graph_builder.add_edge("intake", END)
graph_builder.add_edge("pathway", END)
graph_builder.add_edge("companion", END)
graph_builder.add_edge("peer_matcher", END)
graph_builder.add_edge("coordination", END)
graph_builder.add_edge("followup", END)

def create_checkpointer():
    """
    Creates the LangGraph checkpointer based on CHECKPOINTER_BACKEND (memory | postgres | redis).
    Falls back to MemorySaver if external checkpointer packages or URIs are unavailable.
    """
    backend = os.getenv("CHECKPOINTER_BACKEND", "memory").strip().lower()
    uri = os.getenv("CHECKPOINTER_URI", "").strip()

    if backend == "postgres" and uri:
        try:
            from langgraph.checkpoint.postgres import PostgresSaver  # type: ignore

            return PostgresSaver.from_conn_string(uri)
        except Exception:
            pass
    elif backend == "redis" and uri:
        try:
            from langgraph.checkpoint.redis import RedisSaver  # type: ignore

            return RedisSaver.from_conn_string(uri)
        except Exception:
            pass

    return MemorySaver()


# Compile with checkpointer for stateful session resumability
checkpointer = create_checkpointer()
orchestrator_app = graph_builder.compile(checkpointer=checkpointer)


def _checkpoint_api_base() -> str:
    gateway = os.getenv(
        "MCP_GATEWAY_URL",
        f"{os.getenv('CORE_API_URL', 'http://localhost:8080').rstrip('/')}/mcp/call",
    )
    return gateway.rsplit("/mcp/call", 1)[0] + "/api/v1/orchestration/checkpoints"


def load_checkpoint_from_engine3(session_id: str) -> Optional[Dict[str, Any]]:
    """Loads a persisted LangGraph thread checkpoint from Engine 3 PostgreSQL (zero direct SQL)."""
    try:
        import httpx

        url = f"{_checkpoint_api_base()}/{session_id}"
        with httpx.Client(timeout=1.2) as client:
            res = client.get(url)
            if res.status_code == 200:
                data = res.json()
                if data.get("found") and isinstance(data.get("state_json"), dict):
                    return data["state_json"]
    except Exception:
        pass
    return None


def resume_listener_saga(
    session_id: str,
    listener_id: str,
    listener_name: str,
    wait_duration_seconds: float = 0.0,
) -> Dict[str, Any]:
    """
    Rehydrates a suspended LangGraph checkpoint when a volunteer listener accepts
    a match request, transitioning saga_status to CONNECTED.
    Falls back to Engine 3 persisted checkpoint if in-memory MemorySaver was restarted.
    """
    config = {"configurable": {"thread_id": session_id}}
    snapshot = orchestrator_app.get_state(config)
    values = dict(snapshot.values) if snapshot and snapshot.values else {}

    if not values:
        restored = load_checkpoint_from_engine3(session_id)
        if restored:
            orchestrator_app.update_state(config, restored)
            values = restored

    if not values:
        raise KeyError(f"No checkpoint found for session_id '{session_id}'")

    update_payload = {
        "matched_listener_id": listener_id,
        "matched_listener_name": listener_name,
        "saga_status": "CONNECTED",
        "messages": [
            {
                "role": "assistant",
                "content": f"Listener Connected! **{listener_name}** has joined your secure consultation room.",
            }
        ],
    }
    orchestrator_app.update_state(config, update_payload)

    try:
        current_val = SAGA_STATE_GAUGE._value.get()
        if current_val > 0:
            SAGA_STATE_GAUGE.dec()
    except Exception:
        pass

    if wait_duration_seconds > 0:
        SAGA_WAIT_DURATION.observe(wait_duration_seconds)

    refreshed = orchestrator_app.get_state(config)
    return dict(refreshed.values)

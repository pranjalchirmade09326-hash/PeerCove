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
from src.user_context import state_bus_store
from src.nodes.safety_sentinel import safety_sentinel_node
from src.nodes.intake_agent import intake_node
from src.nodes.pathway_agent import pathway_node
from src.nodes.companion_agent import companion_node
from src.nodes.matcher_agent import matcher_node
from src.nodes.coordination_agent import coordination_node
from src.nodes.followup_agent import followup_node
from src.nodes.llm_client import _detect_language
from src.tools.code_executor import compute_wellbeing_metrics
from src.tools.core_tools import fetch_member_history
from src.tools.mcp_client import get_internal_service_headers, resolve_mcp_gateway_url
from src.auth import _is_loopback_url
from src.guardrails.safety_filter import output_guardrail_node
from src.a2ui.surface_composer import a2ui_composer_node
from src.memory.jevgate import jevgate_memory_node, memory_store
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
        "user_state_bus": {},
        "ds_metrics": {},
        "behavioral_memories": [],
        "intent": "",
        "guardrail_status": "ok",
        "a2ui_surface": None,
        "active_node": "",
        "sentinel_latency_ms": 0.0,
        "next_node": "",
    }


def _extract_last_user_text(state: MindSpaceAgentState) -> str:
    for m in reversed(state.get("messages", [])):
        if m.get("role") == "user":
            return str(m.get("content", ""))
    return ""


def context_hydration_node(state: MindSpaceAgentState) -> Dict[str, Any]:
    """
    PHA Step 1 & 3 (Ingestion, Shared User State Bus & DS Sandbox Hydration).
    Hydrates the Shared User State Bus, retrieves HealthJev behavioral memories,
    and executes the isolated DS Python runner if mood history is available.
    """
    member_id = state.get("member_id", "anon-member")
    session_id = state.get("session_id", "default-session")
    last_user_text = _extract_last_user_text(state)
    lower = last_user_text.lower()

    bus_updates: Dict[str, Any] = {
        "active_tier": state.get("active_tier", 1),
    }
    if last_user_text:
        bus_updates["preferred_language"] = _detect_language(last_user_text)

    if any(
        k in lower
        for k in (
            "overwhelm", "panic", "anxious", "stress", "burnout",
            "ghabrahat", "bechaini", "tension", "pareshan",
        )
    ):
        bus_updates["acute_stress_flag"] = True
        bus_updates["distress_level"] = 7

    if any(k in lower for k in ("sleep", "neend", "insomnia", "tired", "exhausted")):
        bus_updates["sleep_debt_flag"] = True

    ds_metrics: Dict[str, Any] = dict(state.get("ds_metrics") or {})
    auth_token = state.get("auth_token")
    if member_id and auth_token and not ds_metrics:
        try:
            import asyncio
            import inspect

            if inspect.iscoroutinefunction(fetch_member_history):
                history = asyncio.run(
                    asyncio.wait_for(fetch_member_history(member_id, auth_token), timeout=1.2)
                )
            else:
                history = fetch_member_history(member_id, auth_token)
            if history:
                ds_metrics = compute_wellbeing_metrics(history)
                for k in ("mood_avg_7d", "mood_avg_28d", "mood_z_score", "wellbeing_trend"):
                    if ds_metrics.get(k) is not None:
                        bus_updates[k] = ds_metrics[k]
                if ds_metrics.get("acute_stress_flag"):
                    bus_updates["acute_stress_flag"] = True
        except Exception:
            pass

    bus = state_bus_store.update(member_id, session_id, bus_updates)
    memories = memory_store.search(member_id, limit=5)

    routed_intent = route_next_node(state)
    return {
        "user_state_bus": bus.model_dump(),
        "ds_metrics": ds_metrics,
        "behavioral_memories": memories,
        "intent": routed_intent if routed_intent != END else "crisis_escalation",
    }


def route_after_sentinel(state: MindSpaceAgentState) -> str:
    """Short-circuits immediately to A2UI emergency card on crisis; otherwise hydrates PHA context."""
    if state.get("is_crisis"):
        return "a2ui_composer"
    return "context_hydration"


def route_after_a2ui(state: MindSpaceAgentState) -> str:
    """Skips JevGate memory distillation on acute crisis turns."""
    if state.get("is_crisis"):
        return END
    return "jevgate_memory"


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
            "breathing",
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

# Register all 7 PeerCove Subagent Nodes + PHA Governance Pipeline Nodes
graph_builder.add_node("safety_sentinel", safety_sentinel_node)
graph_builder.add_node("context_hydration", context_hydration_node)
graph_builder.add_node("intake", intake_node)
graph_builder.add_node("pathway", pathway_node)
graph_builder.add_node("companion", companion_node)
graph_builder.add_node("peer_matcher", matcher_node)
graph_builder.add_node("coordination", coordination_node)
graph_builder.add_node("followup", followup_node)
graph_builder.add_node("output_guardrail", output_guardrail_node)
graph_builder.add_node("a2ui_composer", a2ui_composer_node)
graph_builder.add_node("jevgate_memory", jevgate_memory_node)

# Set Entry Point: Deterministic <2ms Safety Sentinel
graph_builder.set_entry_point("safety_sentinel")

# Short-circuit on crisis to A2UI emergency card; otherwise hydrate PHA Shared User State Bus
graph_builder.add_conditional_edges(
    "safety_sentinel",
    route_after_sentinel,
    {
        "a2ui_composer": "a2ui_composer",
        "context_hydration": "context_hydration",
    },
)

# Route from Context Hydration (Supervisor) to the target PeerCove Subagent
graph_builder.add_conditional_edges(
    "context_hydration",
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

# Connect all 6 active PeerCove Workers -> Output Guardrail -> A2UI Composer -> JevGate Memory -> END
for _worker in ("intake", "pathway", "companion", "peer_matcher", "coordination", "followup"):
    graph_builder.add_edge(_worker, "output_guardrail")

graph_builder.add_edge("output_guardrail", "a2ui_composer")
graph_builder.add_conditional_edges(
    "a2ui_composer",
    route_after_a2ui,
    {
        END: END,
        "jevgate_memory": "jevgate_memory",
    },
)
graph_builder.add_edge("jevgate_memory", END)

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
    gateway = resolve_mcp_gateway_url()
    return gateway.rstrip("/").rsplit("/mcp/call", 1)[0] + "/api/v1/orchestration/checkpoints"


def load_checkpoint_from_engine3(session_id: str) -> Optional[Dict[str, Any]]:
    """Loads a persisted LangGraph thread checkpoint from Engine 3 PostgreSQL (zero direct SQL)."""
    try:
        import httpx

        url = f"{_checkpoint_api_base()}/{session_id}"
        headers = get_internal_service_headers()
        with httpx.Client(timeout=1.2, trust_env=not _is_loopback_url(url)) as client:
            res = client.get(url, headers=headers)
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

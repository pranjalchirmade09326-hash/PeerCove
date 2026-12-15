"""
Support Pathway Agent Node (Stepped-Care Triage & Tier Assignment).

Evaluates member distress signals and explicit preferences to assign
Tier 1 (AI-Guided Self-Help) or Tier 2 (Verified Peer Listener Support & Listening Room Coordination),
while reserving acute self-harm escalation for Safety Sentinel emergency helplines.
"""
from src.state import MindSpaceAgentState
from src.user_context import state_bus_store
from src.nodes.llm_client import call_llm_with_fallback
from src.tools.mcp_client import MindSpaceMCPClient
from src.observability.tracer import trace_agent_execution


@trace_agent_execution("pathway")
def pathway_node(state: MindSpaceAgentState) -> dict:
    """Evaluates distress severity and preferences to recommend a stepped-care pathway."""
    messages = state.get("messages", [])
    last_user = ""
    for m in reversed(messages):
        if m.get("role") == "user":
            last_user = m.get("content", "").lower()
            break

    if any(k in last_user for k in ["schedule", "book", "slot", "appointment", "therapist", "doctor", "counselor", "clinical"]):
        tier = 2
        next_step = "coordination"
    elif any(k in last_user for k in ["listener", "peer", "human", "someone to talk", "kisise baat", "baat karni"]):
        tier = 2
        next_step = "peer_matcher"
    else:
        tier = 1
        next_step = "companion"

    bus = state.get("user_state_bus") or {}
    mcp = MindSpaceMCPClient(timeout_seconds=0.8, max_retries=0)
    distress_level = 7 if bus.get("acute_stress_flag") else (6 if tier == 2 else 3)
    triage_args = {
        "concerns": state.get("primary_concerns") or ["wellbeing_support"],
        "distress_level": distress_level,
    }
    if state.get("member_id"):
        triage_args["member_id"] = state.get("member_id")
    triage_res = mcp.call_core_mcp_sync(
        "calculate_triage_score",
        triage_args,
        auth_token=state.get("auth_token"),
    )
    if state.get("session_id"):
        tier_args = {"intake_id": state.get("session_id"), "care_tier": tier}
        if state.get("member_id"):
            tier_args["member_id"] = state.get("member_id")
        mcp.call_core_mcp_sync(
            "update_care_tier",
            tier_args,
            auth_token=state.get("auth_token"),
        )
    computed_score = (
        (triage_res or {}).get("result", {}).get("distress_level")
        or state.get("triage_score")
        or (tier * 3)
    )

    system_prompt = (
        "You are PeerCove's Support Pathway Agent. Briefly and warmly explain the recommended "
        f"non-clinical Stepped-Care option (Tier {tier}: AI Self-Help Grounding or Verified Peer Listener Support) "
        "in 2-3 sentences in the exact same language and script the member used (any language supported). "
        "Clarify that PeerCove only provides Peer Listeners (no doctors or therapists) and the member is always in control."
    )
    reply_text = call_llm_with_fallback(
        system_prompt, messages, agent_name="pathway"
    )

    updated_bus = state_bus_store.update(
        state.get("member_id", "anon-member"),
        state.get("session_id", "default-session"),
        {"active_tier": tier, "distress_level": distress_level},
    )

    return {
        "active_node": "pathway",
        "active_tier": tier,
        "triage_score": computed_score,
        "user_state_bus": updated_bus.model_dump(),
        "next_node": next_step,
        "messages": [{"role": "assistant", "content": reply_text}],
    }

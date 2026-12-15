"""
Peer Session Coordination Agent Node.

Assists members with Peer Listener session scheduling options (Video, Voice, or Text
Listening Room) while enforcing strict non-clinical boundaries (no doctors or therapists).
"""
from src.state import MindSpaceAgentState
from src.nodes.llm_client import call_llm_with_fallback
from src.tools.mcp_client import MindSpaceMCPClient
from src.observability.tracer import trace_agent_execution


@trace_agent_execution("coordination")
def coordination_node(state: MindSpaceAgentState) -> dict:
    """Provides structured Peer Listener session scheduling guidance."""
    messages = state.get("messages", [])
    MindSpaceMCPClient(timeout_seconds=0.8, max_retries=0).call_core_mcp_sync(
        "query_provider_availability",
        {"channel": "video"},
        auth_token=state.get("auth_token"),
    )
    system_prompt = (
        "You are PeerCove's Peer Session Coordination Agent. Reply strictly in the exact same language "
        "and script as the member: if they write in English, reply strictly in English only; if they write in Hindi, "
        "reply strictly in Hindi only (never mix English and Hindi). PeerCove is strictly a non-clinical "
        "peer support platform — we do NOT have doctors, therapists, or clinical appointments, "
        "only trained, verified Peer Listeners. Explain their Peer Listening Room scheduling "
        "options (Video, Voice, or Text) in 2-3 warm, clear sentences, and invite them to click "
        "the 'Schedule Session' button to pick a Peer Listener and time slot."
    )
    reply_text = call_llm_with_fallback(
        system_prompt, messages, agent_name="coordination"
    )

    return {
        "active_node": "coordination",
        "active_tier": 2,
        "next_node": "END",
        "messages": [{"role": "assistant", "content": reply_text}],
    }

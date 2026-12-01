"""
Autonomous Follow-up Agent Node.

Supports longitudinal mood check-ins, personal wellbeing goal progress,
and gentle reflection continuity across sessions.
"""
import asyncio
import inspect
import logging

from src.state import MindSpaceAgentState
from src.nodes.llm_client import call_llm_with_fallback
from src.observability.tracer import trace_agent_execution
from src.tools.core_tools import fetch_member_history

logger = logging.getLogger(__name__)


def _load_member_history_nonblocking(member_id: str, auth_token: str) -> str:
    """Fetch brief longitudinal context when authenticated, capped to stay responsive."""
    if not member_id or not auth_token:
        return ""
    try:
        if inspect.iscoroutinefunction(fetch_member_history):
            history = asyncio.run(asyncio.wait_for(fetch_member_history(member_id, auth_token), timeout=1.5))
        else:
            history = fetch_member_history(member_id, auth_token)
        if history:
            return f"\nRecent member continuity context: {str(history)[:400]}"
    except Exception as exc:
        logger.debug(f"[followup] Skipping member history fetch: {exc}")
    return ""


@trace_agent_execution("followup")
def followup_node(state: MindSpaceAgentState) -> dict:
    """Guides member check-ins, goal progress, and continuity follow-ups."""
    messages = state.get("messages", [])
    history_context = _load_member_history_nonblocking(
        member_id=state.get("member_id", ""),
        auth_token=state.get("auth_token") or "",
    )
    system_prompt = (
        "You are PeerCove's Follow-up & Continuity Agent. Reply in the exact same language and "
        "script as the member (any language supported). Warmly check in on their recent mood, "
        "sleep, or personal wellbeing goals in 2-3 supportive sentences, and invite them to log "
        f"a quick mood pulse or journal reflection if they'd like.{history_context}"
    )
    reply_text = call_llm_with_fallback(
        system_prompt, messages, agent_name="followup"
    )

    return {
        "active_tier": state.get("active_tier", 1),
        "next_node": "END",
        "messages": [{"role": "assistant", "content": reply_text}],
    }

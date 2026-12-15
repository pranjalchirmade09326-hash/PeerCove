"""
Autonomous Follow-up Agent Node.

Supports longitudinal mood check-ins, personal wellbeing goal progress,
and gentle reflection continuity across sessions.
"""
import asyncio
import inspect
import logging

from src.state import MindSpaceAgentState
from src.user_context import state_bus_store
from src.nodes.llm_client import call_llm_with_fallback
from src.observability.tracer import trace_agent_execution
from src.tools.code_executor import compute_wellbeing_metrics
from src.tools.core_tools import fetch_member_history

logger = logging.getLogger(__name__)


def _load_member_history_and_metrics(
    member_id: str, auth_token: str
) -> tuple[str, dict]:
    """Fetch longitudinal context and compute DS metrics in isolated Python sandbox."""
    if not member_id or not auth_token:
        return ("", {})
    try:
        if inspect.iscoroutinefunction(fetch_member_history):
            history = asyncio.run(
                asyncio.wait_for(fetch_member_history(member_id, auth_token), timeout=1.5)
            )
        else:
            history = fetch_member_history(member_id, auth_token)
        if history:
            metrics = compute_wellbeing_metrics(history) if isinstance(history, list) else {}
            summary = f"\nRecent member continuity context: {str(history)[:300]}"
            if metrics.get("count", 0) > 0:
                summary += (
                    f"\nDS Quantitative Metrics: 7d_avg={metrics.get('mood_avg_7d')}, "
                    f"28d_avg={metrics.get('mood_avg_28d')}, "
                    f"z_score={metrics.get('mood_z_score')}, "
                    f"trend={metrics.get('wellbeing_trend')}"
                )
            return (summary, metrics)
    except Exception as exc:
        logger.debug(f"[followup] Skipping member history fetch: {exc}")
    return ("", {})


@trace_agent_execution("followup")
def followup_node(state: MindSpaceAgentState) -> dict:
    """Guides member check-ins, goal progress, and continuity follow-ups."""
    messages = state.get("messages", [])
    ds_metrics = dict(state.get("ds_metrics") or {})
    history_context, computed_metrics = _load_member_history_and_metrics(
        member_id=state.get("member_id", ""),
        auth_token=state.get("auth_token") or "",
    )
    if computed_metrics:
        ds_metrics = computed_metrics

    bus = dict(state.get("user_state_bus") or {})
    acute_stress = bool(bus.get("acute_stress_flag") or ds_metrics.get("acute_stress_flag"))
    if ds_metrics:
        updated_bus = state_bus_store.update(
            state.get("member_id", "anon-member"),
            state.get("session_id", "default-session"),
            {
                "mood_avg_7d": ds_metrics.get("mood_avg_7d"),
                "mood_avg_28d": ds_metrics.get("mood_avg_28d"),
                "mood_z_score": ds_metrics.get("mood_z_score"),
                "wellbeing_trend": ds_metrics.get("wellbeing_trend", "insufficient_data"),
                "acute_stress_flag": acute_stress,
            },
        )
        bus = updated_bus.model_dump()

    stress_coaching_note = ""
    if acute_stress:
        stress_coaching_note = (
            "\nPHA Cross-Agent Arbitration: acute_stress_flag=True. "
            "Scale goals down to 'minimum viable habits' (tiny, low-friction 2-minute steps) "
            "using warm Motivational Interviewing."
        )

    system_prompt = (
        "You are PeerCove's Follow-up & Continuity Agent. Reply strictly in the exact same language and "
        "script as the member: if they write in English, reply strictly in English only; if they write in Hindi, "
        "reply strictly in Hindi only (never mix English and Hindi). Warmly check in on their recent mood, "
        "sleep, or personal wellbeing goals in 2-3 supportive sentences, and invite them to log "
        f"a quick mood pulse or journal reflection if they'd like.{history_context}{stress_coaching_note}"
    )
    reply_text = call_llm_with_fallback(
        system_prompt, messages, agent_name="followup"
    )

    return {
        "active_node": "followup",
        "active_tier": state.get("active_tier", 1),
        "ds_metrics": ds_metrics,
        "user_state_bus": bus,
        "next_node": "END",
        "messages": [{"role": "assistant", "content": reply_text}],
    }

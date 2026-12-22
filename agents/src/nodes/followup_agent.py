"""
Autonomous Follow-up Agent Node.

Supports longitudinal mood check-ins, personal wellbeing goal progress,
and gentle reflection continuity across sessions.
"""
import asyncio
import concurrent.futures
import inspect
import logging
import re
from typing import Any, Dict, List

from src.state import MindSpaceAgentState
from src.user_context import state_bus_store
from src.nodes.llm_client import call_llm_with_fallback
from src.observability.tracer import trace_agent_execution
from src.observability.redactor import PIIRedactor
from src.tools.code_executor import compute_wellbeing_metrics
from src.tools.core_tools import fetch_member_history

logger = logging.getLogger(__name__)

_HAS_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_CLINICAL_CLAIM_RE = re.compile(
    r"\b(?:you have|diagnosed with|diagnosis of|prescribe|medication)\b",
    re.I,
)
_UNVERIFIED_METRIC_CLAIM_RE = re.compile(
    r"\b(?:7-day average|jumped to \d|completed \d+ journal)\b",
    re.I,
)


def _coerce_content(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, list):
        parts: List[str] = []
        for item in content:
            if isinstance(item, dict):
                text = item.get("text")
                if text is not None:
                    parts.append(str(text))
            elif item is not None:
                parts.append(str(item))
        return " ".join(parts).strip()
    return str(content)


def _sanitize_messages(raw_messages: Any) -> List[Dict[str, str]]:
    if not isinstance(raw_messages, (list, tuple)):
        return []
    sanitized: List[Dict[str, str]] = []
    for m in raw_messages:
        if not isinstance(m, dict):
            continue
        role = str(m.get("role") or "user")
        content = PIIRedactor.redact_text(_coerce_content(m.get("content")))
        sanitized.append({"role": role, "content": content})
    return sanitized


def _extract_last_user_msg(messages: List[Dict[str, str]]) -> str:
    for m in reversed(messages):
        if m.get("role") == "user":
            return m.get("content", "")
    return ""


def _sanitize_history_summary(history: Any) -> str:
    if isinstance(history, list):
        notes: List[str] = []
        for item in history[-3:]:
            if isinstance(item, dict) and item.get("note"):
                notes.append(PIIRedactor.redact_text(str(item["note"])[:80]))
        note_str = f", recent_notes={notes}" if notes else ""
        return PIIRedactor.redact_text(f"entries={len(history)}{note_str}")
    return PIIRedactor.redact_text(str(history)[:200])


def _load_member_history_and_metrics(
    member_id: str, auth_token: str
) -> tuple[str, dict]:
    """Fetch longitudinal context and compute DS metrics safely (sync or active event loop)."""
    if not member_id or not auth_token:
        return ("", {})
    try:
        if inspect.iscoroutinefunction(fetch_member_history):
            async def _run_fetch() -> Any:
                return await asyncio.wait_for(
                    fetch_member_history(member_id, auth_token), timeout=1.5
                )

            try:
                asyncio.get_running_loop()
                in_running_loop = True
            except RuntimeError:
                in_running_loop = False

            if in_running_loop:
                with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                    history = pool.submit(lambda: asyncio.run(_run_fetch())).result(timeout=1.8)
            else:
                history = asyncio.run(_run_fetch())
        else:
            history = fetch_member_history(member_id, auth_token)

        if history:
            metrics = compute_wellbeing_metrics(history) if isinstance(history, list) else {}
            if not isinstance(metrics, dict):
                metrics = {}
            summary = f"\nRecent member continuity context: {_sanitize_history_summary(history)}"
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


def _deterministic_fallback(is_hindi: bool, ds_metrics: Dict[str, Any], acute_stress: bool) -> str:
    has_metrics = bool(ds_metrics.get("count", 0) > 0 and ds_metrics.get("mood_avg_7d") is not None)
    if is_hindi:
        if acute_stress:
            return (
                "आपके हाल के मूड और नींद के बारे में पूछने के लिए यह एक सौम्य चेक-इन है। "
                "अभी बड़े लक्ष्यों के बजाय छोटे, आसान 2-मिनट के कदमों पर ध्यान दें। "
                "यदि आप चाहें तो एक छोटा मूड पल्स या जर्नल रिफ्लेक्शन साझा कर सकते हैं।"
            )
        trend_note = (
            f" आपका हाल का 7-दिन का औसत मूड {ds_metrics.get('mood_avg_7d')} रहा है।"
            if has_metrics
            else ""
        )
        return (
            "आपके हाल के मूड, नींद और व्यक्तिगत लक्ष्यों के बारे में पूछने के लिए यह चेक-इन है।"
            f"{trend_note} यदि आप चाहें तो एक छोटा मूड पल्स या जर्नल रिफ्लेक्शन लॉग कर सकते हैं।"
        )

    if acute_stress:
        return (
            "Checking in gently on how your mood and sleep have been lately. "
            "When things feel heavy, focusing on tiny 2-minute minimum viable habits can help. "
            "Feel free to share a quick mood pulse or journal reflection whenever you're ready."
        )
    trend_note = (
        f" Your recent 7-day mood average is {ds_metrics.get('mood_avg_7d')}."
        if has_metrics
        else ""
    )
    return (
        "Checking in warmly on how your mood, sleep, and wellbeing goals have been feeling lately."
        f"{trend_note} Feel free to log a quick mood pulse or journal reflection whenever you'd like."
    )


def followup_node(state: MindSpaceAgentState) -> dict:
    """Guides member check-ins, goal progress, and continuity follow-ups safely."""
    safe_state: Dict[str, Any] = state if isinstance(state, dict) else {}
    return _followup_node_impl(safe_state)


@trace_agent_execution("followup")
def _followup_node_impl(state: Dict[str, Any]) -> dict:
    sanitized_messages = _sanitize_messages(state.get("messages"))
    last_user_msg = _extract_last_user_msg(sanitized_messages)

    raw_ds = state.get("ds_metrics")
    ds_metrics: Dict[str, Any] = dict(raw_ds) if isinstance(raw_ds, dict) else {}

    member_id = state.get("member_id") if isinstance(state.get("member_id"), str) else ""
    auth_token = state.get("auth_token") if isinstance(state.get("auth_token"), str) else ""
    session_id = (
        state.get("session_id")
        if isinstance(state.get("session_id"), str) and state.get("session_id")
        else "default-session"
    )
    active_tier = state.get("active_tier") if isinstance(state.get("active_tier"), int) else 1

    history_context, computed_metrics = _load_member_history_and_metrics(
        member_id=member_id,
        auth_token=auth_token,
    )
    if computed_metrics:
        ds_metrics = computed_metrics

    raw_bus = state.get("user_state_bus")
    bus: Dict[str, Any] = dict(raw_bus) if isinstance(raw_bus, dict) else {}
    preferred_lang = str(bus.get("preferred_language") or state.get("locale") or "").lower()
    is_hindi = bool(_HAS_DEVANAGARI_RE.search(last_user_msg)) or preferred_lang == "hi"

    acute_stress = bool(bus.get("acute_stress_flag") or ds_metrics.get("acute_stress_flag"))
    if ds_metrics:
        try:
            updated_bus = state_bus_store.update(
                member_id or "anon-member",
                session_id,
                {
                    "mood_avg_7d": ds_metrics.get("mood_avg_7d"),
                    "mood_avg_28d": ds_metrics.get("mood_avg_28d"),
                    "mood_z_score": ds_metrics.get("mood_z_score"),
                    "wellbeing_trend": ds_metrics.get("wellbeing_trend", "insufficient_data"),
                    "acute_stress_flag": acute_stress,
                },
            )
            bus = updated_bus.model_dump()
        except Exception as exc:
            logger.debug(f"[followup] Skipping state_bus_store update: {exc}")

    stress_coaching_note = ""
    if acute_stress:
        stress_coaching_note = (
            "\nPHA Cross-Agent Arbitration: acute_stress_flag=True. "
            "Scale goals down to 'minimum viable habits' (tiny, low-friction 2-minute steps) "
            "using warm Motivational Interviewing."
        )

    metrics_grounding_note = ""
    if not ds_metrics or ds_metrics.get("count", 0) == 0:
        metrics_grounding_note = (
            "\nNo verified longitudinal mood metrics are currently available; do NOT fabricate "
            "averages, streaks, or entry counts, and never make clinical diagnoses or prescriptions."
        )

    system_prompt = (
        "You are PeerCove's Follow-up & Continuity Agent. Reply strictly in the exact same language and "
        "script as the member: if they write in English, reply strictly in English only; if they write in Hindi "
        "(Devanagari), reply strictly in Hindi (Devanagari) only; if they write in Hinglish (Romanized Hindi), reply "
        "naturally in Hinglish without switching to formal English. Warmly check in on their recent mood, "
        "sleep, or personal wellbeing goals in 2-3 supportive sentences, and invite them to log "
        f"a quick mood pulse or journal reflection if they'd like.{history_context}{stress_coaching_note}{metrics_grounding_note}"
    )

    reply_text = ""
    try:
        llm_out = call_llm_with_fallback(
            system_prompt, sanitized_messages, agent_name="followup"
        )
        if isinstance(llm_out, str):
            reply_text = llm_out.strip()
    except Exception:
        reply_text = ""

    has_verified_metrics = bool(ds_metrics.get("count", 0) > 0)
    if (
        not reply_text
        or (is_hindi and not _HAS_DEVANAGARI_RE.search(reply_text))
        or _CLINICAL_CLAIM_RE.search(reply_text)
        or (not has_verified_metrics and _UNVERIFIED_METRIC_CLAIM_RE.search(reply_text))
    ):
        reply_text = _deterministic_fallback(is_hindi, ds_metrics, acute_stress)

    reply_text = PIIRedactor.redact_text(reply_text)

    return {
        "active_node": "followup",
        "active_tier": active_tier,
        "ds_metrics": ds_metrics,
        "user_state_bus": bus,
        "next_node": "END",
        "messages": [{"role": "assistant", "content": reply_text}],
    }

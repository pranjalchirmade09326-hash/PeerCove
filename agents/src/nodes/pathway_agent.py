"""
Support Pathway Agent Node (Stepped-Care Triage & Tier Assignment).

Evaluates member distress signals and explicit preferences to assign
Tier 1 (AI-Guided Self-Help) or Tier 2 (Verified Peer Listener Support & Listening Room Coordination),
while reserving acute self-harm escalation for Safety Sentinel emergency helplines.
"""
import re
from typing import Any, Dict, List

from src.state import MindSpaceAgentState
from src.user_context import state_bus_store
from src.nodes.llm_client import _detect_language, call_llm_with_fallback
from src.tools.mcp_client import MindSpaceMCPClient
from src.observability.tracer import trace_agent_execution
from src.observability.redactor import PIIRedactor

_HAS_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")


def _extract_last_user_text(messages: Any) -> str:
    if not isinstance(messages, (list, tuple)):
        return ""
    for m in reversed(messages):
        if not isinstance(m, dict):
            continue
        if m.get("role") == "user":
            raw_content = m.get("content")
            if isinstance(raw_content, str) and raw_content.strip():
                return raw_content.strip()
    return ""


def _sanitize_messages_for_llm(messages: Any) -> List[Dict[str, Any]]:
    if not isinstance(messages, (list, tuple)):
        return []
    sanitized: List[Dict[str, Any]] = []
    for m in messages:
        if not isinstance(m, dict):
            continue
        cleaned = dict(m)
        if isinstance(cleaned.get("content"), str):
            cleaned["content"] = PIIRedactor.redact_text(cleaned["content"])
        sanitized.append(cleaned)
    return sanitized


def _sanitize_concerns(raw_concerns: Any) -> List[str]:
    if not isinstance(raw_concerns, (list, tuple)):
        return ["wellbeing_support"]
    cleaned = [
        PIIRedactor.redact_text(str(c)[:100])
        for c in raw_concerns[:8]
        if c is not None and str(c).strip()
    ]
    return cleaned or ["wellbeing_support"]


def _build_deterministic_fallback(lang: str, tier: int, next_step: str) -> str:
    if lang == "hindi":
        if tier == 2:
            return (
                "आपकी ज़रूरत के अनुसार PeerCove में Tier 2 (सत्यापित पीयर लिसनर सहायता) उपलब्ध है। "
                "हम केवल प्रशिक्षित पीयर लिसनर से जोड़ते हैं (डॉक्टर या थेरेपिस्ट नहीं), और आप अपनी गति से चुन सकते हैं।"
            )
        return (
            "आपकी सहायता के लिए Tier 1 (AI-सहायित सेल्फ़-हेल्प और ग्राउंडिंग) एक अच्छा पहला कदम हो सकता है। "
            "PeerCove में केवल पीयर लिसनर सहायता उपलब्ध है (डॉक्टर या थेरेपिस्ट नहीं), और निर्णय हमेशा आपका है।"
        )
    if lang == "hinglish":
        if tier == 2:
            return (
                "Aapki baat ke hisaab se Tier 2 (Verified Peer Listener Support) aapke liye helpful ho sakta hai. "
                "PeerCove par sirf trained Peer Listeners hain (doctors ya therapists nahi), aur decision hamesha aapke control mein hai."
            )
        return (
            "Aapke liye Tier 1 (AI Self-Help Grounding) ek achha option ho sakta hai. "
            "PeerCove par sirf Peer Listeners hain (doctors ya therapists nahi), aur aap jab chahein apna step choose kar sakte hain."
        )
    if tier == 2:
        return (
            f"Based on what you shared, Tier {tier} (Verified Peer Listener Support) may be a supportive fit. "
            "PeerCove offers trained Peer Listeners only (no doctors or therapists), and you are always in control of your next step."
        )
    return (
        f"Based on what you shared, Tier {tier} (AI Self-Help Grounding) is a gentle place to start. "
        "PeerCove offers Peer Listeners only (no doctors or therapists), and you are always in control of your next step."
    )


@trace_agent_execution("pathway")
def _pathway_node_traced(state: MindSpaceAgentState) -> dict:
    """Evaluates distress severity and preferences to recommend a stepped-care pathway."""
    safe_state = state if isinstance(state, dict) else {}
    raw_messages = safe_state.get("messages")
    raw_last_user = _extract_last_user_text(raw_messages)
    safe_last_user = PIIRedactor.redact_text(raw_last_user)
    last_user = safe_last_user.lower()
    safe_messages = _sanitize_messages_for_llm(raw_messages)

    if any(k in last_user for k in ["schedule", "book", "slot", "appointment", "therapist", "doctor", "counselor", "clinical"]):
        tier = 2
        next_step = "coordination"
    elif any(k in last_user for k in ["listener", "peer", "human", "someone to talk", "kisise baat", "baat karni"]):
        tier = 2
        next_step = "peer_matcher"
    else:
        tier = 1
        next_step = "companion"

    raw_bus = safe_state.get("user_state_bus")
    bus = raw_bus if isinstance(raw_bus, dict) else {}

    raw_member_id = safe_state.get("member_id")
    member_id = raw_member_id.strip() if isinstance(raw_member_id, str) and raw_member_id.strip() else None
    raw_session_id = safe_state.get("session_id")
    session_id = raw_session_id.strip() if isinstance(raw_session_id, str) and raw_session_id.strip() else None
    raw_auth_token = safe_state.get("auth_token")
    auth_token = raw_auth_token if isinstance(raw_auth_token, str) and raw_auth_token.strip() else None

    mcp = MindSpaceMCPClient(timeout_seconds=0.8, max_retries=0)
    distress_level = 7 if bus.get("acute_stress_flag") else (6 if tier == 2 else 3)
    triage_args: Dict[str, Any] = {
        "concerns": _sanitize_concerns(safe_state.get("primary_concerns")),
        "distress_level": distress_level,
    }
    if member_id:
        triage_args["member_id"] = member_id
    triage_res = mcp.call_core_mcp_sync(
        "calculate_triage_score",
        triage_args,
        auth_token=auth_token,
    )
    if session_id:
        tier_args: Dict[str, Any] = {"intake_id": session_id, "care_tier": tier}
        if member_id:
            tier_args["member_id"] = member_id
        mcp.call_core_mcp_sync(
            "update_care_tier",
            tier_args,
            auth_token=auth_token,
        )

    triage_result = triage_res.get("result") if isinstance(triage_res, dict) else None
    mcp_distress = triage_result.get("distress_level") if isinstance(triage_result, dict) else None
    state_triage = safe_state.get("triage_score")
    if isinstance(mcp_distress, int) and not isinstance(mcp_distress, bool) and mcp_distress > 0:
        computed_score = mcp_distress
    elif isinstance(state_triage, int) and not isinstance(state_triage, bool) and state_triage > 0:
        computed_score = state_triage
    else:
        computed_score = tier * 3

    lang = _detect_language(safe_last_user) if safe_last_user else "english"
    system_prompt = (
        "You are PeerCove's Support Pathway Agent. Briefly and warmly explain the recommended "
        f"non-clinical Stepped-Care option (Tier {tier}: AI Self-Help Grounding or Verified Peer Listener Support) "
        "in 2-3 sentences in the exact same language and script the member used (any language supported). "
        "Clarify that PeerCove only provides Peer Listeners (no doctors or therapists) and the member is always in control."
    )

    reply_text = ""
    try:
        llm_out = call_llm_with_fallback(
            system_prompt, safe_messages, agent_name="pathway"
        )
        if isinstance(llm_out, str) and llm_out.strip():
            reply_text = PIIRedactor.redact_text(llm_out.strip())
    except Exception:
        reply_text = ""

    if not reply_text or (lang == "hindi" and not _HAS_DEVANAGARI_RE.search(reply_text)):
        reply_text = _build_deterministic_fallback(lang, tier, next_step)

    updated_bus = state_bus_store.update(
        member_id or "anon-member",
        session_id or "default-session",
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


def pathway_node(state: MindSpaceAgentState) -> dict:
    safe_state = state if isinstance(state, dict) else {}
    return _pathway_node_traced(safe_state)

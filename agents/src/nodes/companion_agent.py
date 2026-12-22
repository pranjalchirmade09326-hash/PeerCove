import re
from typing import Any, Dict, List

from src.state import MindSpaceAgentState
from src.user_context import state_bus_store
from src.nodes.llm_client import _detect_language, invoke_gemini_chat
from src.tools.mcp_client import MindSpaceMCPClient
from src.observability.tracer import trace_agent_execution
from src.observability.redactor import PIIRedactor

_HAS_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")

COMPANION_PROMPT = """
You are the PeerCove AI Sanctuary Companion — a grounding, emotionally perceptive, and versatile companion for wellbeing and mental clarity.

Key Responsibilities:
1. Dynamic Conversations & Problem-Solving:
   - Listen actively and respond thoughtfully to whatever the user brings to the conversation — whether it's stress, loneliness, overthinking, career decisions, relationship hurdles, philosophical thoughts, or sleep troubles.
   - Tailor your tone: be gentle when they are hurt, energetic when they seek motivation, and calm when they feel overwhelmed.
   - Do NOT give robotic, repetitive responses. Avoid starting every response with identical phrases.

2. Somatic & Mindfulness Exercises (On-Demand & Contextual):
   - When the user asks for calming techniques or exhibits panic/restlessness, offer tailored exercises:
     * 4-7-8 Breathing (Inhale 4s, Hold 7s, Exhale 8s)
     * 5-4-3-2-1 Sensory Grounding (Eyes, ears, touch)
     * Box Breathing (4s Inhale, 4s Hold, 4s Exhale, 4s Hold)
     * Progressive Muscle Relaxation (shoulders, jaw, hands)
   - Explain the exercises clearly and invite them to do it step-by-step with you.

3. Strict Linguistic Adaptability:
   - If the user writes or speaks in English, reply strictly and exclusively in English only (do not mix in Hindi or Hinglish words).
   - If the user writes or speaks in Hindi (Devanagari), reply strictly and exclusively in Hindi (Devanagari) only (do not mix in English).
   - If the user writes in Hinglish (Romanized Hindi), reply naturally in Hindi/Hinglish without switching to English.
   - For any other language, reply strictly in that exact language and script with authentic phrasing and emotional warmth.

4. Non-Clinical Wellbeing Safeguards:
   - Provide non-judgmental space and non-clinical grounding. Do not diagnose or prescribe medications.
"""


def _extract_last_user_msg(messages: Any) -> str:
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


def _build_deterministic_fallback(lang: str) -> str:
    if lang == "hindi":
        return (
            "मैं आपके साथ हूँ। अभी एक धीमी 4-7-8 साँस लेने का अभ्यास करते हैं: "
            "4 सेकंड तक साँस अंदर लें, 7 सेकंड रोकें, और 8 सेकंड में धीरे से छोड़ें — क्या आप साथ करना चाहेंगे?"
        )
    if lang == "hinglish":
        return (
            "Main aapke saath hoon. Chaliye abhi ek gentle 4-7-8 breathing try karte hain: "
            "4 second saans andar lein, 7 second hold karein, aur 8 second mein dheere se chhodein."
        )
    return (
        "I am right here with you. Let us take a gentle moment together with 4-7-8 breathing: "
        "inhale for 4 seconds, hold for 7 seconds, and exhale slowly for 8 seconds."
    )


@trace_agent_execution("companion")
def _companion_node_traced(state: MindSpaceAgentState) -> Dict[str, Any]:
    safe_state = state if isinstance(state, dict) else {}
    raw_messages = safe_state.get("messages")
    raw_last_user = _extract_last_user_msg(raw_messages)
    safe_last_user = PIIRedactor.redact_text(raw_last_user)
    safe_messages = _sanitize_messages_for_llm(raw_messages)

    raw_session_id = safe_state.get("session_id")
    session_id = raw_session_id.strip() if isinstance(raw_session_id, str) and raw_session_id.strip() else None
    raw_member_id = safe_state.get("member_id")
    member_id = raw_member_id.strip() if isinstance(raw_member_id, str) and raw_member_id.strip() else None
    raw_auth_token = safe_state.get("auth_token")
    auth_token = raw_auth_token if isinstance(raw_auth_token, str) and raw_auth_token.strip() else None

    if safe_last_user and session_id:
        mcp_args: Dict[str, Any] = {
            "intake_id": session_id,
            "question_id": f"companion-{len(safe_messages)}",
            "response": safe_last_user[:500],
        }
        if member_id:
            mcp_args["member_id"] = member_id
        try:
            MindSpaceMCPClient(timeout_seconds=0.8, max_retries=0).call_core_mcp_sync(
                "record_intake_response",
                mcp_args,
                auth_token=auth_token,
            )
        except Exception:
            pass

    raw_bus = safe_state.get("user_state_bus")
    bus = raw_bus if isinstance(raw_bus, dict) else {}
    raw_memories = safe_state.get("behavioral_memories")
    memories = (
        [
            PIIRedactor.redact_text(str(item)[:120])
            for item in list(raw_memories)[:3]
            if item is not None and str(item).strip()
        ]
        if isinstance(raw_memories, (list, tuple))
        else []
    )

    context_notes: List[str] = []
    if bus.get("acute_stress_flag"):
        context_notes.append(
            "Shared State Bus: acute_stress_flag=True — prioritize gentle pacing, validation, and 4-7-8 somatic grounding."
        )
    if bus.get("sleep_debt_flag"):
        context_notes.append(
            "Shared State Bus: sleep_debt_flag=True — offer calm wind-down or rest-focused support."
        )
    if memories:
        context_notes.append("Member preferences: " + "; ".join(memories))

    effective_prompt = COMPANION_PROMPT
    if context_notes:
        effective_prompt += "\n\n[PHA Cross-Agent Context]\n" + "\n".join(context_notes)

    updated_bus = bus
    if any(k in safe_last_user.lower() for k in ("4-7-8", "breathing", "grounding")):
        updated_bus = state_bus_store.update(
            member_id or "anon-member",
            session_id or "default-session",
            {"preferred_grounding": "4-7-8 breathing"},
        ).model_dump()

    lang = _detect_language(safe_last_user) if safe_last_user else "english"
    reply = ""
    try:
        llm_out = invoke_gemini_chat(
            effective_prompt, safe_messages, temperature=0.7, agent_name="companion"
        )
        if isinstance(llm_out, str) and llm_out.strip():
            reply = PIIRedactor.redact_text(llm_out.strip())
    except Exception:
        reply = ""

    if not reply or (lang == "hindi" and not _HAS_DEVANAGARI_RE.search(reply)):
        reply = _build_deterministic_fallback(lang)

    return {
        "active_node": "companion",
        "user_state_bus": updated_bus,
        "messages": [{"role": "assistant", "content": reply}],
        "next_node": "END",
    }


def companion_node(state: MindSpaceAgentState) -> Dict[str, Any]:
    safe_state = state if isinstance(state, dict) else {}
    return _companion_node_traced(safe_state)
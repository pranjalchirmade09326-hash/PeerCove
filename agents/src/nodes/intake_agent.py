"""
Intake Agent — Gentle conversational assessment and needs identification.
"""
import re
from typing import Any, Dict, List

from src.state import MindSpaceAgentState
from src.nodes.llm_client import _detect_language, invoke_gemini_chat
from src.tools.mcp_client import MindSpaceMCPClient
from src.observability.tracer import trace_agent_execution
from src.observability.redactor import PIIRedactor

_HAS_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")

SYSTEM_PROMPT = """
You are the PeerCove Sanctuary AI Companion & Intake Agent — an empathetic, emotionally intelligent, and deeply dynamic conversational guide.

Core Guidelines:
1. Dynamic Conversational Engagement:
   - DIRECTLY answer and address whatever the user shares or asks. Whether they are asking a direct question, talking about their day, venting, feeling sad, overthinking, asking for advice, or just chatting — answer them with intelligence, depth, and genuine warmth.
   - Do NOT use canned or repetitive openings (avoid repeatedly saying "Main aapki baat ko samajh raha hoon" or "Thank you for sharing"). Vary your tone naturally like a compassionate, wise friend.
   - If the user says "mujhe apni baat share karni hai" or wants to talk, invite them warmly to open up and ask what happened today. Never deflect or repeat previous suggestions.

2. Strict Language Matching:
   - If the user writes or speaks in English, reply strictly and exclusively in English only (do not mix in Hindi or Hinglish words).
   - If the user writes or speaks in Hindi (Devanagari), reply strictly and exclusively in Hindi (Devanagari) only (do not mix in English).
   - If the user writes in Hinglish (Romanized Hindi), reply naturally in Hindi/Hinglish without switching to English.
   - For any other language, reply strictly in that exact language and script. Never mix languages unless the user explicitly asks to switch.

3. Context & Multi-turn Awareness:
   - Pay close attention to previous turns in the conversation. Never repeat yourself or ask a question the user has already answered.
   - If the user points out repetition (e.g., "tum ek hi answer de rahe ho"), immediately acknowledge it authentically without excuses and shift to a fresh, real conversation.

4. Non-Clinical Wellbeing Boundaries:
   - Provide emotional validation, grounding techniques, and constructive perspective.
   - Strictly avoid clinical diagnoses, psychiatric labeling, or prescribing pharmaceuticals.
   - In acute self-harm crisis, offer immediate emergency helplines (112, 988, Tele-MANAS 14416).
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


def _build_pha_context_block(state: Dict[str, Any]) -> str:
    sections: List[str] = []
    bus = state.get("user_state_bus")
    if isinstance(bus, dict) and bus:
        bus_items = [
            f"{PIIRedactor.redact_text(str(k)[:40])}: {PIIRedactor.redact_text(str(v)[:80])}"
            for k, v in list(bus.items())[:8]
        ]
        sections.append("User State Bus: " + "; ".join(bus_items))

    memories = state.get("behavioral_memories")
    if isinstance(memories, (list, tuple)) and memories:
        mem_items = [
            PIIRedactor.redact_text(str(item)[:120])
            for item in list(memories)[:5]
            if item is not None and str(item).strip()
        ]
        if mem_items:
            sections.append("Behavioral Preferences: " + "; ".join(mem_items))

    if not sections:
        return ""
    return (
        "\n\nInternal Support Context (use gently for tone; never quote verbatim or claim clinical history):\n"
        + "\n".join(sections)
    )


def _build_deterministic_fallback(lang: str) -> str:
    if lang == "hindi":
        return (
            "मैं आपकी बात ध्यान से सुन रहा हूँ। आप जो भी महसूस कर रहे हैं, उसे यहाँ सुरक्षित रूप से "
            "साझा कर सकते हैं — बताइए अभी आपके मन में क्या चल रहा है?"
        )
    if lang == "hinglish":
        return (
            "Main aapki baat dhyan se sun raha hoon. Jo bhi aap mehsoos kar rahe hain, "
            "aap yahan bina kisi jhijhak ke share kar sakte hain — bataiye abhi mann mein kya chal raha hai?"
        )
    return (
        "I am here and listening. Whenever you feel ready, you can share whatever is on your mind "
        "in this safe space — what has been weighing on you most today?"
    )


@trace_agent_execution("intake")
def _intake_node_traced(state: MindSpaceAgentState) -> Dict[str, Any]:
    safe_state = state if isinstance(state, dict) else {}
    raw_messages = safe_state.get("messages")
    last_user_msg = _extract_last_user_msg(raw_messages)
    safe_last_user_msg = PIIRedactor.redact_text(last_user_msg)
    safe_messages = _sanitize_messages_for_llm(raw_messages)

    raw_session_id = safe_state.get("session_id")
    session_id = raw_session_id.strip() if isinstance(raw_session_id, str) and raw_session_id.strip() else None
    raw_member_id = safe_state.get("member_id")
    member_id = raw_member_id.strip() if isinstance(raw_member_id, str) and raw_member_id.strip() else None
    raw_auth_token = safe_state.get("auth_token")
    auth_token = raw_auth_token if isinstance(raw_auth_token, str) and raw_auth_token.strip() else None

    if safe_last_user_msg and session_id:
        mcp_args: Dict[str, Any] = {
            "intake_id": session_id,
            "question_id": f"turn-{len(safe_messages)}",
            "response": safe_last_user_msg[:500],
        }
        if member_id:
            mcp_args["member_id"] = member_id
        MindSpaceMCPClient(timeout_seconds=0.8, max_retries=0).call_core_mcp_sync(
            "record_intake_response",
            mcp_args,
            auth_token=auth_token,
        )

    lang = _detect_language(safe_last_user_msg) if safe_last_user_msg else "english"
    effective_prompt = SYSTEM_PROMPT + _build_pha_context_block(safe_state)

    reply_text = ""
    try:
        llm_out = invoke_gemini_chat(
            effective_prompt, safe_messages, temperature=0.7, agent_name="intake"
        )
        if isinstance(llm_out, str) and llm_out.strip():
            reply_text = PIIRedactor.redact_text(llm_out.strip())
    except Exception:
        reply_text = ""

    if not reply_text or (lang == "hindi" and not _HAS_DEVANAGARI_RE.search(reply_text)):
        reply_text = _build_deterministic_fallback(lang)

    return {
        "active_node": "intake",
        "messages": [{"role": "assistant", "content": reply_text}],
        "next_node": "END",
    }


def intake_node(state: MindSpaceAgentState) -> Dict[str, Any]:
    safe_state = state if isinstance(state, dict) else {}
    return _intake_node_traced(safe_state)


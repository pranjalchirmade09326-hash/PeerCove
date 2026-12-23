"""
Peer Session Coordination Agent Node.

Assists members with Peer Listener session scheduling options (Video, Voice, or Text
Listening Room) while enforcing strict non-clinical boundaries (no doctors or therapists).
"""
import re
from typing import Any, Dict, List, Optional

from src.state import MindSpaceAgentState
from src.nodes.llm_client import call_llm_with_fallback
from src.tools.mcp_client import MindSpaceMCPClient
from src.observability.tracer import trace_agent_execution
from src.observability.redactor import PIIRedactor

_HAS_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_UNSAFE_CLINICAL_OR_CONFIRM_RE = re.compile(
    r"\b(?:confirmed your appointment|dr\.|diagnosed|diagnosis of|prescribe|medication)\b",
    re.I,
)
_VALID_CHANNELS = {"video", "voice", "text"}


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


def _resolve_channel(state: Dict[str, Any], last_user_msg: str) -> str:
    bus = state.get("user_state_bus") if isinstance(state.get("user_state_bus"), dict) else {}
    for candidate in (state.get("channel"), state.get("preferred_channel"), bus.get("preferred_channel")):
        if isinstance(candidate, str) and candidate.strip().lower() in _VALID_CHANNELS:
            return candidate.strip().lower()

    low = last_user_msg.lower()
    if any(k in low for k in ("voice", "audio")):
        return "voice"
    if any(k in low for k in ("text", "chat")):
        return "text"
    if "video" in low:
        return "video"
    return "video"


def _build_availability_note(mcp_result: Any, channel: str) -> tuple[str, bool]:
    if not isinstance(mcp_result, dict):
        return (
            "Live Peer Listener availability is currently unavailable. Do NOT fabricate any Peer Listener, "
            "time slot, or confirmed appointment; invite the member to click 'Schedule Session' to check or queue.",
            False,
        )

    available = mcp_result.get("available")
    raw_slots = mcp_result.get("slots")
    slots = (
        [str(s).strip() for s in raw_slots if s is not None and str(s).strip()]
        if isinstance(raw_slots, list)
        else []
    )
    if available is False or (available is not True and not slots):
        return (
            f"Live Peer Listener availability for {channel}: currently unavailable / no slots open right now. "
            "Do NOT fabricate any Peer Listener, time slot, or confirmed appointment; tell the member no slots are "
            "currently open and invite them to click 'Schedule Session' to queue or check later.",
            False,
        )
    if slots:
        return (
            f"Live Peer Listener availability for {channel}: available=True, open slots={', '.join(slots[:5])}. "
            "Only mention these verified slots; never fabricate other slots or confirm an appointment.",
            True,
        )
    return (
        f"Live Peer Listener availability for {channel}: available=True. "
        "Invite the member to click 'Schedule Session' to pick a verified Peer Listener and time slot; "
        "never fabricate specific times or confirm an appointment.",
        True,
    )


def _deterministic_fallback(is_hindi: bool, channel: str, available: bool, slots: List[str]) -> str:
    if is_hindi:
        if not available:
            return (
                "पीयरकोव केवल प्रशिक्षित पीयर लिसनर्स के साथ गैर-नैदानिक सहायता प्रदान करता है (यहाँ डॉक्टर या थेरेपिस्ट नहीं हैं)। "
                f"अभी {channel} पीयर लिसनिंग रूम के लिए कोई लाइव स्लॉट उपलब्ध नहीं है, इसलिए कृपया कतार में जुड़ने या बाद में जांचने के लिए "
                "'Schedule Session' बटन पर क्लिक करें (आप वीडियो, वॉयस या टेक्स्ट चुन सकते हैं)।"
            )
        slot_text = f" उपलब्ध समय: {', '.join(slots[:3])}।" if slots else ""
        return (
            "आप वीडियो, वॉयस या टेक्स्ट पीयर लिसनिंग रूम के माध्यम से प्रशिक्षित पीयर लिसनर के साथ सत्र शेड्यूल कर सकते हैं "
            "(पीयरकोव पर डॉक्टर या थेरेपिस्ट नहीं हैं)।"
            f"{slot_text} कृपया समय चुनने के लिए 'Schedule Session' बटन पर क्लिक करें।"
        )

    if not available:
        return (
            "PeerCove offers non-clinical support with trained, verified Peer Listeners only (no doctors or therapists). "
            f"Live {channel} slots are currently unavailable, so please click the 'Schedule Session' button to check "
            "Video, Voice, or Text Peer Listening Room options or join the queue."
        )
    slot_text = f" Open slots: {', '.join(slots[:3])}." if slots else ""
    return (
        "You can schedule a Peer Listening Room session via Video, Voice, or Text with a trained, verified Peer Listener "
        "(PeerCove does not have doctors or therapists)."
        f"{slot_text} Please click the 'Schedule Session' button to pick a Peer Listener and time slot."
    )


def coordination_node(state: MindSpaceAgentState) -> Dict[str, Any]:
    """Provides structured Peer Listener session scheduling guidance with malformed-input guards."""
    safe_state: Dict[str, Any] = state if isinstance(state, dict) else {}
    return _coordination_node_impl(safe_state)


@trace_agent_execution("coordination")
def _coordination_node_impl(state: Dict[str, Any]) -> Dict[str, Any]:
    sanitized_messages = _sanitize_messages(state.get("messages"))
    last_user_msg = _extract_last_user_msg(sanitized_messages)

    bus = state.get("user_state_bus") if isinstance(state.get("user_state_bus"), dict) else {}
    preferred_lang = str(bus.get("preferred_language") or state.get("locale") or "").lower()
    is_hindi = bool(_HAS_DEVANAGARI_RE.search(last_user_msg)) or preferred_lang == "hi"

    channel = _resolve_channel(state, last_user_msg)
    auth_token: Optional[str] = state.get("auth_token") if isinstance(state.get("auth_token"), str) else None

    mcp_result: Any = None
    try:
        mcp_result = MindSpaceMCPClient(timeout_seconds=0.8, max_retries=0).call_core_mcp_sync(
            "query_provider_availability",
            {"channel": channel},
            auth_token=auth_token,
        )
    except Exception:
        mcp_result = None

    availability_note, is_available = _build_availability_note(mcp_result, channel)
    raw_slots = mcp_result.get("slots") if isinstance(mcp_result, dict) else None
    slots = (
        [str(s).strip() for s in raw_slots if s is not None and str(s).strip()]
        if isinstance(raw_slots, list)
        else []
    )

    system_prompt = (
        "You are PeerCove's Peer Session Coordination Agent. Reply strictly in the exact same language "
        "and script as the member: if they write in English, reply strictly in English only; if they write in Hindi "
        "(Devanagari), reply strictly in Hindi (Devanagari) only; if they write in Hinglish (Romanized Hindi), reply "
        "naturally in Hinglish without switching to formal English. PeerCove is strictly a non-clinical "
        "peer support platform — we do NOT have doctors, therapists, or clinical appointments, "
        "only trained, verified Peer Listeners. Explain their Peer Listening Room scheduling "
        "options (Video, Voice, or Text) in 2-3 warm, clear sentences, and invite them to click "
        "the 'Schedule Session' button to pick a Peer Listener and time slot.\n\n"
        f"{availability_note}"
    )

    reply_text = ""
    try:
        llm_out = call_llm_with_fallback(
            system_prompt, sanitized_messages, agent_name="coordination"
        )
        if isinstance(llm_out, str):
            reply_text = llm_out.strip()
    except Exception:
        reply_text = ""

    if (
        not reply_text
        or (is_hindi and not _HAS_DEVANAGARI_RE.search(reply_text))
        or _UNSAFE_CLINICAL_OR_CONFIRM_RE.search(reply_text)
    ):
        reply_text = _deterministic_fallback(is_hindi, channel, is_available, slots)

    reply_text = PIIRedactor.redact_text(reply_text)

    return {
        "active_node": "coordination",
        "active_tier": 2,
        "next_node": "END",
        "messages": [{"role": "assistant", "content": reply_text}],
    }

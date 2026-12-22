"""
Peer Matcher Agent — Coordinates human-in-the-loop volunteer listener matching
using the Asynchronous Suspend & Resume Saga Pattern.
"""
import asyncio
from typing import Dict, Any, List, Optional

from src.state import MindSpaceAgentState
from src.tools.core_tools import dispatch_peer_listener_match
from src.tools.mcp_client import MindSpaceMCPClient
from src.nodes.llm_client import _detect_language, invoke_gemini_chat, get_api_key
from src.observability.tracer import trace_agent_execution
from src.observability.metrics import SAGA_STATE_GAUGE
from src.observability.redactor import PIIRedactor


def _extract_user_topic(messages: Any) -> str:
    if not isinstance(messages, (list, tuple)):
        return "General Wellbeing Reflection"
    for m in reversed(messages):
        if not isinstance(m, dict):
            continue
        if m.get("role") == "user":
            raw_content = m.get("content")
            if isinstance(raw_content, str) and raw_content.strip():
                return raw_content.strip()
    return "General Wellbeing Reflection"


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


async def _request_match_via_mcp_or_rest(
    member_id: str, topic: str, locale: str, auth_token: str | None
) -> Dict[str, Any]:
    """Queries eligible listeners & submits match via MindSpaceMCPClient, with REST fallback."""
    safe_topic = PIIRedactor.redact_text(topic)
    mcp_client = MindSpaceMCPClient(timeout_seconds=1.2, max_retries=1)
    available_listener: Dict[str, Any] = {}
    try:
        avail_res = await mcp_client.call_core_mcp(
            "query_available_listeners",
            {"language": locale, "topic": safe_topic},
            auth_token=auth_token,
        )
        listeners = avail_res.get("result", {}).get("listeners") or []
        if listeners and isinstance(listeners[0], dict):
            available_listener = listeners[0]
    except Exception:
        pass

    try:
        res = await mcp_client.call_core_mcp(
            "request_listener_match",
            {"member_id": member_id, "language": locale, "topic": safe_topic},
            auth_token=auth_token,
        )
        raw_result = res.get("result", res) if isinstance(res, dict) else {}
        result_data = dict(raw_result) if isinstance(raw_result, dict) else {}
        if available_listener and not result_data.get("listener_name"):
            cand_id = available_listener.get("id")
            cand_name = available_listener.get("name") or available_listener.get("displayName")
            if isinstance(cand_id, str) and cand_id.strip() and isinstance(cand_name, str) and cand_name.strip():
                result_data["listener_id"] = cand_id.strip()
                result_data["listener_name"] = cand_name.strip()
        return result_data
    except Exception:
        return await dispatch_peer_listener_match(member_id, safe_topic, auth_token)


def _build_deterministic_reply(
    lang: str, saga_status: str, listener_name: Optional[str]
) -> str:
    if saga_status == "AWAITING_HUMAN_ACCEPTANCE" and listener_name:
        if lang in ("hinglish", "hindi"):
            return (
                f"🤝 Maine hamare active community listeners tak aapki request bhej di hai. **{listener_name}** abhi available hain.\n\n"
                "Kya aap voice, chat, ya video ke zariye ek secure, encrypted listening room mein baat karna chahenge? "
                "Jab bhi aap ready hon, upar **Schedule Session** par click karke connect kar sakte hain — aur tab tak aap mujhse bhi khul kar baat kar sakte hain."
            )
        return (
            f"🤝 I have reached out to our active community listeners. **{listener_name}** is available.\n\n"
            "Would you like to step into a secure, encrypted listening room via voice, chat, or video? "
            "Click **Schedule Session** whenever you are ready to connect."
        )
    if saga_status == "QUEUED":
        if lang in ("hinglish", "hindi"):
            return (
                "🤝 Aapki peer support request queue kar di gayi hai. Hum verified community listeners ko notify kar rahe hain "
                "aur jaise hi koi listener accept karega, aapko connect kar diya jayega."
            )
        return (
            "🤝 Your peer support request has been queued. We are notifying available verified community listeners "
            "and will connect you as soon as someone accepts."
        )
    if lang in ("hinglish", "hindi"):
        return (
            "Abhi koi verified peer listener available nahi hai ya matching service temporarily unavailable hai. "
            "Aap thodi der baad dubara koshish kar sakte hain, ya tab tak yahan mujhse baat jari rakh sakte hain."
        )
    return (
        "No verified peer listeners are currently available or the matching service is temporarily unavailable. "
        "You can try again shortly or continue talking with me here."
    )


@trace_agent_execution("peer_matcher", node_type="saga")
def matcher_node(state: MindSpaceAgentState) -> Dict[str, Any]:
    safe_state = state if isinstance(state, dict) else {}
    member_id = str(safe_state.get("member_id") or "anon-member")
    locale = str(safe_state.get("locale") or "en")
    raw_messages = safe_state.get("messages")
    topic = _extract_user_topic(raw_messages)
    safe_topic = PIIRedactor.redact_text(topic)
    safe_messages = _sanitize_messages_for_llm(raw_messages)

    # Execute async tool safely
    try:
        coro = _request_match_via_mcp_or_rest(
            member_id, safe_topic, locale, safe_state.get("auth_token")
        )
        try:
            loop = asyncio.get_running_loop()
            import nest_asyncio

            nest_asyncio.apply()
            result = loop.run_until_complete(asyncio.wait_for(coro, timeout=1.5))
        except RuntimeError:
            result = asyncio.run(asyncio.wait_for(coro, timeout=1.5))
    except Exception:
        result = {"status": "unavailable", "listener_id": None, "listener_name": None, "matched": False}

    if not isinstance(result, dict):
        result = {"status": "unavailable", "listener_id": None, "listener_name": None, "matched": False}

    status_val = str(result.get("status") or "").strip().lower()
    raw_req_id = result.get("id") or result.get("match_request_id")
    raw_listener_id = result.get("listener_id")
    raw_listener_name = result.get("listener_name") or result.get("displayName")

    is_failure_status = status_val in ("unavailable", "fallback", "error", "failed", "offline_fallback")
    has_real_listener = (
        not is_failure_status
        and isinstance(raw_listener_id, str)
        and bool(raw_listener_id.strip())
        and isinstance(raw_listener_name, str)
        and bool(raw_listener_name.strip())
    )
    has_real_queue = (
        not is_failure_status
        and raw_req_id is not None
        and bool(str(raw_req_id).strip())
    )

    if has_real_listener:
        saga_status = "AWAITING_HUMAN_ACCEPTANCE"
        listener_id: Optional[str] = raw_listener_id.strip()
        listener_name: Optional[str] = raw_listener_name.strip()
        match_request_id: Optional[str] = str(raw_req_id).strip() if raw_req_id else None
        SAGA_STATE_GAUGE.inc()
    elif has_real_queue:
        saga_status = "QUEUED"
        listener_id = None
        listener_name = None
        match_request_id = str(raw_req_id).strip()
        SAGA_STATE_GAUGE.inc()
    else:
        saga_status = "UNAVAILABLE"
        listener_id = None
        listener_name = None
        match_request_id = None

    lang = _detect_language(topic)
    content = ""
    if get_api_key():
        if saga_status == "AWAITING_HUMAN_ACCEPTANCE" and listener_name:
            matcher_prompt = (
                "You are PeerCove's Peer Matching Agent. Reply strictly in the exact same language and script as the user's message: "
                "if they write in English, reply strictly in English only; if they write in Hindi, reply strictly in Hindi only (never mix English and Hindi). "
                f"Let them know warmly in 2-3 sentences that you reached out to active community listeners and **{listener_name}** is available, "
                "and invite them to click **Schedule Session** whenever they are ready for a secure voice, chat, or video listening room."
            )
        elif saga_status == "QUEUED":
            matcher_prompt = (
                "You are PeerCove's Peer Matching Agent. Reply strictly in the exact same language and script as the user's message. "
                "Let them know warmly in 2-3 sentences that their peer support request is queued and listeners are being notified. "
                "Do NOT invent or name any listener."
            )
        else:
            matcher_prompt = (
                "You are PeerCove's Peer Matching Agent. Reply strictly in the exact same language and script as the user's message. "
                "Truthfully explain in 2-3 sentences that no verified peer listener is currently available or the matching service is temporarily unavailable. "
                "Do NOT invent or name any listener."
            )
        try:
            llm_out = invoke_gemini_chat(
                matcher_prompt, safe_messages, temperature=0.4, agent_name="peer_matcher"
            )
            if isinstance(llm_out, str) and llm_out.strip():
                content = llm_out
        except Exception:
            content = ""

    if not content.strip():
        content = _build_deterministic_reply(lang, saga_status, listener_name)

    reply: Dict[str, Any] = {
        "role": "assistant",
        "content": content,
    }
    if saga_status == "AWAITING_HUMAN_ACCEPTANCE":
        reply["action"] = "open_session_modal"

    return {
        "active_node": "peer_matcher",
        "active_tier": 2,
        "messages": [reply],
        "match_request_id": match_request_id,
        "matched_listener_id": listener_id,
        "matched_listener_name": listener_name,
        "saga_status": saga_status,
        "next_node": "END",
    }

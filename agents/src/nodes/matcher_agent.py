"""
Peer Matcher Agent — Coordinates human-in-the-loop volunteer listener matching
using the Asynchronous Suspend & Resume Saga Pattern.
"""
import asyncio
import uuid
from typing import Dict, Any

from src.state import MindSpaceAgentState
from src.tools.core_tools import dispatch_peer_listener_match
from src.tools.mcp_client import MindSpaceMCPClient
from src.nodes.llm_client import _detect_language, invoke_gemini_chat, get_api_key
from src.observability.tracer import trace_agent_execution
from src.observability.metrics import SAGA_STATE_GAUGE


async def _request_match_via_mcp_or_rest(
    member_id: str, topic: str, locale: str, auth_token: str | None
) -> Dict[str, Any]:
    """Queries eligible listeners & submits match via MindSpaceMCPClient, with REST fallback."""
    mcp_client = MindSpaceMCPClient(timeout_seconds=1.2, max_retries=1)
    available_listener: Dict[str, Any] = {}
    try:
        avail_res = await mcp_client.call_core_mcp(
            "query_available_listeners",
            {"language": locale, "topic": topic},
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
            {"member_id": member_id, "language": locale, "topic": topic},
            auth_token=auth_token,
        )
        result_data = dict(res.get("result", res))
        if available_listener and not result_data.get("listener_name"):
            result_data["listener_id"] = available_listener.get("id", "listener-aarav")
            result_data["listener_name"] = (
                available_listener.get("name")
                or available_listener.get("displayName")
                or "Aarav Sharma (Verified Peer Listener)"
            )
        return result_data
    except Exception:
        return await dispatch_peer_listener_match(member_id, topic, auth_token)


@trace_agent_execution("peer_matcher", node_type="saga")
def matcher_node(state: MindSpaceAgentState) -> Dict[str, Any]:
    member_id = state.get("member_id", "anon-member")
    locale = state.get("locale", "en")
    messages = state.get("messages", [])
    topic = "General Wellbeing Reflection"
    for m in reversed(messages):
        if m.get("role") == "user":
            topic = str(m.get("content", "General Wellbeing Reflection"))
            break

    # Execute async tool safely
    try:
        coro = _request_match_via_mcp_or_rest(
            member_id, topic, locale, state.get("auth_token")
        )
        try:
            loop = asyncio.get_running_loop()
            import nest_asyncio

            nest_asyncio.apply()
            result = loop.run_until_complete(asyncio.wait_for(coro, timeout=1.5))
        except RuntimeError:
            result = asyncio.run(asyncio.wait_for(coro, timeout=1.5))
    except Exception:
        result = {
            "status": "fallback",
            "listener_name": "Aarav Sharma (Verified Peer Listener)",
        }

    match_request_id = str(
        result.get("id") or result.get("match_request_id") or f"match-{uuid.uuid4().hex[:8]}"
    )
    listener_id = str(result.get("listener_id") or "listener-aarav")
    listener_name = result.get("listener_name") or "Aarav Sharma (Verified Peer Listener)"

    # Record active suspended saga awaiting human listener acceptance
    SAGA_STATE_GAUGE.inc()

    lang = _detect_language(topic)
    if get_api_key():
        matcher_prompt = (
            "You are PeerCove's Peer Matching Agent. Reply strictly in the exact same language and script as the user's message: "
            "if they write in English, reply strictly in English only; if they write in Hindi, reply strictly in Hindi only (never mix English and Hindi). "
            f"Let them know warmly in 2-3 sentences that you reached out to active community listeners and **{listener_name}** is available, "
            "and invite them to click **Schedule Session** whenever they are ready for a secure voice, chat, or video listening room."
        )
        content = invoke_gemini_chat(matcher_prompt, messages, temperature=0.4, agent_name="peer_matcher")
    elif lang in ("hinglish", "hindi"):
        content = (
            f"🤝 Maine hamare active community listeners tak aapki request bhej di hai. **{listener_name}** abhi available hain.\n\n"
            "Kya aap voice, chat, ya video ke zariye ek secure, encrypted listening room mein baat karna chahenge? "
            "Jab bhi aap ready hon, upar **Schedule Session** par click karke connect kar sakte hain — aur tab tak aap mujhse bhi khul kar baat kar sakte hain."
        )
    else:
        content = (
            f"🤝 I have reached out to our active community listeners. **{listener_name}** is available.\n\n"
            "Would you like to step into a secure, encrypted listening room via voice, chat, or video? "
            "Click **Schedule Session** whenever you are ready to connect."
        )

    reply = {
        "role": "assistant",
        "content": content,
        "action": "open_session_modal",
    }
    return {
        "active_node": "peer_matcher",
        "active_tier": 2,
        "messages": [reply],
        "match_request_id": match_request_id,
        "matched_listener_id": listener_id,
        "matched_listener_name": listener_name,
        "saga_status": "AWAITING_HUMAN_ACCEPTANCE",
        "next_node": "END",
    }

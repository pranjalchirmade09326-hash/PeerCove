"""
Intake Agent — Gentle conversational assessment and needs identification.
"""
from typing import Dict, Any

from src.state import MindSpaceAgentState
from src.nodes.llm_client import invoke_gemini_chat
from src.tools.mcp_client import MindSpaceMCPClient
from src.observability.tracer import trace_agent_execution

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

@trace_agent_execution("intake")
def intake_node(state: MindSpaceAgentState) -> Dict[str, Any]:
    messages = state.get("messages", [])
    last_user_msg = ""
    for m in reversed(messages):
        if m.get("role") == "user":
            last_user_msg = str(m.get("content", ""))
            break

    if last_user_msg and state.get("session_id"):
        mcp_args: Dict[str, Any] = {
            "intake_id": state.get("session_id"),
            "question_id": f"turn-{len(messages)}",
            "response": last_user_msg[:500],
        }
        if state.get("member_id"):
            mcp_args["member_id"] = state.get("member_id")
        MindSpaceMCPClient(timeout_seconds=0.8, max_retries=0).call_core_mcp_sync(
            "record_intake_response",
            mcp_args,
            auth_token=state.get("auth_token"),
        )

    reply_text = invoke_gemini_chat(
        SYSTEM_PROMPT, messages, temperature=0.7, agent_name="intake"
    )
    return {
        "active_node": "intake",
        "messages": [{"role": "assistant", "content": reply_text}],
        "next_node": "END"
    }


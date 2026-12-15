from typing import Dict, Any
from src.state import MindSpaceAgentState
from src.user_context import state_bus_store
from src.nodes.llm_client import invoke_gemini_chat
from src.tools.mcp_client import MindSpaceMCPClient
from src.observability.tracer import trace_agent_execution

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

@trace_agent_execution("companion")
def companion_node(state: MindSpaceAgentState) -> Dict[str, Any]:
    messages = state.get("messages", [])
    last_user_msg = ""
    for m in reversed(messages):
        if m.get("role") == "user":
            last_user_msg = str(m.get("content", ""))
            break

    if last_user_msg and state.get("session_id"):
        mcp_args: Dict[str, Any] = {
            "intake_id": state.get("session_id"),
            "question_id": f"companion-{len(messages)}",
            "response": last_user_msg[:500],
        }
        if state.get("member_id"):
            mcp_args["member_id"] = state.get("member_id")
        MindSpaceMCPClient(timeout_seconds=0.8, max_retries=0).call_core_mcp_sync(
            "record_intake_response",
            mcp_args,
            auth_token=state.get("auth_token"),
        )

    bus = state.get("user_state_bus") or {}
    memories = state.get("behavioral_memories") or []
    context_notes = []
    if bus.get("acute_stress_flag"):
        context_notes.append(
            "Shared State Bus: acute_stress_flag=True — prioritize gentle pacing, validation, and 4-7-8 somatic grounding."
        )
    if bus.get("sleep_debt_flag"):
        context_notes.append(
            "Shared State Bus: sleep_debt_flag=True — offer calm wind-down or rest-focused support."
        )
    if memories:
        context_notes.append("Member preferences: " + "; ".join(memories[:3]))

    effective_prompt = COMPANION_PROMPT
    if context_notes:
        effective_prompt += "\n\n[PHA Cross-Agent Context]\n" + "\n".join(context_notes)

    updated_bus = bus
    if any(k in last_user_msg.lower() for k in ("4-7-8", "breathing", "grounding")):
        updated_bus = state_bus_store.update(
            state.get("member_id", "anon-member"),
            state.get("session_id", "default-session"),
            {"preferred_grounding": "4-7-8 breathing"},
        ).model_dump()

    reply = invoke_gemini_chat(
        effective_prompt, messages, temperature=0.7, agent_name="companion"
    )
    return {
        "active_node": "companion",
        "user_state_bus": updated_bus,
        "messages": [{"role": "assistant", "content": reply}],
        "next_node": "END"
    }
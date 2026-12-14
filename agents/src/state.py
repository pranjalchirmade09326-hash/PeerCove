"""
PeerCove Central Agent State Definition.
Maintains session tracking, message streams, care tiers, safety metadata,
and asynchronous human-in-the-loop listener matching saga state.
"""
from typing import TypedDict, Annotated, List, Optional, Dict, Any
import operator


class PeerCoveAgentState(TypedDict, total=False):
    # Session & Identity Context
    session_id: str
    member_id: str
    auth_token: Optional[str]
    locale: str  # Default: "en"

    # Message Stream (appends new messages automatically via operator.add)
    messages: Annotated[List[Dict[str, Any]], operator.add]

    # Stepped-Care Classification (1: Self-Help, 2: Peer Listener & Session Coordination, 3: Crisis Helpline Escalation)
    active_tier: int
    primary_concerns: List[str]
    triage_score: Optional[int]

    # Deterministic Safety Metadata
    is_crisis: bool
    crisis_reason: Optional[str]
    safety_case_id: Optional[str]

    # Asynchronous Human Listener Matching Saga Metadata
    match_request_id: Optional[str]
    matched_listener_id: Optional[str]
    matched_listener_name: Optional[str]
    saga_status: Optional[str]  # e.g., "AWAITING_HUMAN_ACCEPTANCE", "CONNECTED"

    # PHA Shared User State Bus & Quantitative Data Science (DS) Context
    user_state_bus: Dict[str, Any]
    ds_metrics: Dict[str, Any]
    behavioral_memories: List[str]
    intent: str
    guardrail_status: str  # "ok" | "rewritten" | "emergency_escalate"
    a2ui_surface: Optional[Dict[str, Any]]

    # LangGraph Routing Signal
    active_node: str
    sentinel_latency_ms: float
    next_node: str


# Backwards-compatible alias
MindSpaceAgentState = PeerCoveAgentState

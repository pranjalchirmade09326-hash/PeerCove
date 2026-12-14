"""
A2UI Surface Composer Agent (PeerCove Declarative Generative UI).

Translates synthesized PeerCove agent outputs, Shared User State Bus flags,
and DS metrics into validated, declarative A2UI JSON surfaces without exposing
executable code or raw PII across the trust boundary.
"""
from __future__ import annotations

import uuid
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field

from src.observability.redactor import PIIRedactor
from src.state import MindSpaceAgentState


class A2UIAction(BaseModel):
    id: str
    label: str
    actionType: Literal[
        "open_schedule_modal",
        "start_breathing",
        "open_mood_modal",
        "open_journal_modal",
        "call_helpline",
        "send_prompt",
    ]
    primary: bool = False
    payload: Dict[str, Any] = Field(default_factory=dict)


class A2UIMetric(BaseModel):
    label: str
    value: str
    tone: Literal["neutral", "positive", "warning", "critical"] = "neutral"


class PeerCoveA2UISurface(BaseModel):
    surfaceId: str
    version: str = "1.0"
    cardType: Literal[
        "crisis_emergency_card",
        "peer_listener_match_card",
        "somatic_grounding_card",
        "wellbeing_trend_card",
        "stepped_care_pathway_card",
        "intake_check_in_card",
    ]
    title: str
    subtitle: str
    badges: List[str] = Field(default_factory=list)
    metrics: List[A2UIMetric] = Field(default_factory=list)
    actions: List[A2UIAction] = Field(default_factory=list)


def build_peercove_a2ui_surface(state: MindSpaceAgentState) -> Dict[str, Any]:
    """Builds and validates a PeerCove-only declarative A2UI JSON surface."""
    surface_id = f"a2ui-{uuid.uuid4().hex[:8]}"
    active_node = state.get("active_node") or state.get("intent") or "intake"
    bus = state.get("user_state_bus") or {}
    ds = state.get("ds_metrics") or {}

    if state.get("is_crisis"):
        surface = PeerCoveA2UISurface(
            surfaceId=surface_id,
            cardType="crisis_emergency_card",
            title="Immediate 24/7 Crisis Support",
            subtitle="You are not alone. Connect with a trained crisis responder right now.",
            badges=["Urgent Safety", "Non-LLM Verified"],
            metrics=[
                A2UIMetric(label="Tele-MANAS (India)", value="14416", tone="critical"),
                A2UIMetric(label="Emergency", value="112 / 988", tone="critical"),
            ],
            actions=[
                A2UIAction(
                    id="call-telemanas",
                    label="Call Tele-MANAS 14416",
                    actionType="call_helpline",
                    primary=True,
                    payload={"tel": "14416"},
                ),
                A2UIAction(
                    id="call-988",
                    label="Call / Text 988",
                    actionType="call_helpline",
                    payload={"tel": "988"},
                ),
            ],
        )
        return surface.model_dump()

    if active_node in ("peer_matcher", "coordination") or state.get("saga_status") == "AWAITING_HUMAN_ACCEPTANCE":
        listener_name = PIIRedactor.redact_text(
            str(state.get("matched_listener_name") or "Verified Peer Listener")
        )
        saga_status = state.get("saga_status") or "READY_TO_SCHEDULE"
        surface = PeerCoveA2UISurface(
            surfaceId=surface_id,
            cardType="peer_listener_match_card",
            title="Peer Listener Listening Room",
            subtitle=f"{listener_name} — Non-clinical peer emotional support (AES-256-GCM encrypted).",
            badges=["Tier 2 Peer Support", saga_status.replace("_", " ").title()],
            metrics=[
                A2UIMetric(label="Format", value="Video / Voice / Chat", tone="positive"),
                A2UIMetric(label="Boundary", value="Peer Listeners Only", tone="neutral"),
            ],
            actions=[
                A2UIAction(
                    id="open-schedule",
                    label="Schedule Peer Session",
                    actionType="open_schedule_modal",
                    primary=True,
                ),
                A2UIAction(
                    id="start-478-wait",
                    label="4-7-8 Calm Breathing",
                    actionType="start_breathing",
                ),
            ],
        )
        return surface.model_dump()

    if active_node == "followup" or ds.get("count", 0) > 0:
        avg_7 = ds.get("mood_avg_7d")
        avg_28 = ds.get("mood_avg_28d")
        trend = str(ds.get("wellbeing_trend") or bus.get("wellbeing_trend") or "stable")
        tone: Literal["neutral", "positive", "warning", "critical"] = (
            "positive" if trend == "improving" else ("warning" if trend == "declining" else "neutral")
        )
        metrics: List[A2UIMetric] = []
        if avg_7 is not None:
            metrics.append(A2UIMetric(label="7-Day Mood Avg", value=f"{avg_7}/10", tone=tone))
        if avg_28 is not None:
            metrics.append(A2UIMetric(label="28-Day Baseline", value=f"{avg_28}/10", tone="neutral"))
        if bus.get("acute_stress_flag"):
            metrics.append(A2UIMetric(label="Goal Mode", value="Minimum Viable Habits", tone="warning"))

        surface = PeerCoveA2UISurface(
            surfaceId=surface_id,
            cardType="wellbeing_trend_card",
            title="Wellbeing & Continuity Pulse",
            subtitle="Quantitative check-in grounded by your recent PeerCove mood trends.",
            badges=["PHA Data Science", f"Trend: {trend.title()}"],
            metrics=metrics or [A2UIMetric(label="Check-In", value="Ready", tone="positive")],
            actions=[
                A2UIAction(
                    id="log-mood",
                    label="Log Mood Pulse",
                    actionType="open_mood_modal",
                    primary=True,
                ),
                A2UIAction(
                    id="write-journal",
                    label="Write Private Journal",
                    actionType="open_journal_modal",
                ),
            ],
        )
        return surface.model_dump()

    if active_node == "companion" or bus.get("acute_stress_flag"):
        surface = PeerCoveA2UISurface(
            surfaceId=surface_id,
            cardType="somatic_grounding_card",
            title="Somatic Grounding & Calm Space",
            subtitle="4-7-8 pacing helps settle your nervous system in under two minutes.",
            badges=["Tier 1 Self-Help", "4-7-8 Grounding"],
            metrics=[
                A2UIMetric(label="Inhale / Hold / Exhale", value="4s • 7s • 8s", tone="positive"),
            ],
            actions=[
                A2UIAction(
                    id="start-breathing",
                    label="Start 4-7-8 Breathing",
                    actionType="start_breathing",
                    primary=True,
                ),
                A2UIAction(
                    id="connect-peer",
                    label="Talk to a Peer Listener",
                    actionType="open_schedule_modal",
                ),
            ],
        )
        return surface.model_dump()

    if active_node == "pathway":
        tier = int(state.get("active_tier") or 1)
        surface = PeerCoveA2UISurface(
            surfaceId=surface_id,
            cardType="stepped_care_pathway_card",
            title=f"Stepped-Care Recommendation: Tier {tier}",
            subtitle="You are always in control — choose self-guided tools or a verified Peer Listener.",
            badges=[f"Tier {tier}", "Non-Clinical"],
            actions=[
                A2UIAction(
                    id="pathway-schedule",
                    label="Connect with Peer Listener",
                    actionType="open_schedule_modal",
                    primary=(tier == 2),
                ),
                A2UIAction(
                    id="pathway-breathe",
                    label="Try 4-7-8 Grounding",
                    actionType="start_breathing",
                    primary=(tier == 1),
                ),
            ],
        )
        return surface.model_dump()

    surface = PeerCoveA2UISurface(
        surfaceId=surface_id,
        cardType="intake_check_in_card",
        title="PeerCove Sanctuary Quick Actions",
        subtitle="Explore self-guided grounding, mood tracking, or connect with a Peer Listener.",
        badges=["Tier 1 Sanctuary", "Private"],
        actions=[
            A2UIAction(
                id="intake-breathe",
                label="4-7-8 Breathing",
                actionType="start_breathing",
                primary=True,
            ),
            A2UIAction(
                id="intake-mood",
                label="Log Mood",
                actionType="open_mood_modal",
            ),
            A2UIAction(
                id="intake-peer",
                label="Peer Listener",
                actionType="open_schedule_modal",
            ),
        ],
    )
    return surface.model_dump()


def a2ui_composer_node(state: MindSpaceAgentState) -> Dict[str, Any]:
    """LangGraph node that emits a validated declarative A2UI JSON surface."""
    return {"a2ui_surface": build_peercove_a2ui_surface(state)}
